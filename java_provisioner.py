from __future__ import annotations

import glob
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request
import zipfile
from typing import Callable, Optional

from PySide6.QtCore import QThread, Signal
from i18n import tx
import mc_versions


_JAVA_VERSION_CACHE: dict = {}



def is_java_executable_name(path) -> bool:
    return os.path.basename(str(path)).lower() in ("java", "javaw", "java.exe", "javaw.exe")


def console_java(path):
    """java.exe next to a javaw.exe: processes whose output we read (servers, installers) need the console binary,
    because javaw reports start-up errors in a modal dialog instead of on stdout."""
    head, name = os.path.split(str(path))
    if name.lower() in ("javaw.exe", "javaw"):
        java = os.path.join(head, name[:4] + name[5:])
        if os.path.isfile(java):
            return java
    return path


def swap_in_dir(new_dir: str, final_dir: str) -> None:
    """Replace final_dir with new_dir. The old folder is moved aside first: deleting it in place
    while a running game holds its files left a half-deleted JDK, and renaming a folder in use fails cleanly."""
    old_dir = final_dir + ".old"
    shutil.rmtree(old_dir, ignore_errors=True)
    if os.path.exists(final_dir):
        os.replace(final_dir, old_dir)
    try:
        os.replace(new_dir, final_dir)
    except OSError:
        if os.path.exists(old_dir):
            os.replace(old_dir, final_dir)
        raise
    shutil.rmtree(old_dir, ignore_errors=True)

def _java_version_output(java_exe: str) -> Optional[str]:
    """`java -version` output, cached per (path, mtime, size): each call spawns a JVM (~100 ms)."""
    if not java_exe or not os.path.isfile(java_exe):
        return None
    try:
        st = os.stat(java_exe)
        key = (os.path.normcase(os.path.abspath(java_exe)), st.st_mtime_ns, st.st_size)
    except OSError:
        key = None  # stat failed: run uncached
    if key in _JAVA_VERSION_CACHE:
        return _JAVA_VERSION_CACHE[key]
    try:
        proc = subprocess.run(
            [java_exe, "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = proc.stdout or ""
    except Exception:
        return None  # not cached: a timeout may be transient
    if key:
        _JAVA_VERSION_CACHE[key] = output
    return output


def get_java_major_version(java_exe: str) -> Optional[int]:
    """Inspects a java or javaw executable and extracts its major version (e.g. 8, 17, 21)."""
    match = re.search(r'version ["\'](?:1\.)?(\d+)', _java_version_output(java_exe) or "")
    return int(match.group(1)) if match else None


def get_java_full_version_string(java_exe: str) -> Optional[str]:
    """Inspects a java or javaw executable and extracts its full version string (e.g. 21.0.4+7)."""
    match = re.search(r'version ["\']([^"\']+)["\']', _java_version_output(java_exe) or "")
    return match.group(1) if match else None


def _java_executables_under(root_dir: str) -> list[str]:
    """Every java/javaw executable below root_dir, javaw first (no console window on Windows)."""
    found: list[str] = []
    for root, _dirs, files in os.walk(root_dir):
        for f in files:
            f_lower = f.lower()
            if f_lower in ("javaw.exe", "javaw"):
                found.insert(0, os.path.join(root, f))
            elif f_lower in ("java.exe", "java"):
                found.append(os.path.join(root, f))
    return found


DEFAULT_WINDOWS_JAVA_GLOBS: tuple[str, ...] = (
    r"C:\Program Files\Eclipse Adoptium\jdk-*\bin\javaw.exe",
    r"C:\Program Files\Eclipse Adoptium\jdk-*\bin\java.exe",
    r"C:\Program Files\Microsoft\jdk-*\bin\javaw.exe",
    r"C:\Program Files\Microsoft\jdk-*\bin\java.exe",
    r"C:\Program Files\BellSoft\LibericaJDK-*\bin\javaw.exe",
    r"C:\Program Files\BellSoft\LibericaJDK-*\bin\java.exe",
    r"C:\Program Files\Amazon Corretto\jdk-*\bin\javaw.exe",
    r"C:\Program Files\Amazon Corretto\jdk-*\bin\java.exe",
    r"C:\Program Files\Zulu\*\bin\javaw.exe",
    r"C:\Program Files\Zulu\*\bin\java.exe",
    r"C:\Program Files\Java\jdk-*\bin\javaw.exe",
    r"C:\Program Files\Java\jdk-*\bin\java.exe",
    r"C:\Program Files\Java\jre*\bin\javaw.exe",
    r"C:\Program Files\Java\jre*\bin\java.exe",
    r"C:\Program Files (x86)\Java\jre*\bin\javaw.exe",
    r"C:\Program Files (x86)\Java\jre*\bin\java.exe",
)


class JavaProvisioner:
    """
    Manages detection, version-matching, downloading, and verification of
    portable Adoptium (Eclipse Temurin) OpenJDK runtimes.
    """

    ADOPTIUM_API_BASE = "https://api.adoptium.net/v3"
    SUPPORTED_MAJORS = (8, 17, 21, 25)

    def __init__(self, default_mc_dir: Optional[str] = None):
        self.default_mc_dir = default_mc_dir or os.path.join(os.getenv("APPDATA", ""), ".minecraft")

    @staticmethod
    def get_required_java_version(mc_version: str) -> int:
        """Java major for a Minecraft version or engine id (8 / 17 / 21 / 25), see mc_versions.required_java_major."""
        return mc_versions.required_java_major(mc_version)

    @staticmethod
    def is_java_compatible(java_exe: str, target_major: int) -> bool:
        """True if the executable is the required Java generation (strict, see mc_versions.is_java_major_compatible)."""
        return mc_versions.is_java_major_compatible(get_java_major_version(java_exe), target_major)

    def get_temurin_install_dir(self, target_major: int, mc_dir: Optional[str] = None) -> str:
        """Returns the target folder for portable Temurin installation."""
        base = mc_dir or self.default_mc_dir
        return os.path.join(base, "runtime", f"temurin-{target_major}")

    def find_portable_temurin(self, target_major: int, mc_dir: Optional[str] = None) -> Optional[str]:
        """
        Looks for an existing portable Temurin installation in <mc_dir>/runtime/temurin-{target_major}/.
        Prefers javaw.exe over java.exe on Windows.
        """
        target_dir = self.get_temurin_install_dir(target_major, mc_dir)
        if not os.path.isdir(target_dir):
            return None

        for cand in _java_executables_under(target_dir):
            if self.is_java_compatible(cand, target_major):
                if sys.platform != "win32":
                    try:
                        os.chmod(cand, 0o755)
                    except Exception:
                        pass
                return cand

        return None

    def find_mojang_runtime(
        self,
        mc_version: str,
        target_major: int,
        mc_dir: Optional[str] = None,
    ) -> Optional[str]:
        """
        Looks for a Mojang official runtime in `<mc_dir>/runtime/<component>/` that
        satisfies `is_java_compatible(..., target_major)`.
        """
        base = mc_dir or self.default_mc_dir
        runtime_root = os.path.join(base, "runtime")
        if not os.path.isdir(runtime_root):
            return None

        component_map = {
            25: ["java-runtime-epsilon"],
            21: ["java-runtime-delta"],
            17: ["java-runtime-gamma", "java-runtime-beta"],
            16: ["java-runtime-alpha"],
            8: ["jre-legacy"],
        }
        preferred_components = list(component_map.get(target_major, []))
        try:
            import minecraft_launcher_lib
            for comp in preferred_components:
                comp_dir = os.path.join(runtime_root, comp)
                if os.path.isdir(comp_dir):
                    try:
                        exe = minecraft_launcher_lib.runtime.get_executable_path(comp, base)
                        if exe and os.path.isfile(exe) and self.is_java_compatible(exe, target_major):
                            return exe
                    except Exception:
                        pass
        except Exception:
            pass

        for comp in preferred_components:
            comp_dir = os.path.join(runtime_root, comp)
            if not os.path.isdir(comp_dir):
                continue
            for cand in _java_executables_under(comp_dir):
                if self.is_java_compatible(cand, target_major):
                    return cand

        return None

    def find_system_compatible_java(self, target_major: int) -> Optional[str]:
        """
        Scans system paths (JAVA_HOME, PATH, Program Files) for a Java runtime
        matching the specific target_major.
        """
        candidates: list[str] = []

        jh = os.getenv("JAVA_HOME")
        if jh:
            for binary in ("javaw.exe", "java.exe", "java"):
                p = os.path.join(jh, "bin", binary)
                if os.path.isfile(p):
                    candidates.append(p)

        which_javaw = shutil.which("javaw")
        if which_javaw:
            candidates.append(which_javaw)
        which_java = shutil.which("java")
        if which_java:
            candidates.append(which_java)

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
            if self.is_java_compatible(cand, target_major):
                return cand

        return None

    def resolve_java_runtime(
        self,
        mc_version: str,
        mc_dir: Optional[str] = None,
        custom_java: Optional[str] = None,
        custom_java_path: Optional[str] = None,
        min_major: int = 0,
    ) -> tuple[int, Optional[str]]:
        """
        Resolves the best compatible Java executable for a given Minecraft version.
        Returns: (required_major, executable_path_or_none)
        Priority:
        1. Custom user-specified java_path (if compatible)
        2. Portable Temurin runtime in <mc_dir>/runtime/temurin-{major}/
        3. Official Mojang runtime in <mc_dir>/runtime/<component>/
        4. Compatible system Java matching required generation
        """
        req_major = max(self.get_required_java_version(mc_version), min_major)

        effective_custom = custom_java or custom_java_path
        effective_mc_dir = mc_dir
        if (
            effective_custom is None
            and effective_mc_dir
            and (
                os.path.isfile(effective_mc_dir)
                or is_java_executable_name(effective_mc_dir)
            )
        ):
            effective_custom = effective_mc_dir
            effective_mc_dir = self.default_mc_dir

        # 1. Check custom path if provided
        # Only a java/javaw file: "-version" on any other program would run it.
        if effective_custom and os.path.isfile(effective_custom) and is_java_executable_name(effective_custom):
            if self.is_java_compatible(effective_custom, req_major):
                return req_major, effective_custom

        # 2. Check portable Temurin runtime
        portable = self.find_portable_temurin(req_major, effective_mc_dir)
        if portable:
            return req_major, portable

        # 3. Check official Mojang runtime inside <mc_dir>/runtime/
        mojang_rt = self.find_mojang_runtime(mc_version, req_major, effective_mc_dir)
        if mojang_rt:
            return req_major, mojang_rt

        # 4. Check compatible system Java
        sys_java = self.find_system_compatible_java(req_major)
        if sys_java:
            return req_major, sys_java

        return req_major, None


    @staticmethod
    def get_system_architecture() -> str:
        machine = platform.machine().lower()
        if machine in ("amd64", "x86_64"):
            return "x64"
        if "arm" in machine or "aarch64" in machine:
            return "aarch64"
        return "x86"

    def _fetch_adoptium_asset(self, target_major: int, sys_os: str, arch: str, headers: dict) -> tuple[str, Optional[str]]:
        """Query Adoptium latest-assets API for (download_url, sha256_checksum)."""
        meta_url = (
            f"{self.ADOPTIUM_API_BASE}/assets/latest/{target_major}/hotspot"
            f"?architecture={arch}&image_type=jdk&os={sys_os}&vendor=eclipse"
        )
        req = urllib.request.Request(meta_url, headers={**headers, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            assets = json.loads(resp.read().decode("utf-8"))
        for item in assets if isinstance(assets, list) else []:
            pkg = (item.get("binary") or {}).get("package") or {}
            link = pkg.get("link")
            checksum = str(pkg.get("checksum") or "").strip().lower()
            if link and re.fullmatch(r"[0-9a-f]{64}", checksum):
                return link, checksum
        raise RuntimeError(f"Adoptium metadata did not return a verified SHA-256 package for Java {target_major} ({sys_os}/{arch}).")

    def download_and_install_temurin(
        self,
        target_major: int,
        mc_dir: Optional[str] = None,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        lang: str = "tr",
    ) -> str:
        """
        Downloads the official Adoptium Temurin JDK portable archive, verifies its
        Content-Length and SHA-256 checksum, extracts to <mc_dir>/runtime/temurin-{target_major}/,
        and returns the java/javaw executable path.
        """
        arch = self.get_system_architecture()
        final_dir = self.get_temurin_install_dir(target_major, mc_dir)
        # Extract into a staging folder and swap it in only when complete: a cancelled or failed
        # extraction must not leave a half JDK that later looks installed.
        target_dir = final_dir + ".partial"
        shutil.rmtree(target_dir, ignore_errors=True)
        os.makedirs(target_dir, exist_ok=True)

        sys_os = "windows" if sys.platform == "win32" else ("linux" if sys.platform.startswith("linux") else "mac")
        headers = {
            "User-Agent": f"VegaLauncher/1.0 ({sys_os}; {arch}) AdoptiumProvisioner",
            "Accept": "application/octet-stream",
        }

        msg_connecting = (
            tx(f"Connecting to Adoptium for Java {target_major} ({arch})...", f"Adoptium Java {target_major} ({arch}) sunucusuna bağlanılıyor...", lang)
        )
        if on_progress:
            on_progress(0, 100, msg_connecting)

        temp_zip = os.path.join(target_dir, f"temurin_{target_major}_download.zip.tmp")

        try:
            url, expected_sha256 = self._fetch_adoptium_asset(target_major, sys_os, arch, headers)
            req = urllib.request.Request(url, headers=headers)
            hasher = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=30) as resp:
                total_bytes = int(resp.headers.get("Content-Length", 0) or 0)
                downloaded = 0
                chunk_size = 65536

                with open(temp_zip, "wb") as f_out:
                    while True:
                        if is_cancelled and is_cancelled():
                            raise Exception(tx("Download cancelled by user.", "İndirme kullanıcı tarafından iptal edildi.", lang))
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        f_out.write(chunk)
                        hasher.update(chunk)
                        downloaded += len(chunk)
                        if on_progress:
                            percent = int(downloaded * 100 / total_bytes) if total_bytes > 0 else 0
                            mb_cur = downloaded / (1024 * 1024)
                            mb_tot = total_bytes / (1024 * 1024)
                            stat = (
                                tx(f"Downloading Adoptium Java {target_major}: {mb_cur:.1f} MB / {mb_tot:.1f} MB (%{percent})", f"Adoptium Java {target_major} İndiriliyor: {mb_cur:.1f} MB / {mb_tot:.1f} MB (%{percent})", lang)
                            )
                            on_progress(downloaded if total_bytes > 0 else 0, total_bytes, stat)

            if total_bytes > 0 and downloaded != total_bytes:
                raise IOError(
                    tx(f"Incomplete Java download ({downloaded} of {total_bytes} bytes).", f"Java indirmesi eksik kaldı ({downloaded}/{total_bytes} bayt).", lang)
                )
            if expected_sha256 and hasher.hexdigest().lower() != expected_sha256:
                raise ValueError(
                    tx("Downloaded Java archive failed SHA-256 verification.", "İndirilen Java arşivi SHA-256 doğrulamasından geçemedi.", lang)
                )

            # Extraction
            msg_extract = (
                tx(f"Extracting Adoptium Java {target_major} runtime...", f"Adoptium Java {target_major} dosyaları ayıklanıyor...", lang)
            )
            if on_progress:
                on_progress(100, 100, msg_extract)

            if zipfile.is_zipfile(temp_zip):
                with zipfile.ZipFile(temp_zip, "r") as zf:
                    for member in zf.infolist():
                        if is_cancelled and is_cancelled():
                            raise Exception(tx("Extraction cancelled by user.", "Ayıklama kullanıcı tarafından iptal edildi.", lang))
                        zf.extract(member, target_dir)  # extract() itself blocks ZipSlip
            elif tarfile.is_tarfile(temp_zip):
                with tarfile.open(temp_zip, "r:*") as tf:
                    target_real = os.path.realpath(target_dir)
                    target_prefix = target_real + os.sep
                    for member in tf.getmembers():
                        if is_cancelled and is_cancelled():
                            raise Exception(tx("Extraction cancelled by user.", "Ayıklama kullanıcı tarafından iptal edildi.", lang))
                        if member.issym() or member.islnk():
                            link_target = os.path.realpath(os.path.join(os.path.dirname(os.path.join(target_real, member.name)), member.linkname))
                            if not (link_target.startswith(target_prefix) or link_target == target_real):
                                raise RuntimeError(f"Tar link escape detected for {member.name}")
                        extracted_path = os.path.realpath(os.path.join(target_dir, member.name))
                        if not (extracted_path.startswith(target_prefix) or extracted_path == target_real):
                            raise RuntimeError(f"Tar slip security error detected for {member.name}")
                        if sys.version_info >= (3, 12):
                            tf.extract(member, target_dir, filter="data")
                        else:
                            tf.extract(member, target_dir)
            else:
                raise ValueError(
                    tx(f"Downloaded Temurin archive is neither a valid zip nor tar archive: {temp_zip}", f"İndirilen Adoptium arşivi geçerli bir zip veya tar dosyası değil: {temp_zip}", lang)
                )

            # Cleanup temp zip
            try:
                if os.path.exists(temp_zip):
                    os.remove(temp_zip)
            except Exception:
                pass

            swap_in_dir(target_dir, final_dir)

            # Locate installed executable
            portable = self.find_portable_temurin(target_major, mc_dir)
            if portable and os.path.isfile(portable):
                return portable

            raise RuntimeError(
                tx(f"Adoptium Java {target_major} was installed, but Java executable could not be verified.", f"Adoptium Java {target_major} kuruldu ancak Java yürütülebilir dosyası doğrulanamadı.", lang)
            )

        except Exception:
            shutil.rmtree(target_dir, ignore_errors=True)  # staging folder, includes the temp archive
            raise

    def get_runtime_status(self, target_major: int, mc_dir: Optional[str] = None) -> dict:
        """Returns the availability and status details of a specific Java version."""
        portable = self.find_portable_temurin(target_major, mc_dir)
        if portable:
            ver_str = get_java_full_version_string(portable) or f"{target_major}.x"
            return {
                "major": target_major,
                "installed": True,
                "is_portable": True,
                "source": "Temurin (Dahili)",
                "path": portable,
                "version_str": ver_str,
            }

        sys_cand = self.find_system_compatible_java(target_major)
        if sys_cand:
            ver_str = get_java_full_version_string(sys_cand) or f"{target_major}.x"
            return {
                "major": target_major,
                "installed": True,
                "is_portable": False,
                "source": "Sistem Java",
                "path": sys_cand,
                "version_str": ver_str,
            }

        return {
            "major": target_major,
            "installed": False,
            "is_portable": False,
            "source": "Yok",
            "path": None,
            "version_str": None,
        }

    def get_all_statuses(self, mc_dir: Optional[str] = None) -> dict[int, dict]:
        """Returns runtime status for all supported generations (SUPPORTED_MAJORS)."""
        return {ver: self.get_runtime_status(ver, mc_dir) for ver in self.SUPPORTED_MAJORS}


class JavaStatusThread(QThread):
    """get_all_statuses arka planda; sonuç sinyalle ana thread'e gelir."""
    statuses_ready = Signal(object)

    def __init__(self, mc_dir: Optional[str] = None, parent=None):
        super().__init__(parent)
        self.mc_dir = mc_dir

    def run(self):
        try:
            self.statuses_ready.emit(DEFAULT_JAVA_PROVISIONER.get_all_statuses(self.mc_dir))
        except Exception:
            pass


class JavaDownloadThread(QThread):
    """
    Background worker thread to download and provision Adoptium Temurin runtimes
    without blocking the PySide6 UI event loop.
    """
    progress_val = Signal(int, int)
    progress_status = Signal(str)
    download_finished = Signal(bool, str)

    def __init__(
        self,
        target_major: int,
        mc_dir: Optional[str] = None,
        provisioner: Optional[JavaProvisioner] = None,
        lang: str = "tr",
        parent=None,
    ):
        super().__init__(parent)
        self.target_major = target_major
        self.mc_dir = mc_dir
        self.provisioner = provisioner or DEFAULT_JAVA_PROVISIONER
        self.lang = lang
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        try:
            exe_path = self.provisioner.download_and_install_temurin(
                target_major=self.target_major,
                mc_dir=self.mc_dir,
                on_progress=lambda cur, tot, stat: (
                    self.progress_val.emit(cur, tot),
                    self.progress_status.emit(stat),
                ),
                is_cancelled=lambda: self._is_cancelled,
                lang=self.lang,
            )
            if self._is_cancelled:
                self.download_finished.emit(False, "Cancelled")
            else:
                self.download_finished.emit(True, exe_path)
        except Exception as e:
            self.download_finished.emit(False, str(e))


DEFAULT_JAVA_PROVISIONER = JavaProvisioner()
