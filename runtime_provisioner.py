from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass
from functools import cmp_to_key
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

from PySide6.QtCore import QThread, Signal

import mc_versions
from java_provisioner import DEFAULT_JAVA_PROVISIONER
from i18n import tx
from mod_compat import compare_versions
from net import requests, save_response


def get_required_jvm_info(mc_version: Optional[str], mc_dir: Optional[str] = None) -> tuple[str, int]:
    """
    Determines the required Mojang JVM runtime component name and Java major version.
    Returns (component_name, major_version), e.g. ('java-runtime-gamma', 17).
    """
    base_ver = mc_versions.extract_base_version(mc_version) or "1.20.1"
    clean_dir = mc_dir or os.path.join(os.getenv("APPDATA", ""), ".minecraft")

    try:
        import minecraft_launcher_lib.runtime as rt
        info = rt.get_version_runtime_information(base_ver, clean_dir)
        if info and "name" in info:
            return str(info["name"]), int(info.get("javaMajorVersion", 17))
    except Exception:
        pass

    # Deterministic fallback according to Mojang specification
    try:
        parts = [int(p) for p in re.findall(r"\d+", base_ver)]
        if parts and parts[0] >= 26:
            return "java-runtime-epsilon", 25
        if len(parts) >= 2 and parts[0] == 1:
            minor = parts[1]
            patch = parts[2] if len(parts) > 2 else 0
            if minor >= 21 or (minor == 20 and patch >= 5):
                return "java-runtime-delta", 21
            if minor >= 18:
                return "java-runtime-gamma", 17
            if minor == 17:
                return "java-runtime-alpha", 16  # "beta" is Mojang's early Java 17 build
    except Exception:
        pass

    return "jre-legacy", 8


@dataclass(frozen=True)
class RuntimeSpec:
    """Typed specification for a Minecraft client or server runtime environment."""
    mc_version: str
    loader: str = "vanilla"  # "vanilla", "fabric", "quilt", "forge", "neoforge", "optifine", "purpur"
    loader_version: Optional[str] = None
    is_server: bool = False

    @property
    def normalized_loader(self) -> str:
        return self.loader.lower().strip()


def is_version_installed(mc_dir: Optional[str], version_id: Optional[str]) -> bool:
    """`versions/<id>/<id>.json` exists. A bare folder is what an aborted download leaves behind,
    and launching it fails with VersionNotFound instead of offering a reinstall."""
    if not mc_dir or not version_id:
        return False
    return os.path.isfile(os.path.join(mc_dir, "versions", version_id, f"{version_id}.json"))


def resolve_forge_version_id(mc_dir: str, mc_version: str, forge_version: str) -> str:
    """Id of the Forge engine just installed for `mc_version`: the standard `<mc>-forge-<ver>` if present,
    else the newest installed Forge (not NeoForge) of exactly that Minecraft version."""
    expected = f"{mc_version}-forge-{forge_version}"
    if is_version_installed(mc_dir, expected):
        return expected
    versions_dir = os.path.join(mc_dir, "versions")
    try:
        candidates = [
            d for d in os.listdir(versions_dir)
            if "forge" in d.lower() and "neoforge" not in d.lower()
            and mc_versions.extract_base_version(d, default=None) == mc_version
            and is_version_installed(mc_dir, d)
        ]
    except OSError:
        candidates = []
    if candidates:
        return max(candidates, key=lambda d: os.path.getmtime(os.path.join(versions_dir, d)))
    return expected


_NATIVES_PATCHED = False
_NATIVES_EXTRACT_LOCK = threading.Lock()


def ensure_safe_natives_extraction() -> None:
    """
    Patches minecraft_launcher_lib's extract_natives_file to serialize native extractions
    and exclude non-binary META-INF directory structures, preventing Windows
    [WinError 183] (FileExistsError) race conditions during multi-threaded library installs.
    """
    global _NATIVES_PATCHED
    if _NATIVES_PATCHED:
        return
    try:
        import minecraft_launcher_lib.natives
        import minecraft_launcher_lib.install
        import zipfile

        orig_extract = minecraft_launcher_lib.natives.extract_natives_file

        def _safe_extract_natives_file(filename: str, extract_path: str, extract_data: dict) -> None:
            try:
                os.makedirs(extract_path, exist_ok=True)
            except Exception:
                pass

            excludes = list(extract_data.get("exclude", [])) if isinstance(extract_data, dict) else []
            if "META-INF" not in excludes:
                excludes.extend(["META-INF", "META-INF/", "META-INF\\"])

            with _NATIVES_EXTRACT_LOCK:
                try:
                    with zipfile.ZipFile(filename, "r") as zf:
                        for member in zf.namelist():
                            if any(member.startswith(e) for e in excludes):
                                continue
                            try:
                                zf.extract(member, extract_path)
                            except FileExistsError:
                                pass
                            except Exception as ex:
                                if "WinError 183" in str(ex):
                                    pass
                                else:
                                    raise
                except Exception as e:
                    if "WinError 183" not in str(e):
                        orig_extract(filename, extract_path, extract_data)

        minecraft_launcher_lib.natives.extract_natives_file = _safe_extract_natives_file
        minecraft_launcher_lib.install.extract_natives_file = _safe_extract_natives_file
        _NATIVES_PATCHED = True
    except Exception:
        pass
    _ensure_default_http_timeout()
    _skip_chmod_on_windows()


def _skip_chmod_on_windows() -> None:
    """minecraft_launcher_lib runs `chmod +x` on each executable file of a downloaded Java. Windows does not
    need it, and where chmod.exe is on PATH (Git's Unix tools) every call opened a terminal window."""
    if os.name == "nt":
        import minecraft_launcher_lib.runtime as rt
        rt.subprocess = SimpleNamespace(run=lambda *args, **kwargs: None)  # chmod is that module's only use of it


def _patch_neoforge_versions() -> None:
    """minecraft_launcher_lib reads every NeoForge version as "1.<x>.<y>", so it finds none for Minecraft 26.x."""
    from minecraft_launcher_lib.mod_loader import _neoforge

    def _all():
        listed = _neoforge.get_requests_response_cache(_neoforge._API_URL).json()["versions"]
        return [(v, mc_versions.extract_base_version(f"neoforge-{v}", default=None)) for v in listed if not v.startswith("0.")]

    _neoforge.Neoforge.get_minecraft_versions = lambda self, stable_only: list(dict.fromkeys(mc for _, mc in _all() if mc))
    _neoforge.Neoforge.get_loader_versions = lambda self, minecraft_version, stable_only: [
        v for v, mc in reversed(_all()) if mc == minecraft_version and not (stable_only and re.search("alpha|beta", v))]


_DEFAULT_HTTP_TIMEOUT = (15, 60)  # (connect, read) seconds


def _ensure_default_http_timeout() -> None:
    """minecraft_launcher_lib calls requests without a timeout: a stalled server (seen with
    maven.fabricmc.net) froze engine installs and their progress bar forever. Calls that pass no
    timeout now get one, so a stall fails with an error the user can retry."""
    import requests
    if getattr(requests.Session.request, "_vega_default_timeout", False):
        return
    orig_request = requests.Session.request

    def request(self, method, url, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = _DEFAULT_HTTP_TIMEOUT
        return orig_request(self, method, url, **kwargs)

    request._vega_default_timeout = True
    requests.Session.request = request


class DefaultClientInstallerBackend:
    """Production adapter delegating to minecraft_launcher_lib."""
    # Patch is applied lazily in each install_* (importing minecraft_launcher_lib.install costs ~0.5 s at startup).
    def install_vanilla(self, version_id: str, mc_dir: str, callback: Optional[dict] = None) -> None:
        ensure_safe_natives_extraction()
        import minecraft_launcher_lib
        minecraft_launcher_lib.install.install_minecraft_version(version_id, mc_dir, callback=callback)

    def install_fabric(
        self,
        mc_version: str,
        mc_dir: str,
        loader_version: Optional[str] = None,
        callback: Optional[dict] = None,
        java: Optional[str] = None,
    ) -> str:
        ensure_safe_natives_extraction()
        import minecraft_launcher_lib
        if not loader_version:
            loader_version = minecraft_launcher_lib.fabric.get_latest_loader_version()
        if loader_version:
            leftover_meta_inf = os.path.join(mc_dir, "versions", f"fabric-loader-{loader_version}-{mc_version}", "natives", "META-INF")
            if os.path.isdir(leftover_meta_inf):
                try:
                    shutil.rmtree(leftover_meta_inf, ignore_errors=True)
                except Exception:
                    pass
        minecraft_launcher_lib.fabric.install_fabric(mc_version, mc_dir, loader_version=loader_version, callback=callback, java=java)
        return f"fabric-loader-{loader_version}-{mc_version}"

    def install_quilt(
        self,
        mc_version: str,
        mc_dir: str,
        loader_version: Optional[str] = None,
        callback: Optional[dict] = None,
        java: Optional[str] = None,
    ) -> str:
        ensure_safe_natives_extraction()
        import minecraft_launcher_lib
        # Resolve "latest" up front: the installed id always contains the loader version.
        loader_version = loader_version or minecraft_launcher_lib.quilt.get_latest_loader_version()
        minecraft_launcher_lib.quilt.install_quilt(mc_version, mc_dir, loader_version=loader_version, callback=callback, java=java)
        return f"quilt-loader-{loader_version}-{mc_version}"

    def install_forge(
        self,
        mc_version: str,
        mc_dir: str,
        forge_version: Optional[str] = None,
        callback: Optional[dict] = None,
        java: Optional[str] = None,
    ) -> str:
        ensure_safe_natives_extraction()
        import minecraft_launcher_lib
        if not forge_version:
            forge_version = minecraft_launcher_lib.forge.find_forge_version(mc_version)
            if not forge_version:
                raise Exception(f"Forge {mc_version} için bulunamadı.")
        target_version_arg = forge_version if f"{mc_version}-" in str(forge_version) else f"{mc_version}-{forge_version}"
        minecraft_launcher_lib.forge.install_forge_version(target_version_arg, mc_dir, callback=callback, java=java)
        return resolve_forge_version_id(mc_dir, mc_version, target_version_arg[len(mc_version) + 1:])

    def install_neoforge(
        self,
        mc_version: str,
        mc_dir: str,
        loader_version: Optional[str] = None,
        callback: Optional[dict] = None,
        java: Optional[str] = None,
    ) -> str:
        ensure_safe_natives_extraction()
        if not mc_versions.is_loader_supported_for_version("neoforge", mc_version):
            raise Exception(
                f"NeoForge yalnızca Minecraft 1.20.2 ve üzerini destekler ({mc_version} desteklenmiyor). "
                f"1.20.1 için lütfen Forge seçin."
            )
        import minecraft_launcher_lib.mod_loader
        _patch_neoforge_versions()
        neo = minecraft_launcher_lib.mod_loader.get_mod_loader("neoforge")
        clean_loader = re.sub(r"^neoforge[-_]?", "", loader_version, flags=re.IGNORECASE).strip() if loader_version else None
        if not clean_loader:
            try:
                clean_loader = neo.get_latest_loader_version(mc_version)
            except Exception as e:
                err_str = str(e)
                if "is not supported" in err_str.lower() or "unsupportedversion" in type(e).__name__.lower():
                    raise Exception(
                        f"NeoForge yalnızca Minecraft 1.20.2 ve üzerini destekler ({mc_version} desteklenmiyor). "
                        f"1.20.1 için lütfen Forge seçin."
                    ) from e
                raise
            if not clean_loader:
                raise Exception(f"NeoForge {mc_version} için bulunamadı veya desteklenmiyor.")
        try:
            installed_ver = neo.install(mc_version, mc_dir, loader_version=clean_loader, callback=callback, java=java)
        except Exception as e:
            err_str = str(e)
            if "is not supported" in err_str.lower() or "unsupportedversion" in type(e).__name__.lower():
                raise Exception(
                    f"NeoForge yalnızca Minecraft 1.20.2 ve üzerini destekler ({mc_version} desteklenmiyor). "
                    f"1.20.1 için lütfen Forge seçin."
                ) from e
            raise
        if not installed_ver:
            installed_ver = neo.get_installed_version(mc_version, clean_loader)
        return installed_ver if installed_ver else f"neoforge-{clean_loader}"

    def install_optifine(
        self,
        mc_version: str,
        mc_dir: str,
        loader_version: Optional[str] = None,
        callback: Optional[dict] = None,
        java: Optional[str] = None,
    ) -> str:
        import optifine_installer
        return optifine_installer.install(mc_version, mc_dir, loader_version, callback, java, self.install_vanilla)


class RuntimeProvisioner:
    """
    Deep module responsible for runtime detection, client engine installation
    (Vanilla, Fabric, Quilt, Forge, NeoForge, OptiFine), and server software provisioning
    (Purpur, Fabric, Forge, NeoForge).
    """
    def __init__(self, installer_backend=None, mc_dir: Optional[str] = None):
        self.backend = installer_backend or DefaultClientInstallerBackend()
        self.mc_dir = mc_dir or os.path.join(os.getenv("APPDATA", ""), ".minecraft")

    @staticmethod
    def guess_mc_version_from_mods(mods_dir: str) -> Optional[str]:
        """Most common Minecraft version in mod jar names, if it covers at least 3 jars and 30% of them."""
        try:
            jars = [f for f in os.listdir(mods_dir) if f.lower().endswith(".jar")]
        except OSError:
            return None
        counts: dict[str, int] = {}
        for name in jars:
            m = re.search(r"(?<![\d.])(1\.(?:[7-9]|\d{2})(?:\.\d{1,2})?)(?!\.?\d)", name)
            if m:
                counts[m.group(1)] = counts.get(m.group(1), 0) + 1
        if not counts:
            return None
        best = max(counts, key=counts.get)
        return best if counts[best] >= 3 and counts[best] >= 0.3 * len(jars) else None

    @staticmethod
    def detect_client_runtime(pdata: Optional[dict]) -> RuntimeSpec:
        if not pdata or not isinstance(pdata, dict):
            return RuntimeSpec(mc_version="1.20.1", loader="vanilla")

        mc_ver = str(pdata.get("game_version") or "")
        if not mc_ver:
            mc_ver = mc_versions.extract_base_version(pdata.get("version"))

        loader_val = str(pdata.get("loader") or "").lower().strip()
        if loader_val in ("fabric", "forge", "neoforge", "quilt"):
            return RuntimeSpec(mc_version=mc_ver, loader=loader_val)

        ver_str = str(pdata.get("version") or "").lower()
        for known in ("neoforge", "fabric", "quilt", "forge"):
            if known in ver_str:
                return RuntimeSpec(mc_version=mc_ver, loader=known)

        prof_path = pdata.get("path") or ""
        if prof_path and os.path.isdir(prof_path):
            mods_dir = os.path.join(prof_path, "mods")
            if os.path.isdir(mods_dir):
                try:
                    files = [f.lower() for f in os.listdir(mods_dir) if f.lower().endswith(".jar")]
                    neo_cnt = sum(1 for f in files if "neoforge" in f)
                    fab_cnt = sum(1 for f in files if "fabric" in f)
                    quilt_cnt = sum(1 for f in files if "quilt" in f)
                    forge_cnt = sum(1 for f in files if "forge" in f and "neoforge" not in f)
                    counts = {"neoforge": neo_cnt, "fabric": fab_cnt, "quilt": quilt_cnt, "forge": forge_cnt}
                    top_loader = max(counts, key=counts.get)
                    if counts[top_loader] > 0:
                        return RuntimeSpec(mc_version=mc_ver, loader=top_loader)
                except Exception:
                    pass

        return RuntimeSpec(mc_version=mc_ver, loader="vanilla")

    @staticmethod
    def _version_inside_server_jar(jar_path: str) -> Optional[str]:
        """Game version named inside server.jar: Paper/Purpur and vanilla bundlers list it in
        META-INF/versions.list (and version.json), the Fabric server launcher in install.properties."""
        import zipfile
        try:
            with zipfile.ZipFile(jar_path) as z:
                names = set(z.namelist())
                if "install.properties" in names:
                    m = re.search(r'(?m)^game-version=(\S+)', z.read("install.properties").decode("utf-8", "replace"))
                    if m:
                        return m.group(1)
                if "META-INF/versions.list" in names:
                    for line in z.read("META-INF/versions.list").decode("utf-8", "replace").splitlines():
                        parts = line.split("\t")
                        if len(parts) >= 2 and re.fullmatch(r'\d+\.\d+(?:\.\d+)?', parts[1]):
                            return parts[1]
                if "version.json" in names:
                    vid = json.loads(z.read("version.json").decode("utf-8", "replace")).get("id")
                    if vid and re.fullmatch(r'\d+\.\d+(?:\.\d+)?', str(vid)):
                        return str(vid)
        except (OSError, zipfile.BadZipFile, ValueError, KeyError):
            pass
        return None

    @staticmethod
    def _loader_inside_server_jar(jar_path: str) -> Optional[str]:
        import zipfile
        try:
            with zipfile.ZipFile(jar_path) as z:
                names = set(z.namelist())
                if "install.properties" in names:
                    return "fabric"
                if "META-INF/versions.list" in names:
                    listing = z.read("META-INF/versions.list").decode("utf-8", "replace").lower()
                    for name in ("purpur", "paper", "spigot"):
                        if name in listing:
                            return name
        except (OSError, zipfile.BadZipFile):
            pass
        return None

    @staticmethod
    def active_server_engine(server_dir: str | Path) -> Optional[RuntimeSpec]:
        """The engine that really starts, read from run.bat or server.jar; libraries/ can still hold the one used
        before a software switch. None when neither file names it."""
        run_bat = os.path.join(str(server_dir), "run.bat")
        if os.path.exists(run_bat):
            try:
                with open(run_bat, "r", encoding="utf-8", errors="replace") as f:
                    m = re.search(r'libraries[\\/]net[\\/](minecraftforge|neoforged)[\\/]\w+[\\/]([^\\/\s]+)[\\/]', f.read())
            except OSError:
                return None
            if not m:
                return None
            loader, version = "forge" if m.group(1) == "minecraftforge" else "neoforge", m.group(2)
            if "-" in version:  # Forge folders: <minecraft>-<forge>
                mc, version = version.split("-", 1)
            else:
                mc = mc_versions.extract_base_version(f"neoforge-{version}")
            return RuntimeSpec(mc_version=mc, loader=loader, loader_version=version, is_server=True)
        jar = os.path.join(str(server_dir), "server.jar")
        loader = RuntimeProvisioner._loader_inside_server_jar(jar)
        if not loader:
            return RuntimeProvisioner._old_forge_inside_server_jar(jar)
        return RuntimeSpec(mc_version=RuntimeProvisioner._version_inside_server_jar(jar), loader=loader,
                           loader_version=RuntimeProvisioner._fabric_loader_inside_server_jar(jar), is_server=True)

    @staticmethod
    def _old_forge_inside_server_jar(jar_path: str) -> Optional[RuntimeSpec]:
        """Forge before 1.17 names its Minecraft version only in the manifest, as the vanilla jar it starts."""
        import zipfile
        try:
            with zipfile.ZipFile(jar_path) as z:
                manifest = re.sub(r"\r?\n ", "", z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace"))  # wrapped lines
        except (OSError, zipfile.BadZipFile, KeyError):
            return None
        if not re.search(r"(?m)^Main-Class: (?:net\.minecraftforge|cpw\.mods)\.", manifest):
            return None
        mc = re.search(r"minecraft_server\.(\d+(?:\.\d+)+)\.jar|/net/minecraft/server/(\d+(?:\.\d+)+)", manifest)
        forge = re.search(r"--fml\.forgeVersion (\S+)", manifest)
        return RuntimeSpec(mc_version=mc.group(1) or mc.group(2), loader="forge",
                           loader_version=forge.group(1) if forge else None, is_server=True) if mc else None

    @staticmethod
    def _fabric_loader_inside_server_jar(jar_path: str) -> Optional[str]:
        import zipfile
        try:
            with zipfile.ZipFile(jar_path) as z:
                m = re.search(r'(?m)^fabric-loader-version=(\S+)', z.read("install.properties").decode("utf-8", "replace"))
                return m.group(1) if m else None
        except (OSError, zipfile.BadZipFile, KeyError):
            return None

    @staticmethod
    def detect_server_runtime(server_dir: str | Path) -> RuntimeSpec:
        s_dir = str(server_dir)
        if not s_dir or not os.path.exists(s_dir):
            return RuntimeSpec(mc_version="1.20.1", loader="purpur", is_server=True)

        loader = "purpur"
        version = None
        try:
            files = os.listdir(s_dir)
            jar_files = [f.lower() for f in files if f.lower().endswith(".jar") and f.lower() != "installer.jar"]

            for jf in jar_files:
                if "purpur" in jf:
                    loader = "purpur"
                    break
                elif "paper" in jf:
                    loader = "paper"
                    break
                elif "spigot" in jf:
                    loader = "spigot"
                    break
                elif "neoforge" in jf:
                    loader = "neoforge"
                    break
                elif "forge" in jf:
                    loader = "forge"
                    break
                elif "fabric" in jf:
                    loader = "fabric"
                    break

            libs_dir = os.path.join(s_dir, "libraries")
            if os.path.exists(libs_dir):
                if os.path.exists(os.path.join(libs_dir, "net", "neoforged")):
                    loader = "neoforge"
                elif os.path.exists(os.path.join(libs_dir, "net", "minecraftforge")):
                    loader = "forge"
                elif os.path.exists(os.path.join(libs_dir, "net", "fabricmc")):
                    loader = "fabric"

            # libraries/ may be left over from the previous engine, so what run.bat or server.jar says wins
            active = RuntimeProvisioner.active_server_engine(s_dir)
            if active:
                loader, version = active.loader, active.mc_version
            elif not os.path.exists(os.path.join(s_dir, "run.bat")):
                version = RuntimeProvisioner._version_inside_server_jar(os.path.join(s_dir, "server.jar"))

            # Forge/NeoForge installers leave no versioned jar; libraries/net/minecraft/server/<mc> names the game version
            if not version and os.path.isdir(libs_dir):
                for parts in (("net", "minecraft", "server"), ("net", "fabricmc", "intermediary")):
                    p = os.path.join(libs_dir, *parts)
                    found = {m.group(1) for d in (os.listdir(p) if os.path.isdir(p) else [])
                             if (m := re.match(r'(\d+\.\d+(?:\.\d+)?)(?:-|$)', d))}  # "1.20.4-20231207..." too
                    if found:
                        version = max(found, key=lambda v: [int(x) for x in v.split(".")])
                        break
                if not version:
                    p = os.path.join(libs_dir, "net", "minecraftforge", "forge")
                    for d in (os.listdir(p) if os.path.isdir(p) else []):
                        m = re.match(r'(\d+\.\d+(?:\.\d+)?)-', d)
                        if m:
                            version = m.group(1)
                            break

            if not version:
                version = RuntimeProvisioner._version_inside_server_jar(os.path.join(s_dir, "server.jar"))

            for jf in ([] if version else jar_files):
                match = re.search(r'(?<![\d\.])(1\.(?:[7-9]|\d{2})(?:\.\d+)?)(?![\d\.])', jf)
                if match:
                    version = match.group(1)
                    break

            if not version:
                for f in files:
                    if f.lower().endswith((".txt", ".json", ".log")):
                        fpath = os.path.join(s_dir, f)
                        try:
                            with open(fpath, "r", encoding="utf-8", errors="ignore") as fh:
                                content = fh.read(2048)
                                match = re.search(r'Minecraft (1\.\d+(\.\d+)?)', content)
                                if match:
                                    version = match.group(1)
                                    break
                        except Exception:
                            pass
        except Exception:
            pass

        return RuntimeSpec(
            mc_version=version if version else "1.20.1",
            loader=loader,
            is_server=True,
        )

    def find_installed_loader_version(self, mc_version: Optional[str], loader: Optional[str],
                                      mc_dir: Optional[str] = None, loader_version: Optional[str] = None) -> Optional[str]:
        """Newest (or exactly `loader_version`) installed engine id in `<mc_dir>/versions/` for exactly this Minecraft version and loader, or None.
        Matches the parsed Minecraft version, so "1.21" no longer picks "fabric-loader-x-1.21.4"."""
        target_mc_dir = mc_dir or self.mc_dir
        mc_version = str(mc_version or "")
        loader_norm = str(loader or "vanilla").strip().lower()
        if not target_mc_dir or not mc_version:
            return None
        if loader_norm == "vanilla":
            return mc_version if is_version_installed(target_mc_dir, mc_version) else None

        try:
            entries = sorted(os.listdir(os.path.join(str(target_mc_dir), "versions")),
                             key=cmp_to_key(compare_versions), reverse=True)
        except OSError:
            return None
        for entry in entries:
            low = entry.lower()
            if loader_version and not re.search(rf"(?<![\d.]){re.escape(loader_version.lower())}(?![\d.])", low):
                continue
            if loader_norm == "forge":
                is_loader = "forge" in low and "neoforge" not in low
            else:
                is_loader = loader_norm in low
            if (is_loader and mc_versions.extract_base_version(entry, default=None) == mc_version
                    and is_version_installed(target_mc_dir, entry)):
                return entry
        return None

    def ensure_java_runtime(
        self,
        mc_version: str,
        mc_dir: Optional[str] = None,
        callback: Optional[dict] = None,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        lang: str = "tr",
    ) -> str:
        """
        Guarantees that a compatible Java runtime is present.
        If no compatible system Java is detected (e.g. clean Windows / Sandbox),
        Mojang's official JVM runtime is downloaded and verified in .minecraft/runtime/.
        Returns the absolute path to java.exe.
        """
        import minecraft_launcher_lib.runtime as rt

        target_mc_dir = mc_dir or self.mc_dir
        component, req_major = get_required_jvm_info(mc_version, target_mc_dir)

        # 0. Check if portable Temurin runtime is already installed
        try:
            temurin_exe = DEFAULT_JAVA_PROVISIONER.find_portable_temurin(req_major, target_mc_dir)
            if temurin_exe and os.path.isfile(temurin_exe):
                return temurin_exe
        except Exception:
            pass

        # 1. Check if Mojang runtime is already installed in target_mc_dir or default mc_dir
        for candidate_dir in [target_mc_dir, os.path.join(os.getenv("APPDATA", ""), ".minecraft")]:
            if candidate_dir:
                try:
                    mojang_exe = rt.get_executable_path(component, candidate_dir)
                    # it must run: a cut download leaves a broken java.exe behind
                    if mojang_exe and os.path.isfile(mojang_exe) and DEFAULT_JAVA_PROVISIONER.is_java_compatible(mojang_exe, req_major):
                        return mojang_exe
                except Exception:
                    pass

        # 2. Check if a suitable system Java exists (satisfying strict generation match for req_major)
        sys_java = DEFAULT_JAVA_PROVISIONER.find_system_compatible_java(req_major)
        if sys_java:
            return sys_java


        # 3. Clean machine / sandbox: Automatically provision Mojang runtime
        status_msg = (
            tx(f"Downloading Mojang Java {req_major} runtime...", f"Mojang Java {req_major} çalışma ortamı indiriliyor...", lang)
        )
        if on_progress:
            on_progress(0, 0, status_msg)
        if callback and "setStatus" in callback:
            callback["setStatus"](status_msg)

        _skip_chmod_on_windows()
        try:
            rt.install_jvm_runtime(component, target_mc_dir, callback=callback)
        except Exception as dl_err:
            raise RuntimeError(
                tx(f"Java {req_major} runtime could not be installed: {dl_err}\nPlease check your internet connection.", f"Java {req_major} çalışma ortamı indirilemedi: {dl_err}\nLütfen internet bağlantınızı kontrol edin.", lang)
            ) from dl_err

        mojang_exe = rt.get_executable_path(component, target_mc_dir)
        if mojang_exe and os.path.isfile(mojang_exe):
            return mojang_exe

        raise RuntimeError(
            tx(f"Could not locate java executable for component {component}.", f"Java çalışma ortamı doğrulanamadı ({component}).", lang)
        )

    def install_client_runtime(
        self,
        spec: RuntimeSpec,
        mc_dir: Optional[str] = None,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        lang: str = "tr",
    ) -> str:
        target_mc_dir = mc_dir or self.mc_dir
        loader = spec.normalized_loader
        mc_ver = spec.mc_version
        cancel_msg = tx("Download cancelled by user.", "İndirme kullanıcı tarafından iptal edildi.", lang)

        def _cancelled() -> bool:
            return bool(is_cancelled and is_cancelled())

        # minecraft_launcher_lib reports each stage (libraries, assets, Java runtime, loader...)
        # with its own setMax and a count from 0. Mapping each stage to 0-100 made the bar jump
        # back many times; instead every new stage fills 60% of what is left, so one bar only
        # moves forward and reaches 100 when the install returns.
        stage = {"max": 0, "base": 0.0, "span": 0.0, "shown": 0}

        def _set_status(txt: str):
            if _cancelled():
                raise Exception(cancel_msg)
            if on_progress:
                on_progress(0, 0, txt)

        def _set_max(m: int):
            if not m or m <= 0:
                return
            stage["max"] = m
            stage["base"] = float(stage["shown"])
            stage["span"] = (99.0 - stage["base"]) * 0.6

        def _set_progress(p: int):
            if _cancelled():
                raise Exception(cancel_msg)
            if on_progress and stage["max"] > 0:
                frac = min(1.0, max(0.0, p / stage["max"]))
                pct = int(stage["base"] + stage["span"] * frac)
                if pct > stage["shown"]:
                    stage["shown"] = pct
                    on_progress(pct, 100, "")

        cb = {
            "setStatus": _set_status,
            "setProgress": _set_progress,
            "setMax": _set_max,
        }

        if _cancelled():
            raise Exception(cancel_msg)

        installers = {
            "fabric": ("Fabric", self.backend.install_fabric),
            "quilt": ("Quilt", self.backend.install_quilt),
            "forge": ("Forge", self.backend.install_forge),
            "neoforge": ("NeoForge", self.backend.install_neoforge),
            "optifine": ("OptiFine", self.backend.install_optifine),
        }
        if loader not in installers:  # vanilla, and unknown loaders fall back to it
            if on_progress:
                on_progress(0, 0, tx(f"Downloading Vanilla {mc_ver}...", f"Vanilla {mc_ver} indiriliyor...", lang))
            self.backend.install_vanilla(mc_ver, target_mc_dir, callback=cb)
            return mc_ver

        name, install = installers[loader]
        if on_progress:
            on_progress(0, 0, tx(f"Installing {name} {mc_ver}...", f"{name} {mc_ver} kuruluyor...", lang))
        # This Java only runs the installer, and Quilt's needs 17 even for a Java 8 game.
        java_for = "1.20.1" if loader == "quilt" and mc_versions.required_java_major(mc_ver) < 17 else mc_ver
        java_path = self.ensure_java_runtime(java_for, target_mc_dir, callback=cb, on_progress=on_progress, lang=lang)
        return install(mc_ver, target_mc_dir, spec.loader_version, callback=cb, java=java_path)

    def provision_server_runtime(
        self,
        software: str,
        version: str,
        target_path: str,
        on_progress: Optional[Callable[[int], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        lang: str = "tr",
        accept_loader: Optional[Callable[[str], bool]] = None,
    ) -> Path:
        """`accept_loader` marks an upgrade the mods asked for: take the newest build, and raise before touching
        the server when even that one does not satisfy them."""
        def _log(msg: str):
            if on_log:
                on_log(msg)

        def _prog(pct: int):
            if on_progress:
                on_progress(pct)

        def _cancelled() -> bool:
            return bool(is_cancelled and is_cancelled())

        from mod_manager import ModrinthAPI

        url = ""
        loader_version = ""
        is_installer = False

        if "purpur" in software.lower():
            url = f"https://api.purpurmc.org/v2/purpur/{version}/latest/download"
        elif "fabric" in software.lower():
            _log(tx("Fetching Fabric metadata...", "Fabric meta verileri alınıyor...", lang))
            req_meta = urllib.request.Request("https://meta.fabricmc.net/v2/versions/loader", headers=ModrinthAPI.HEADERS)
            with urllib.request.urlopen(req_meta, timeout=15) as meta_resp:
                meta_json = json.loads(meta_resp.read().decode("utf-8"))
                latest_loader = next((item["version"] for item in meta_json if item.get("stable")), None)
                if not latest_loader and meta_json:
                    latest_loader = meta_json[0].get("version")
                if not latest_loader:
                    latest_loader = "0.15.11"
                loader_version = latest_loader
            url = f"https://meta.fabricmc.net/v2/versions/loader/{version}/{latest_loader}/1.0.1/server/jar"
        elif "forge" in software.lower() and "neoforge" not in software.lower():
            _log(tx("Fetching Forge version data...", "Forge sürüm verileri alınıyor...", lang))
            req_forge = urllib.request.Request("https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json", headers=ModrinthAPI.HEADERS)
            with urllib.request.urlopen(req_forge, timeout=15) as forge_resp:
                forge_data = json.loads(forge_resp.read().decode("utf-8"))
                promos = forge_data.get("promos", {})
                stable, newest = promos.get(f"{version}-recommended"), promos.get(f"{version}-latest")
                forge_version = loader_version = (newest or stable) if accept_loader else (stable or newest)
                if not forge_version:
                    raise Exception(tx(f"Forge version not found for {version}.", f"{version} için Forge sürümü bulunamadı.", lang))
                url = f"https://maven.minecraftforge.net/net/minecraftforge/forge/{version}-{forge_version}/forge-{version}-{forge_version}-installer.jar"
            is_installer = True
        elif "neoforge" in software.lower():
            _log(tx("Fetching NeoForge version data...", "NeoForge sürüm verileri alınıyor...", lang))
            req_neo = urllib.request.Request("https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge", headers=ModrinthAPI.HEADERS)
            with urllib.request.urlopen(req_neo, timeout=15) as neo_resp:
                neo_data = json.loads(neo_resp.read().decode("utf-8"))
                versions = neo_data.get("versions", [])
                # 1.21.1 -> "21.1.", 26.4 -> "26.4.0."
                m = re.match(r"^(?:1\.)?(\d+)(?:\.(\d+))?(?:\.(\d+))?$", version)
                if not m or not mc_versions.is_loader_supported_for_version("neoforge", version):
                    raise Exception(tx(f"NeoForge version is not supported for {version}.", f"{version} için NeoForge sürümü desteklenmiyor.", lang))
                prefix = f"{m.group(1)}.{m.group(2) or '0'}." + ("" if version.startswith("1.") else f"{m.group(3) or '0'}.")
                valid_versions = [v for v in versions if v.startswith(prefix)]
                if not valid_versions:
                    raise Exception(tx(f"NeoForge version not found for {version}.", f"{version} için NeoForge sürümü bulunamadı.", lang))
                valid_versions.sort(key=lambda x: [int(p) for p in x.split(".") if p.isdigit()])
                latest = loader_version = valid_versions[-1]
                url = f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{latest}/neoforge-{latest}-installer.jar"
            is_installer = True
        else:
            raise Exception(tx("Unsupported software.", "Desteklenmeyen yazılım.", lang))

        if accept_loader and not accept_loader(loader_version):
            raise Exception(tx(f"The newest available build ({loader_version}) is still too old for the mods.",
                               f"Bulunan en yeni sürüm ({loader_version}) de modlar için yeterli değil.", lang))

        _log(tx(f"[INFO] Downloading: {software} {version}", f"[BİLGİ] İndiriliyor: {software} {version}", lang))
        server_dir = os.path.dirname(target_path)
        os.makedirs(server_dir, exist_ok=True)
        download_path = os.path.join(server_dir, "installer.jar") if is_installer else target_path

        with requests.get(url, headers=ModrinthAPI.HEADERS, stream=True, timeout=20) as response:
            response.raise_for_status()
            total_size = int(response.headers.get("Content-Length") or 0)

            def _on_written(downloaded: int):
                if _cancelled():
                    raise Exception(tx("Server download cancelled.", "Sunucu indirme işlemi iptal edildi.", lang))
                # -1 = unknown length: the UI shows a busy bar instead of a stuck 0%
                _prog(min(100, int(downloaded * 100 / total_size)) if total_size > 0 else -1)

            save_response(response, download_path, _on_written)

        # A Forge/NeoForge run.bat left from the previous engine would still win over the new one
        old_scripts = []
        for script in ("run.bat", "run.sh"):
            old = os.path.join(server_dir, script)
            if os.path.exists(old):
                try:
                    os.replace(old, old + ".old")
                    old_scripts.append(old)
                    _log(tx(f"[INFO] Old {script} renamed to {script}.old (previous engine).",
                            f"[BİLGİ] Eski {script}, {script}.old olarak yeniden adlandırıldı (önceki motor).", lang))
                except OSError as e:
                    _log(tx(f"[WARNING] Could not rename old {script}: {e}",
                            f"[UYARI] Eski {script} yeniden adlandırılamadı: {e}", lang))

        if is_installer:
            _log(tx(f"[INFO] Installing {software}, please wait...", f"[BİLGİ] {software} kuruluyor, lütfen bekleyin...", lang))
            _prog(-1)  # installer run has no measurable progress
            installer_path = download_path
            try:
                try:
                    java_exe = self.ensure_java_runtime(version, self.mc_dir, lang=lang)
                except Exception:
                    java_exe = next(filter(None, map(DEFAULT_JAVA_PROVISIONER.find_system_compatible_java, (17, 21))), "java")

                from java_provisioner import console_java
                process = subprocess.Popen(
                    [console_java(java_exe), "-jar", installer_path, "--installServer"],
                    cwd=server_dir,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                for line in iter(process.stdout.readline, ""):
                    if _cancelled():
                        try:
                            process.terminate()
                            process.wait(timeout=2)
                        except Exception:
                            try:
                                process.kill()
                            except Exception:
                                pass
                        raise Exception(tx("Server download cancelled.", "Sunucu indirme işlemi iptal edildi.", lang))
                    if line:
                        _log(tx(f"Installing: {line.strip()[:80]}", f"Kurulum: {line.strip()[:80]}", lang))
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    if _cancelled():
                        try:
                            process.kill()
                        except Exception:
                            pass
                        raise Exception(tx("Server download cancelled.", "Sunucu indirme işlemi iptal edildi.", lang))
                    process.wait()

                if _cancelled():
                    try:
                        process.kill()
                    except Exception:
                        pass
                    raise Exception(tx("Server download cancelled.", "Sunucu indirme işlemi iptal edildi.", lang))

                if process.returncode == 0:
                    _log(tx(f"[INFO] {software} installation completed.", f"[BİLGİ] {software} kurulumu tamamlandı.", lang))
                    # Only Forge before 1.17 is started as server.jar; a newer run.bat calls its forge-*-shim.jar by name
                    has_run_bat = os.path.exists(os.path.join(server_dir, "run.bat"))
                    for f in [] if has_run_bat else os.listdir(server_dir):
                        f_low = f.lower()
                        if (f.startswith("forge-") or f.startswith("neoforge-") or f_low.startswith("forge-") or f_low.startswith("neoforge-")) and f_low.endswith(".jar") and not f_low.endswith("-shim.jar"):  # a shim is the previous engine's
                            try:
                                os.replace(os.path.join(server_dir, f), os.path.join(server_dir, "server.jar"))
                                break
                            except Exception:
                                pass
                else:
                    raise Exception(
                        tx(f"{software} installation failed (Code: {process.returncode}).", f"{software} kurulumu başarısız oldu (Kod: {process.returncode}).", lang)
                    )
            except BaseException:
                for old in old_scripts:  # the previous engine must still start after a failed or cancelled install
                    try:
                        os.replace(old + ".old", old)
                    except OSError:
                        pass
                raise
            finally:
                if os.path.exists(installer_path):
                    try:
                        os.remove(installer_path)
                    except Exception:
                        pass

        # Otomatik Playit.gg İndirme
        _log(tx("Downloading Playit.gg plugin/mod...", "Playit.gg altyapısı indiriliyor...", lang))
        try:
            playit_url = ""
            dest_folder = ""
            if "purpur" in software.lower():
                playit_url = "https://github.com/playit-cloud/playit-minecraft-plugin/releases/latest/download/playit-minecraft-plugin.jar"
                dest_folder = "plugins"
            elif any(k in software.lower() for k in ("fabric", "forge", "neoforge")):
                loader_id = "fabric"
                if "forge" in software.lower() and "neoforge" not in software.lower():
                    loader_id = "forge"
                elif "neoforge" in software.lower():
                    loader_id = "neoforge"

                req_playit = urllib.request.Request(
                    f"https://api.modrinth.com/v2/project/playit-companion/version?game_versions=[%22{version}%22]&loaders=[%22{loader_id}%22]",
                    headers=ModrinthAPI.HEADERS,
                )
                with urllib.request.urlopen(req_playit, timeout=15) as playit_resp:
                    playit_json = json.loads(playit_resp.read().decode("utf-8"))
                    if playit_json and playit_json[0].get("files"):
                        files = playit_json[0]["files"]
                        playit_url = next((f for f in files if f.get("primary")), files[0])["url"]
                if not playit_url:
                    _log(tx(f"[WARNING] Playit Companion has no {loader_id} build for Minecraft {version}. For an internet address, "
                            "run the Playit app (https://playit.gg/download) next to the server and add a Minecraft Java tunnel to port 25565.",
                            f"[UYARI] Playit Companion'ın Minecraft {version} için {loader_id} sürümü yok. İnternet adresi için sunucuyla birlikte "
                            "Playit uygulamasını (https://playit.gg/download) çalıştırıp 25565 portuna bir Minecraft Java tüneli ekleyin.", lang))
                dest_folder = "mods"
                # Playit Companion on Fabric needs Fabric API; without it every new Fabric server crashed on first start
                for dep in (playit_json[0].get("dependencies") or []) if playit_json else []:
                    if dep.get("dependency_type") != "required" or not dep.get("project_id"):
                        continue
                    req_dep = urllib.request.Request(
                        f"https://api.modrinth.com/v2/project/{dep['project_id']}/version?game_versions=[%22{version}%22]&loaders=[%22{loader_id}%22]",
                        headers=ModrinthAPI.HEADERS,
                    )
                    with urllib.request.urlopen(req_dep, timeout=15) as dep_resp:
                        dep_versions = json.loads(dep_resp.read().decode("utf-8"))
                    if not dep_versions or not dep_versions[0].get("files"):
                        raise RuntimeError(f"required dependency {dep['project_id']} has no {loader_id} {version} build")
                    dep_file = next((f for f in dep_versions[0]["files"] if f.get("primary")), dep_versions[0]["files"][0])
                    os.makedirs(os.path.join(server_dir, "mods"), exist_ok=True)
                    # shortcut: same mod detected by file-name stem ("fabric-api-"), upgrade to hash lookup if names diverge
                    stem = re.split(r'-\d', dep_file["filename"], maxsplit=1)[0].lower() + "-"
                    if any(n.lower().startswith(stem) for n in os.listdir(os.path.join(server_dir, "mods"))):
                        continue  # e.g. Fabric API already copied in from an imported client profile
                    with urllib.request.urlopen(urllib.request.Request(dep_file["url"], headers=ModrinthAPI.HEADERS), timeout=60) as d_resp:
                        data = d_resp.read()
                    with open(os.path.join(server_dir, "mods", dep_file["filename"]), "wb") as df:
                        df.write(data)
                    _log(tx(f"[INFO] Installed required dependency {dep_file['filename']}.",
                            f"[BİLGİ] Gerekli bağımlılık kuruldu: {dep_file['filename']}.", lang))

            if playit_url and dest_folder:
                os.makedirs(os.path.join(server_dir, dest_folder), exist_ok=True)
                playit_target = os.path.join(server_dir, dest_folder, f"playit-{software.split(' ')[0].lower()}.jar")
                req_dl = urllib.request.Request(playit_url, headers=ModrinthAPI.HEADERS)
                with urllib.request.urlopen(req_dl, timeout=15) as p_resp:
                    with open(playit_target, "wb") as pf:
                        pf.write(p_resp.read())
                _log(tx("[INFO] Playit.gg installed successfully.", "[BİLGİ] Playit.gg başarıyla kuruldu.", lang))
        except Exception as pe:
            _log(tx(f"[WARNING] Could not auto-download Playit.gg: {pe}", f"[UYARI] Playit.gg otomatik indirilemedi: {pe}", lang))

        _prog(100)
        _log(tx("[INFO] Software downloaded and installed successfully!", "[BİLGİ] Yazılım başarıyla indirildi ve kuruldu!", lang))
        return Path(target_path)


DEFAULT_PROVISIONER = RuntimeProvisioner()



# --- Reusable Qt Thread Adapter ---

class RuntimeInstallThread(QThread):
    progress_val = Signal(int)
    progress_update = Signal(str)
    task_finished = Signal(bool, str)

    def __init__(
        self,
        spec: RuntimeSpec,
        mc_dir: Optional[str] = None,
        provisioner: Optional[RuntimeProvisioner] = None,
        lang: str = "tr",
    ):
        super().__init__()
        self.spec = spec
        self.mc_dir = mc_dir
        self.provisioner = provisioner or DEFAULT_PROVISIONER
        self.lang = lang
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        try:
            def on_progress(cur: int, tot: int, text: str):
                if cur > 0:
                    self.progress_val.emit(cur)
                if text:
                    self.progress_update.emit(text)

            installed_ver = self.provisioner.install_client_runtime(
                self.spec,
                mc_dir=self.mc_dir,
                on_progress=on_progress,
                is_cancelled=lambda: self._is_cancelled,
                lang=self.lang,
            )
            self.progress_val.emit(100)
            self.task_finished.emit(True, installed_ver)
        except Exception as e:
            self.task_finished.emit(False, str(e))
