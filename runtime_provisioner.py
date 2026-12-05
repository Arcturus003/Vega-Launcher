from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QThread, Signal

from java_provisioner import DEFAULT_WINDOWS_JAVA_GLOBS, get_java_major_version
from i18n import tx


def get_required_jvm_info(mc_version: Optional[str], mc_dir: Optional[str] = None) -> tuple[str, int]:
    """
    Determines the required Mojang JVM runtime component name and Java major version.
    Returns (component_name, major_version), e.g. ('java-runtime-gamma', 17).
    """
    base_ver = RuntimeProvisioner.extract_base_version(mc_version) or "1.20.1"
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
        if len(parts) >= 2 and parts[0] == 1:
            minor = parts[1]
            patch = parts[2] if len(parts) > 2 else 0
            if minor >= 21 or (minor == 20 and patch >= 5):
                return "java-runtime-delta", 21
            if minor >= 18:
                return "java-runtime-gamma", 17
            if minor == 17:
                return "java-runtime-beta", 16
    except Exception:
        pass

    return "jre-legacy", 8


@dataclass(frozen=True)
class RuntimeSpec:
    """Typed specification for a Minecraft client or server runtime environment."""
    mc_version: str
    loader: str = "vanilla"  # "vanilla", "fabric", "quilt", "forge", "neoforge", "purpur"
    loader_version: Optional[str] = None
    is_server: bool = False

    @property
    def normalized_loader(self) -> str:
        return self.loader.lower().strip()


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
        if loader_version:
            minecraft_launcher_lib.quilt.install_quilt(mc_version, mc_dir, loader_version=loader_version, callback=callback, java=java)
            return f"quilt-loader-{loader_version}-{mc_version}"
        else:
            minecraft_launcher_lib.quilt.install_quilt(mc_version, mc_dir, callback=callback, java=java)
            return f"quilt-loader-{mc_version}"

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

        # Forge sürüm adını klasör mtime veya doğrudan ID ile doğrula
        versions_dir = os.path.join(mc_dir, "versions")
        if os.path.isdir(versions_dir):
            forge_dirs = []
            for d in os.listdir(versions_dir):
                if "forge" in d.lower() and mc_version in d:
                    dpath = os.path.join(versions_dir, d)
                    if os.path.isdir(dpath):
                        forge_dirs.append((d, os.path.getmtime(dpath)))
            if forge_dirs:
                forge_dirs.sort(key=lambda x: x[1], reverse=True)
                return forge_dirs[0][0]
        return f"{mc_version}-forge-{forge_version}"

    def install_neoforge(
        self,
        mc_version: str,
        mc_dir: str,
        loader_version: Optional[str] = None,
        callback: Optional[dict] = None,
        java: Optional[str] = None,
    ) -> str:
        ensure_safe_natives_extraction()
        if not RuntimeProvisioner.is_loader_supported_for_version("neoforge", mc_version):
            raise Exception(
                f"NeoForge yalnızca Minecraft 1.20.2 ve üzerini destekler ({mc_version} desteklenmiyor). "
                f"1.20.1 için lütfen Forge seçin."
            )
        import minecraft_launcher_lib.mod_loader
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


class RuntimeProvisioner:
    """
    Deep module responsible for runtime detection, client engine installation
    (Vanilla, Fabric, Quilt, Forge, NeoForge), and server software provisioning
    (Purpur, Fabric, Forge, NeoForge).
    """
    def __init__(self, installer_backend=None, mc_dir: Optional[str] = None):
        self.backend = installer_backend or DefaultClientInstallerBackend()
        self.mc_dir = mc_dir or os.path.join(os.getenv("APPDATA", ""), ".minecraft")

    @staticmethod
    def extract_base_version(ver_str: Optional[str], default: Optional[str] = "1.20.1") -> Optional[str]:
        if not ver_str:
            return default
        s = str(ver_str)
        neo_match = re.search(r'neoforge[-_\s]*(\d{2})\.(\d+)(?:\.\d+)?', s, re.IGNORECASE)
        if neo_match:
            minor, patch = neo_match.group(1), neo_match.group(2)
            return f"1.{minor}" if patch == "0" else f"1.{minor}.{patch}"
        match = re.search(r'(?<![\d\.])(1\.(?:[7-9]|\d{2})(?:\.\d+)?)(?![\d\.])', s)
        if match:
            return match.group(1)
        forge_match = re.search(r'forge[-_\s]*(\d+)\.\d+\.\d+', s, re.IGNORECASE)
        if forge_match:
            m = int(forge_match.group(1))
            f_map = {
                47: "1.20.1", 48: "1.20.2", 49: "1.20.4", 50: "1.20.6",
                51: "1.21", 52: "1.21.1", 53: "1.21.3", 54: "1.21.4",
                43: "1.19.2", 44: "1.19.3", 45: "1.19.4",
                40: "1.18.2", 36: "1.16.5", 31: "1.15.2",
            }
            if m in f_map:
                return f_map[m]
        fallback = re.search(r'(?<![\d\.])(1\.\d+(?:\.\d+)?)(?![\d\.])', s)
        if fallback:
            return fallback.group(1)
        return default

    @staticmethod
    def parse_mc_semver(ver_str: Optional[str]) -> tuple[int, int, int]:
        if not ver_str:
            return (0, 0, 0)
        nums = [int(n) for n in re.findall(r"\d+", str(ver_str))]
        while len(nums) < 3:
            nums.append(0)
        return (nums[0], nums[1], nums[2])

    @staticmethod
    def is_loader_supported_for_version(loader: str, mc_version: str) -> bool:
        norm = (loader or "").lower().strip()
        base_ver = RuntimeProvisioner.extract_base_version(mc_version) or mc_version
        major, minor, patch = RuntimeProvisioner.parse_mc_semver(base_ver)

        if norm == "neoforge":
            # NeoForge officially branched starting at 1.20.2+
            return (major > 1) or (major == 1 and minor > 20) or (major == 1 and minor == 20 and patch >= 2)
        elif norm in ("fabric", "quilt"):
            return (major > 1) or (major == 1 and minor >= 14)
        elif norm in ("forge", "vanilla"):
            return True
        return True

    @staticmethod
    def get_supported_loaders(mc_version: str) -> list[str]:
        base_ver = RuntimeProvisioner.extract_base_version(mc_version) or mc_version
        major, minor, patch = RuntimeProvisioner.parse_mc_semver(base_ver)
        
        loaders = []
        if (major > 1) or (major == 1 and minor >= 14):
            loaders.append("Fabric")
        loaders.append("Forge")
        if (major > 1) or (major == 1 and minor > 20) or (major == 1 and minor == 20 and patch >= 2):
            loaders.append("NeoForge")
        return loaders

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
            mc_ver = RuntimeProvisioner.extract_base_version(pdata.get("version"))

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

            for jf in jar_files:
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

    def find_installed_loader_version(
        self,
        mc_version_or_dir: Optional[str],
        loader_or_mc_version: Optional[str] = None,
        loader: Optional[str] = None,
        mc_dir: Optional[str] = None,
    ) -> Optional[str]:
        """
        Scans `<mc_dir>/versions/` to locate an installed engine/loader version ID
        matching `mc_version` and `loader`.
        Supports calling as:
          - `find_installed_loader_version(mc_version, loader, mc_dir=...)`
          - `find_installed_loader_version(mc_dir, mc_version, loader)`
        """
        default_dir = getattr(self, "mc_dir", None) if not isinstance(self, str) else self
        if loader is not None:
            target_mc_dir = mc_version_or_dir or mc_dir or default_dir
            mc_version = str(loader_or_mc_version or "")
            loader_str = str(loader or "vanilla")
        else:
            target_mc_dir = mc_dir or default_dir
            mc_version = str(mc_version_or_dir or "")
            loader_str = str(loader_or_mc_version or "vanilla")

        if not target_mc_dir or not mc_version:
            return None
        versions_dir = os.path.join(str(target_mc_dir), "versions")
        if not os.path.isdir(versions_dir):
            return None

        loader_norm = loader_str.strip().lower()
        if loader_norm == "vanilla":
            vanilla_dir = os.path.join(versions_dir, mc_version)
            return mc_version if os.path.isdir(vanilla_dir) else None

        try:
            entries = sorted(os.listdir(versions_dir), reverse=True)
        except OSError:
            return None

        for entry in entries:
            full_p = os.path.join(versions_dir, entry)
            if not os.path.isdir(full_p):
                continue
            low = entry.lower()
            if loader_norm == "fabric" and "fabric" in low and mc_version in low:
                return entry
            if loader_norm == "quilt" and "quilt" in low and mc_version in low:
                return entry
            if loader_norm == "neoforge" and "neoforge" in low:
                m = re.match(r"^1\.(\d+)(?:\.(\d+))?$", mc_version)
                prefix = f"neoforge-{m.group(1)}.{m.group(2) or '0'}." if m else f"neoforge-{mc_version}."
                if mc_version in low or low.startswith(prefix):
                    return entry
            if loader_norm == "forge" and "forge" in low and "neoforge" not in low and mc_version in low:
                return entry
        return None

    @classmethod
    def inspect_version_dir(
        cls,
        version_name_or_dir: str | Path,
        version_dir_or_name: Optional[str | Path] = None,
    ) -> RuntimeSpec:
        """
        Inspects a `.minecraft/versions/<id>` directory and its `<id>.json` metadata
        to determine `(mc_version, loader, loader_version)` as a `RuntimeSpec`.
        Accepts either `(version_name, version_dir)` or `(versions_dir, version_name)`.
        """
        a1 = str(version_name_or_dir)
        a2 = str(version_dir_or_name or "")
        if a2 and os.path.isdir(os.path.join(a1, a2)) and not os.path.isfile(os.path.join(a2, f"{a1}.json")):
            version_name = a2
            version_dir = os.path.join(a1, a2)
        elif a2:
            version_name = a1
            version_dir = a2
        else:
            version_dir = a1
            version_name = os.path.basename(os.path.normpath(a1))

        loader = "vanilla"
        mc_version: Optional[str] = None
        loader_version: Optional[str] = None

        json_path = os.path.join(version_dir, f"{version_name}.json")
        if os.path.isfile(json_path):
            try:
                with open(json_path, "r", encoding="utf-8", errors="ignore") as f:
                    vdata = json.load(f)
                if isinstance(vdata, dict):
                    inherits = vdata.get("inheritsFrom")
                    if isinstance(inherits, str) and inherits.strip():
                        mc_version = inherits.strip()

                    libs = vdata.get("libraries", [])
                    if isinstance(libs, list):
                        for lib in libs:
                            if not isinstance(lib, dict):
                                continue
                            lib_name = str(lib.get("name", ""))
                            lib_low = lib_name.lower()
                            parts = lib_name.split(":")
                            ver_part = parts[2] if len(parts) >= 3 else None
                            if "neoforge" in lib_low:
                                loader = "neoforge"
                                if ver_part and not loader_version:
                                    loader_version = ver_part
                                break
                            if "minecraftforge" in lib_low or "net.minecraftforge:forge" in lib_low:
                                loader = "forge"
                                if ver_part and not loader_version:
                                    loader_version = ver_part
                                break
                            if "fabricmc" in lib_low or "fabric-loader" in lib_low:
                                loader = "fabric"
                                if ver_part and not loader_version:
                                    loader_version = ver_part
                                break
                            if "quiltmc" in lib_low or "quilt-loader" in lib_low:
                                loader = "quilt"
                                if ver_part and not loader_version:
                                    loader_version = ver_part
                                break

                    if not mc_version:
                        raw_id = vdata.get("id")
                        if isinstance(raw_id, str):
                            mc_version = cls.extract_base_version(raw_id, default=None)
            except Exception:
                pass

        low_name = version_name.lower()
        if not loader_version:
            m_fab = re.match(r"^fabric-loader-([0-9\.\w\-]+)-([0-9\.]+)$", version_name, re.IGNORECASE)
            m_quilt = re.match(r"^quilt-loader-([0-9\.\w\-]+)-([0-9\.]+)$", version_name, re.IGNORECASE)
            m_forge = re.match(r"^([0-9\.]+)-forge-([0-9\.\w\-]+)$", version_name, re.IGNORECASE)
            m_neo = re.match(r"^neoforge-([0-9\.\w\-]+)$", version_name, re.IGNORECASE)
            if m_fab:
                loader = "fabric"
                loader_version = m_fab.group(1)
                if not mc_version:
                    mc_version = m_fab.group(2)
            elif m_quilt:
                loader = "quilt"
                loader_version = m_quilt.group(1)
                if not mc_version:
                    mc_version = m_quilt.group(2)
            elif m_forge:
                loader = "forge"
                loader_version = m_forge.group(2)
                if not mc_version:
                    mc_version = m_forge.group(1)
            elif m_neo:
                loader = "neoforge"
                loader_version = m_neo.group(1)

        if loader == "vanilla":
            if "neoforge" in low_name:
                loader = "neoforge"
            elif "forge" in low_name:
                loader = "forge"
            elif "fabric" in low_name:
                loader = "fabric"
            elif "quilt" in low_name:
                loader = "quilt"

        if not mc_version:
            mc_version = cls.extract_base_version(version_name, default=None) or version_name

        return RuntimeSpec(
            mc_version=mc_version,
            loader=loader,
            loader_version=loader_version,
            is_server=False,
        )

    def find_system_java(
        self,
        min_major: int = 17,
        preferred: Optional[str] = None,
        strict_major: Optional[int] = None,
    ) -> Optional[str]:
        """Locates an existing Java runtime satisfying min_major (or strict generation) on the system."""
        candidates = []
        if preferred and os.path.isfile(preferred):
            candidates.append(preferred)

        which_java = shutil.which("java")
        if which_java:
            candidates.append(which_java)

        jh = os.getenv("JAVA_HOME")
        if jh:
            jh_bin = os.path.join(jh, "bin", "java.exe" if os.name == "nt" else "java")
            if os.path.isfile(jh_bin):
                candidates.append(jh_bin)

        if os.name == "nt":
            for pat in DEFAULT_WINDOWS_JAVA_GLOBS:
                matches = glob.glob(pat)
                if matches:
                    candidates.extend(reversed(sorted(matches)))

        seen = set()
        for cand in candidates:
            norm = os.path.normcase(os.path.abspath(cand))
            if norm in seen:
                continue
            seen.add(norm)
            major = get_java_major_version(cand)
            if major is None:
                continue
            if strict_major is not None:
                if strict_major == 8 and major == 8:
                    return cand
                if strict_major in (16, 17) and major in (16, 17):
                    return cand
                if strict_major >= 21 and major >= 21:
                    return cand
            elif major >= min_major:
                return cand

        return None

    def ensure_java_runtime(
        self,
        mc_version: str,
        mc_dir: Optional[str] = None,
        callback: Optional[dict] = None,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        lang: str = "tr",
        preferred_java: Optional[str] = None,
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
            from java_provisioner import DEFAULT_JAVA_PROVISIONER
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
                    if mojang_exe and os.path.isfile(mojang_exe):
                        return mojang_exe
                except Exception:
                    pass

        # 2. Check if a suitable system Java exists (satisfying strict generation match for req_major)
        try:
            sys_java = self.find_system_java(
                min_major=req_major,
                preferred=preferred_java,
                strict_major=req_major,
            )
        except TypeError:
            sys_java = self.find_system_java(min_major=req_major, preferred=preferred_java)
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

        if loader == "vanilla":
            if on_progress:
                on_progress(0, 0, tx(f"Downloading Vanilla {mc_ver}...", f"Vanilla {mc_ver} indiriliyor...", lang))
            self.backend.install_vanilla(mc_ver, target_mc_dir, callback=cb)
            return mc_ver

        if loader == "fabric":
            if on_progress:
                on_progress(0, 0, tx(f"Installing Fabric {mc_ver}...", f"Fabric {mc_ver} kuruluyor...", lang))
            java_path = self.ensure_java_runtime(mc_ver, target_mc_dir, callback=cb, on_progress=on_progress, lang=lang)
            try:
                return self.backend.install_fabric(mc_ver, target_mc_dir, loader_version=spec.loader_version, callback=cb, java=java_path)
            except TypeError:
                return self.backend.install_fabric(mc_ver, target_mc_dir, loader_version=spec.loader_version, callback=cb)

        if loader == "quilt":
            if on_progress:
                on_progress(0, 0, tx(f"Installing Quilt {mc_ver}...", f"Quilt {mc_ver} kuruluyor...", lang))
            java_path = self.ensure_java_runtime(mc_ver, target_mc_dir, callback=cb, on_progress=on_progress, lang=lang)
            try:
                return self.backend.install_quilt(mc_ver, target_mc_dir, loader_version=spec.loader_version, callback=cb, java=java_path)
            except TypeError:
                return self.backend.install_quilt(mc_ver, target_mc_dir, loader_version=spec.loader_version, callback=cb)

        if loader == "forge":
            if on_progress:
                on_progress(0, 0, tx(f"Installing Forge {mc_ver}...", f"Forge {mc_ver} kuruluyor...", lang))
            java_path = self.ensure_java_runtime(mc_ver, target_mc_dir, callback=cb, on_progress=on_progress, lang=lang)
            try:
                return self.backend.install_forge(mc_ver, target_mc_dir, forge_version=spec.loader_version, callback=cb, java=java_path)
            except TypeError:
                return self.backend.install_forge(mc_ver, target_mc_dir, forge_version=spec.loader_version, callback=cb)

        if loader == "neoforge":
            if on_progress:
                on_progress(0, 0, tx(f"Installing NeoForge {mc_ver}...", f"NeoForge {mc_ver} kuruluyor...", lang))
            java_path = self.ensure_java_runtime(mc_ver, target_mc_dir, callback=cb, on_progress=on_progress, lang=lang)
            try:
                return self.backend.install_neoforge(mc_ver, target_mc_dir, loader_version=spec.loader_version, callback=cb, java=java_path)
            except TypeError:
                return self.backend.install_neoforge(mc_ver, target_mc_dir, loader_version=spec.loader_version, callback=cb)

        # Fallback to vanilla
        self.backend.install_vanilla(mc_ver, target_mc_dir, callback=cb)
        return mc_ver

    def provision_server_runtime(
        self,
        software: str,
        version: str,
        target_path: str,
        on_progress: Optional[Callable[[int], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        lang: str = "tr",
    ) -> Path:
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
            url = f"https://meta.fabricmc.net/v2/versions/loader/{version}/{latest_loader}/1.0.1/server/jar"
        elif "forge" in software.lower() and "neoforge" not in software.lower():
            _log(tx("Fetching Forge version data...", "Forge sürüm verileri alınıyor...", lang))
            req_forge = urllib.request.Request("https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json", headers=ModrinthAPI.HEADERS)
            with urllib.request.urlopen(req_forge, timeout=15) as forge_resp:
                forge_data = json.loads(forge_resp.read().decode("utf-8"))
                promos = forge_data.get("promos", {})
                forge_version = promos.get(f"{version}-recommended") or promos.get(f"{version}-latest")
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
                m = re.match(r"^1\.(\d+)(?:\.(\d+))?$", version)
                if not m or int(m.group(1)) < 20 or (int(m.group(1)) == 20 and int(m.group(2) or 0) < 2):
                    raise Exception(tx(f"NeoForge version is not supported for {version}.", f"{version} için NeoForge sürümü desteklenmiyor.", lang))
                prefix = f"{m.group(1)}.{m.group(2) or '0'}."
                valid_versions = [v for v in versions if v.startswith(prefix)]
                if not valid_versions:
                    raise Exception(tx(f"NeoForge version not found for {version}.", f"{version} için NeoForge sürümü bulunamadı.", lang))
                valid_versions.sort(key=lambda x: [int(p) for p in x.split(".") if p.isdigit()])
                latest = valid_versions[-1]
                url = f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{latest}/neoforge-{latest}-installer.jar"
            is_installer = True
        else:
            raise Exception(tx("Unsupported software.", "Desteklenmeyen yazılım.", lang))

        _log(tx(f"[INFO] Downloading: {software} {version}", f"[BİLGİ] İndiriliyor: {software} {version}", lang))
        server_dir = os.path.dirname(target_path)
        os.makedirs(server_dir, exist_ok=True)
        download_path = os.path.join(server_dir, "installer.jar") if is_installer else target_path

        req = urllib.request.Request(url, headers=ModrinthAPI.HEADERS)
        with urllib.request.urlopen(req, timeout=20) as response:
            total_size = int(response.getheader("Content-Length", 0))
            downloaded = 0
            chunk_size = 8192
            with open(download_path, "wb") as f:
                while True:
                    if _cancelled():
                        raise Exception(tx("Server download cancelled.", "Sunucu indirme işlemi iptal edildi.", lang))
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    # -1 = unknown length: the UI shows a busy bar instead of a stuck 0%
                    _prog(int(downloaded * 100 / total_size) if total_size > 0 else -1)

        if is_installer:
            _log(tx(f"[INFO] Installing {software}, please wait...", f"[BİLGİ] {software} kuruluyor, lütfen bekleyin...", lang))
            _prog(-1)  # installer run has no measurable progress
            installer_path = download_path
            try:
                try:
                    java_exe = self.ensure_java_runtime(version, self.mc_dir, lang=lang)
                except Exception:
                    java_exe = self.find_system_java(min_major=17) or "java"

                process = subprocess.Popen(
                    [java_exe, "-jar", installer_path, "--installServer"],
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
                    for f in os.listdir(server_dir):
                        f_low = f.lower()
                        if (f.startswith("forge-") or f.startswith("neoforge-") or f_low.startswith("forge-") or f_low.startswith("neoforge-")) and f_low.endswith(".jar") and f_low != "installer.jar":
                            try:
                                os.replace(os.path.join(server_dir, f), os.path.join(server_dir, "server.jar"))
                                break
                            except Exception:
                                pass
                else:
                    raise Exception(
                        tx(f"{software} installation failed (Code: {process.returncode}).", f"{software} kurulumu başarısız oldu (Kod: {process.returncode}).", lang)
                    )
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
                    if playit_json:
                        playit_url = playit_json[0]["files"][0]["url"]
                dest_folder = "mods"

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
DEFAULT_RUNTIME_PROVISIONER = DEFAULT_PROVISIONER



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
