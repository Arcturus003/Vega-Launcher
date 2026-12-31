from __future__ import annotations

import os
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
        return minecraft_launcher_lib.command.get_minecraft_command(version, mc_dir, options)


def recommended_ram_mb(game_directory: str, total_mb: Optional[int] = None) -> int:
    """Heap floor for big mod packs: 300+ mods at 4 GB spend most of loading in GC.
    Leaves the OS 4 GB; 0 means no floor."""
    try:
        mods = sum(1 for f in os.listdir(os.path.join(game_directory, "mods")) if f.lower().endswith(".jar"))
    except OSError:
        return 0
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
        import re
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
        if has_xmx:
            return extra
        # Xms = Xmx: growing the heap step by step during mod loading costs extra full GCs.
        # A user -Xms alone keeps the profile's -Xmx (dropping it left the JVM default max).
        return [f"-Xmx{effective_ram}m", *([] if has_xms else [f"-Xms{effective_ram}m"]), *extra]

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
        ram_mb = max(int(ram_mb or 4096), recommended_ram_mb(game_directory))
        options: dict[str, Any] = {
            "username": auth_session.get("name") or auth_session.get("username", "Player"),
            "uuid": auth_session.get("id") or auth_session.get("uuid", ""),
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

        return LaunchSession(
            process=proc,
            pid=str(proc.pid),
            version=version,
            profile_id=profile_id,
            game_directory=game_dir,
        )
