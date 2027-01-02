from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class LaunchSession:
    """Represents an active Minecraft client game process supervised by the launcher."""
    process: subprocess.Popen
    pid: str
    version: str
    profile_id: str
    game_directory: str


class DefaultLaunchBackendAdapter:
    """Production adapter delegating to minecraft_launcher_lib."""
    def get_minecraft_command(self, version: str, mc_dir: str, options: dict) -> list[str]:
        import minecraft_launcher_lib
        command = minecraft_launcher_lib.command.get_minecraft_command(version, mc_dir, options)
        if has_log4j_hole(command):  # Mojang's own logging file closes it; a newer Forge keeps its own settings
            command = minecraft_launcher_lib.command.get_minecraft_command(version, mc_dir, {**options, "enableLoggingConfig": True})
        return command


def has_log4j_hole(command: list[str]) -> bool:
    """The game's logging library is older than 2.15: a chat line can run code on this computer (CVE-2021-44228)."""
    from mod_compat import LOG4J_JAR, LOG4J_SAFE, compare_versions
    core = LOG4J_JAR.search(" ".join(command))  # the first one on the classpath is used
    return bool(core) and compare_versions(core.group(1), LOG4J_SAFE) < 0


# On a Turkish Windows many mods turn "DIAMOND" into "dıamond" and cannot load. The game's own language is not affected.
ENGLISH_JAVA = ("-Duser.language=en", "-Duser.country=US")


def count_mods(game_directory: str) -> int:
    try:
        return sum(1 for f in os.listdir(os.path.join(game_directory, "mods")) if f.lower().endswith(".jar"))
    except OSError:
        return 0


def config_lock(game_directory: str) -> bool:
    """Whether the game can hang while loading: one old ModernFix (5.3.1, in Better MC 2) locks a config file while Forge
    does, each waits for the other forever, and there is no setting against it."""
    import zipfile
    mods = os.path.join(game_directory, "mods")
    for name in os.listdir(mods) if os.path.isdir(mods) else ():
        if name.lower().startswith("modernfix") and name.lower().endswith(".jar"):
            try:
                with zipfile.ZipFile(os.path.join(mods, name)) as jar:
                    if b"protectFromSaving" in jar.read(
                            "org/embeddedt/modernfix/forge/config/NightConfigFixer$MonitoringConfigTracker.class"):
                        return True
            except (KeyError, OSError, zipfile.BadZipFile):
                pass  # another version, without the lock
    return False


def _place_boost(jar: str) -> bool:
    from asset_paths import asset_path
    try:
        # A copy: the game keeps the file open, and an update of the launcher must still be able to replace its own.
        if not os.path.isfile(jar) or not filecmp.cmp(asset_path("vega-boost.jar"), jar, shallow=False):
            shutil.copyfile(asset_path("vega-boost.jar"), jar)
        return True
    except OSError:
        return False


def _java_takes(java_path: str, argument: str, cwd: str) -> bool:
    """Java refuses to start over an agent it cannot load, so an unknown Java is asked first."""
    from java_provisioner import console_java
    try:
        return subprocess.run([console_java(java_path), argument, "-version"], cwd=cwd, capture_output=True, timeout=20,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def boost_arguments(java_path: str, loader: str, game_directory: str, mc_dir: str) -> list[str]:
    """JVM argument for assets/vega-boost.jar (see boost/build.py): Java stops repeating two slow jobs while
    hundreds of mods load. Only speed, so only with the Java versions it was written for and the runtimes this launcher
    installs itself; a pack with config_lock() needs it to start at all."""
    from java_provisioner import get_java_major_version
    jar = os.path.join(mc_dir, "vega-boost.jar")
    runtimes = os.path.normcase(os.path.abspath(os.path.join(mc_dir, "runtime"))) + os.sep
    if loader == "forge" and config_lock(game_directory):
        return unlock_arguments(java_path, game_directory)
    if (loader not in ("forge", "neoforge") or count_mods(game_directory) < 100 or "=" in jar
            or not os.path.normcase(os.path.abspath(java_path)).startswith(runtimes)
            or not 17 <= (get_java_major_version(java_path) or 0) <= 23):
        return []
    try:
        jar.encode("mbcs" if os.name == "nt" else "utf-8", "strict")  # Java reads the path in the system's code page
    except UnicodeError:
        return []
    return [f"-javaagent:{jar}"] if _place_boost(jar) else []


def unlock_arguments(java_path: str, run_dir: str) -> list[str]:
    """For a game or server with config_lock(), which would hang at its start: with every Java that takes the agent.
    The path is relative to the folder Java starts in, so no folder name can make it unreadable."""
    argument = "-javaagent:vega-boost.jar=unlock"
    if config_lock(run_dir) and _place_boost(os.path.join(run_dir, "vega-boost.jar")) and _java_takes(java_path, argument, run_dir):
        return [argument]
    return []


def relauncher_config(game_directory: str) -> Optional[str]:
    """Settings file of lwjgl3ify when the profile has it, else None. This mod (GT New Horizons) starts old Minecraft
    once more in a newer Java, but finds only a Java that some installers put in the registry; without one the
    game stops at a settings window."""
    import zipfile
    mods = os.path.join(game_directory, "mods")
    for name in os.listdir(mods) if os.path.isdir(mods) else ():
        if name.lower().startswith("lwjgl3ify") and name.lower().endswith(".jar"):
            try:
                with zipfile.ZipFile(os.path.join(mods, name)) as jar:
                    jar.getinfo("me/eigenraven/lwjgl3ify/relauncher/RelauncherConfig.class")
                return os.path.join(game_directory, "config", "lwjgl3ify-relauncher.json")
            except (KeyError, OSError, zipfile.BadZipFile):
                pass  # an older one without its own starter
    return None


def set_relauncher(config: str, java_path: str, ram_mb: int, jvm_arguments: list[str]) -> None:
    """Give the mod a Java, unless the player picked one that still exists, the profile's memory and the JVM arguments
    (it does not pass on those of the first Java). What came from us is noted in a second file, since the mod drops
    everything it does not know from its own: only that follows the launcher's settings, the rest is the player's."""
    def read(path: str) -> dict:
        try:
            with open(path, encoding="utf-8") as f:
                return dict(json.load(f))
        except (OSError, ValueError, TypeError):
            return {}

    data, note = read(config), config + ".vega"
    ours, java_path = read(note), os.path.abspath(java_path)
    try:
        current = data["javaInstallationsCache"][data["javaInstallation"]] if data["javaInstallation"] >= 0 else ""
        picked = current != ours.get("java") and os.path.isfile(current)
    except (LookupError, TypeError):
        current, picked = "", False
    if not picked and current != java_path:
        known = [p for p in data.get("javaInstallationsCache") or [] if p != java_path]
        data.update(javaInstallationsCache=[java_path, *known], javaInstallation=0, hideSettingsOnLaunch=True)
    options, old = list(data.get("customOptions") or []), ours.get("jvmArguments") or []
    for i in range(len(options) if old else 0):
        if options[i:i + len(old)] == old:
            del options[i:i + len(old)]
            break
    if any(re.fullmatch(r"-XX:\+Use\w+GC", a) for a in jvm_arguments):
        data["garbageCollector"] = "Custom"  # Java refuses to start with the mod's collector and another one
    # with forwardLogs the first Java waits, so the launcher sees the game end
    data.update(customOptions=[*options, *jvm_arguments], maxMemoryMB=ram_mb, forwardLogs=True)
    os.makedirs(os.path.dirname(config), exist_ok=True)
    for path, content in ((config, data), (note, {"java": "" if picked else java_path, "jvmArguments": jvm_arguments})):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(content, f, indent=2)


def recommended_ram_mb(game_directory: str, total_mb: Optional[int] = None) -> int:
    """Heap floor for big mod packs: 300+ mods at 4 GB spend most of loading in GC.
    Leaves the OS 4 GB; 0 means no floor."""
    mods = count_mods(game_directory)
    want = 8192 if mods >= 250 else 6144 if mods >= 100 else 0
    if not want:
        return 0
    if total_mb is None:
        try:
            import psutil
            total_mb = psutil.virtual_memory().total // (1024 * 1024)
        except Exception:
            return 0
    return min(want, max(0, total_mb - 4096))


GPU_PREFERENCES_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"


def prefer_high_performance_gpu(java_path: str) -> None:
    """Ask Windows to run this Java on the fast GPU (laptops otherwise may pick the integrated one).
    Same per-exe setting as Settings > Display > Graphics; an existing entry is the user's choice and stays."""
    if os.name != "nt" or not os.path.isabs(java_path):
        return
    import winreg
    path = os.path.normpath(java_path)
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, GPU_PREFERENCES_KEY, 0,
                                winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                winreg.QueryValueEx(key, path)
            except FileNotFoundError:
                winreg.SetValueEx(key, path, 0, winreg.REG_SZ, "GpuPreference=2;")
    except OSError:
        pass  # only a preference: the game must still start


def keep_full_speed(process: subprocess.Popen) -> None:
    """Ask Windows not to slow the game down while its window is behind others or minimized (Windows 11
    saves energy that way): loading a big pack is then much slower. Ends with the process."""
    if os.name != "nt":
        return
    import ctypes
    try:
        # PROCESS_POWER_THROTTLING_STATE: version 1, EXECUTION_SPEED is ours to decide, and it is off.
        state = (ctypes.c_ulong * 3)(1, 1, 0)
        ctypes.windll.kernel32.SetProcessInformation(
            ctypes.c_void_p(int(process._handle)), 4, ctypes.byref(state), ctypes.sizeof(state))
    except (AttributeError, OSError, TypeError, ValueError):
        pass  # only a preference (and older Windows lacks it): the game must still start


class GameLaunchPipeline:
    """
    Deep module encapsulating JVM arguments generation, options dictionary construction,
    engine/version existence verification, and Minecraft subprocess execution.
    Hides classpath details and minecraft_launcher_lib invocation behind a single entry point.
    """

    def __init__(self, mc_dir: Optional[str] = None, backend=None):
        self.mc_dir = mc_dir or os.path.join(os.getenv("APPDATA", ""), ".minecraft")
        self.backend = backend or DefaultLaunchBackendAdapter()

    def build_jvm_arguments(self, ram_mb: int = 4096, extra_args: str = "") -> list[str]:
        """Build JVM flags including min/max heap allocations and custom arguments."""
        effective_ram = max(512, int(ram_mb or 4096))
        # split on whitespace outside "..." (also mid-token: -javaagent:"C:\Program Files\a.jar"),
        # then drop the quotes: '"' can't appear in a Windows path. An unbalanced quote falls back to split().
        raw = extra_args or ""
        if raw.count('"') % 2 == 0:
            extra = [c for t in re.findall(r'(?:[^\s"]+|"[^"]*")+', raw) if (c := t.replace('"', ''))]
        else:
            extra = raw.split()
        # The user's own heap flags win: ours plus a smaller user -Xmx makes the JVM refuse to start.
        has_xmx = any(a.startswith("-Xmx") for a in extra)
        has_xms = any(a.startswith("-Xms") for a in extra)
        locale = [] if any(a.startswith("-Duser.language") for a in extra) else list(ENGLISH_JAVA)
        if has_xmx:
            return [*locale, *extra]
        # Xms = Xmx: growing the heap step by step during mod loading costs extra full GCs.
        # A user -Xms alone keeps the profile's -Xmx (dropping it left the JVM default max).
        return [f"-Xmx{effective_ram}m", *([] if has_xms else [f"-Xms{effective_ram}m"]), *locale, *extra]

    def build_launch_options(
        self,
        auth_session: dict,
        game_directory: str,
        ram_mb: int = 4096,
        extra_jvm: str = "",
        java_path: Optional[str] = None,
        launcher_name: str = "Vega Launcher",
        launcher_version: Optional[str] = None,
    ) -> dict:
        """Construct the options dict required by minecraft_launcher_lib."""
        if not launcher_version:
            from version_info import __version__
            launcher_version = __version__
        from server_instance import offline_player_id
        ram_mb = max(int(ram_mb or 4096), recommended_ram_mb(game_directory))
        name = auth_session.get("name") or auth_session.get("username") or "Player"
        options: dict[str, Any] = {
            "username": name,
            # Minecraft stops over an empty one: "Invalid UUID string"
            "uuid": auth_session.get("id") or auth_session.get("uuid") or offline_player_id(name).replace("-", ""),
            "token": auth_session.get("access_token") or auth_session.get("token", ""),
            "jvmArguments": self.build_jvm_arguments(ram_mb, extra_jvm),
            "launcherName": launcher_name,
            "launcherVersion": launcher_version,
            "gameDirectory": game_directory,
        }
        if java_path and os.path.isfile(java_path):  # a JDK folder "exists" but cannot be executed
            options["executablePath"] = java_path
        return options

    def is_engine_installed(self, version: str) -> bool:
        """The engine's `versions/<id>/<id>.json` exists (a bare folder is an aborted download)."""
        from runtime_provisioner import is_version_installed
        return is_version_installed(self.mc_dir, version)

    def is_loader_version(self, version: str) -> bool:
        """Return True if the version string represents an engine (Fabric, Forge, NeoForge, Quilt, OptiFine)."""
        vl = (version or "").lower()
        return any(k in vl for k in ("fabric-loader", "forge", "neoforge", "quilt", "optifine"))

    def detect_loader_type(self, version: str) -> str:
        """Extract the loader type from a version string."""
        vl = (version or "").lower()
        if "neoforge" in vl:
            return "neoforge"
        if "forge" in vl:
            return "forge"
        if "quilt" in vl:
            return "quilt"
        if "fabric" in vl:
            return "fabric"
        if "optifine" in vl:
            return "optifine"
        return "vanilla"

    def launch(
        self,
        profile_id: str,
        profile_data: dict,
        options: dict,
        creationflags: int = 0,
    ) -> LaunchSession:
        """Generate the command line from `options` (see build_launch_options) and spawn the Minecraft client process."""
        version = profile_data.get("version")
        if not version:
            raise ValueError(f"Profile '{profile_id}' does not specify a Minecraft version.")

        game_dir = profile_data.get("path")
        if not game_dir:
            raise ValueError(f"Profile '{profile_id}' does not have a valid directory path.")

        os.makedirs(game_dir, exist_ok=True)
        os.makedirs(self.mc_dir, exist_ok=True)

        boost = boost_arguments(options.get("executablePath", ""), self.detect_loader_type(version), game_dir, self.mc_dir)
        if boost:
            options = {**options, "jvmArguments": [*boost, *options.get("jvmArguments", [])]}
        cmd = self.backend.get_minecraft_command(version, self.mc_dir, options)
        if not cmd:
            raise RuntimeError(f"Failed to generate Minecraft launch command for version {version}.")

        prefer_high_performance_gpu(cmd[0])
        # On Windows, pass creationflags to prevent command prompt window from popping up
        proc = subprocess.Popen(
            cmd,
            cwd=game_dir,
            creationflags=creationflags,
        )
        keep_full_speed(proc)

        return LaunchSession(
            process=proc,
            pid=str(proc.pid),
            version=version,
            profile_id=profile_id,
            game_directory=game_dir,
        )
