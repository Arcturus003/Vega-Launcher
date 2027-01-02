from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor, wait as wait_futures
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cmp_to_key, partial
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

from PySide6.QtCore import QThread, Signal

import mc_versions
from java_provisioner import DEFAULT_JAVA_PROVISIONER
from i18n import tx
from mod_compat import FABRIC_LOG4J_SAFE, compare_versions
from net import requests, save_response
from profile_store import replace_file, sha1_file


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


def forge_file_version(mc_version: str, build: str) -> str:
    """"1.12.2-14.23.5.2860"; most builds before 1.12 repeat the Minecraft version: "1.7.10-10.13.4.1614-1.7.10"."""
    name = f"{mc_version}-{build}"
    if compare_versions(mc_version, "1.12") >= 0:
        return name
    import minecraft_launcher_lib
    known = minecraft_launcher_lib.forge.list_forge_versions()
    return name if name in known else next((v for v in known if v.startswith(name + "-")), name)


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
        minecraft_launcher_lib.install.install_jvm_runtime = _install_jvm_once
        minecraft_launcher_lib.install.install_assets = partial(_install_assets_beside, minecraft_launcher_lib.install.install_assets)
        _NATIVES_PATCHED = True
    except Exception:
        pass
    _ensure_default_http_timeout()
    _retry_library_downloads()
    _check_engine_steps()
    _skip_chmod_on_windows()


def _skip_chmod_on_windows() -> None:
    """minecraft_launcher_lib runs `chmod +x` on each executable file of a downloaded Java. Windows does not
    need it, and where chmod.exe is on PATH (Git's Unix tools) every call opened a terminal window."""
    if os.name == "nt":
        import minecraft_launcher_lib.runtime as rt
        rt.subprocess = SimpleNamespace(run=lambda *args, **kwargs: None)  # chmod is that module's only use of it


def _installer_download_failed(output: str) -> bool:
    """The output of a failed engine installer says that a download failed (NeoForge and Quilt print only Java's own network
    error, Fabric "Request to ... failed"). "Processor failed" after it: it got past the downloads, the earlier error was a mirror it did not need."""
    hits = re.findall(r"(?i)(processor failed)|failed to (?:download|establish connection)|download.* failed"
                      r"|request to \S+ .*failed|java\.net\.[\w.]+Exception|SSL\w*Exception", output)
    return bool(hits) and not hits[-1]


class _Cancelled(Exception):
    pass


def _stop_if_cancelled() -> None:
    if getattr(_engine_request, "cancelled", lambda: False)():
        raise _Cancelled(tx("Download cancelled by user.", "İndirme kullanıcı tarafından iptal edildi."))


def _install_jvm_once(component, mc_dir, *args, **kwargs):
    """Reuse a runtime verified earlier in this engine install."""
    from minecraft_launcher_lib import runtime

    _stop_if_cancelled()
    installed = getattr(_engine_request, "installed_jvms", None)
    key = component, os.path.normcase(os.path.abspath(mc_dir))
    if installed is not None and key in installed and runtime.get_executable_path(component, mc_dir):
        return
    runtime.install_jvm_runtime(component, mc_dir, *args, **kwargs)
    if installed is not None:
        installed.add(key)


def _install_assets_beside(install_assets, data, path, callback, *args, **kwargs):
    """The 3500 sounds and textures come while the install goes on with its programs, which do not need them.
    _engine_install waits for them at the end."""
    beside = getattr(_engine_request, "assets", None)
    if beside is None or "assetIndex" not in data:
        return install_assets(data, path, callback, *args, **kwargs)
    key = data["assetIndex"]["sha1"], path
    if key in beside["started"]:
        return
    cancelled, progress = callback.get("cancelled", lambda: False), {"max": 0, "done": 0}
    quiet = {"cancelled": lambda: beside["stop"].is_set() or cancelled(), "vega_verified": callback.get("vega_verified", {}),
             "setMax": lambda n: progress.update(max=n), "setProgress": lambda n: progress.update(done=n)}
    beside["started"][key] = beside["pool"].submit(install_assets, data, path, quiet, *args, **kwargs), progress, callback


def _wait_for_assets(started: dict) -> None:
    for future, progress, callback in started.values():
        if not future.done():
            callback.get("setStatus", lambda _: None)("Download Assets")
            callback.get("setMax", lambda _: None)(progress["max"])
        while not wait_futures([future], timeout=0.2).done:
            _stop_if_cancelled()
            callback.get("setProgress", lambda _: None)(progress["done"])
        future.result()


def _pause(seconds: int) -> None:
    for _ in range(seconds * 10):
        _stop_if_cancelled()
        time.sleep(0.1)


def _unless_cancelled(func: Callable):
    """func(), which may block for long (a silent server), without making Cancel wait for it."""
    if not hasattr(_engine_request, "cancelled"):
        return func()
    future = Future()

    def work():
        try:
            future.set_result(func())
        except BaseException as e:
            future.set_exception(e)
    threading.Thread(target=work, daemon=True).start()
    while not wait_futures([future], timeout=0.2).done:
        _stop_if_cancelled()
    return future.result()


def _copy_unless_cancelled(source, target) -> None:
    while chunk := _unless_cancelled(lambda: source.read(1 << 16)):
        _stop_if_cancelled()
        target.write(chunk)


def run_cancellable(command, cwd=None, startupinfo=None, timeout: Optional[float] = None,
                    on_line: Optional[Callable[[str], None]] = None) -> subprocess.CompletedProcess:
    """subprocess.run for the programs of an engine install; Cancel ends the program at once, even while it prints nothing.
    `on_line` gets each line of output, in the caller's thread."""
    give_up_at = time.monotonic() + timeout if timeout else float("inf")
    process = subprocess.Popen(command, cwd=cwd, startupinfo=startupinfo, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines: list[str] = []

    def read():
        with process.stdout:
            lines.extend(process.stdout)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    shown = 0
    try:
        while True:
            reader.join(0.2)
            running = reader.is_alive()
            if not running:
                try:
                    process.wait(0.2)
                except subprocess.TimeoutExpired:  # closed its output but still works
                    running = True
            if on_line:
                for shown, line in enumerate(lines[shown:], shown + 1):
                    on_line(line)
            if not running:
                return subprocess.CompletedProcess(command, process.returncode, "".join(lines))
            _stop_if_cancelled()
            if time.monotonic() > give_up_at:
                raise subprocess.TimeoutExpired(command, timeout)
    except BaseException:
        try:
            if os.name == "nt":  # with its children: some java.exe files only start another one
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        finally:
            process.kill()
            process.wait()
        raise


def _run_engine_step(command, cwd=None, startupinfo=None, **_):
    """One Java program of a client engine install. Some of them download files themselves.
    Most of Forge's steps (~25 s) give the same files for every Forge of one Minecraft version. A receipt beside the
    first file says what a step read and wrote; while both are unchanged, the step is not run again."""
    outputs = [value for option, value in zip(command, command[1:]) if option in ("--output", "--slim", "--extra", "--out-jar")]
    if outputs:
        _stop_if_cancelled()
        receipt = outputs[0] + ".vega_step.json"
        read = [a if a in outputs or not os.path.isfile(a) else sha1_file(a) for a in command[1:]]
        try:
            with open(receipt, encoding="utf-8") as f:
                if json.load(f) == [read, [sha1_file(o) for o in outputs]]:
                    return subprocess.CompletedProcess(command, 0, "")
        except (OSError, ValueError):
            pass
    for wait in (2, 5, None):
        done = run_cancellable(command, cwd, startupinfo)
        if done.returncode == 0:
            if outputs:
                try:
                    written = [read, [sha1_file(o) for o in outputs]]
                    with open(receipt, "w", encoding="utf-8") as f:
                        json.dump(written, f)
                except OSError:
                    pass  # it runs again next time
            return done
        if not _installer_download_failed(done.stdout):
            tail = " | ".join(line.strip() for line in done.stdout.splitlines()[-3:])[-300:]
            raise RuntimeError(tx(f"A step of the installation failed (Code: {done.returncode}): {tail}",
                                  f"Kurulumun bir adımı başarısız oldu (Kod: {done.returncode}): {tail}"))
        if wait is not None:
            _pause(wait)
    raise RuntimeError(tx("A file could not be downloaded. Check your internet connection and try again later.",
                          "Bir dosya indirilemedi. İnternetini kontrol edip biraz sonra yeniden dene."))


def _check_engine_steps() -> None:
    """minecraft_launcher_lib ignores the result of Forge's install steps: one dropped download left a Forge that counted
    as installed but could not start. The installers of the other engines ran only once."""
    from minecraft_launcher_lib import fabric, forge, quilt
    from minecraft_launcher_lib.mod_loader import _neoforge
    for module in (forge, _neoforge, fabric, quilt):
        module.subprocess = SimpleNamespace(run=_run_engine_step, PIPE=subprocess.PIPE)


def _file_stamp(path: str):
    try:
        info = os.stat(path)
        return info.st_mtime_ns, info.st_size
    except OSError:
        return None


def _shared_files(mc_dir: str, mc_version: str) -> list[str]:
    """Every Forge/NeoForge install writes the patched game files again that all installed versions for the same Minecraft start with."""
    libraries = os.path.join(mc_dir, "libraries")
    files = []
    for group in ("net/minecraft/client", "de/oceanlabs/mcp/mcp_config", "net/neoforged/neoform",
                  "net/minecraftforge/forge", "net/neoforged/neoforge"):
        folder = os.path.join(libraries, *group.split("/"))
        for version in os.listdir(folder) if os.path.isdir(folder) else []:
            if version.split("-")[0] == mc_version or mc_versions.extract_base_version(f"neoforge-{version}", default=None) == mc_version:
                files += [os.path.join(d, name) for d, _, names in os.walk(os.path.join(folder, version)) for name in names]
    return files


def _installed_versions(mc_dir: str) -> set[str]:
    versions_dir = os.path.join(mc_dir, "versions")
    return {v for v in (os.listdir(versions_dir) if os.path.isdir(versions_dir) else ()) if is_version_installed(mc_dir, v)}


def _undo_engine_install(record: dict) -> None:
    """Put the shared files back and forget the engine. The version file is written before the install is complete; left
    there, a failed engine would count as installed. Only this loader's files for this Minecraft: another install may be running."""
    for path, copy, before in record["files"]:
        if _file_stamp(path) != tuple(before):
            try:
                shutil.copy2(copy, path + ".part")
                os.replace(path + ".part", path)
            except OSError:
                continue  # one locked file must not keep the others broken
    mc_dir, mc_version = record["mc_dir"], record["mc_version"]
    for version in _installed_versions(mc_dir) - set(record["before"]):
        folder = os.path.join(mc_dir, "versions", version)
        half_game = version == mc_version and not os.path.isfile(os.path.join(folder, f"{version}.jar"))
        if half_game or (record["loader"] in version.lower() and mc_versions.extract_base_version(version, default=None) == mc_version):
            try:
                os.remove(os.path.join(folder, f"{version}.json"))
            except OSError:
                pass


def recover_interrupted_engine_installs() -> None:
    """Undo installs cut short by a power cut or a forced close, as if they had been cancelled."""
    import psutil
    for folder in Path(tempfile.gettempdir()).glob("vega_engine_*"):
        try:
            record = json.loads((folder / "install.json").read_text("utf-8"))
            try:
                if psutil.Process(record["pid"]).create_time() <= (folder / "install.json").stat().st_mtime:
                    continue  # still running; a younger process only got the same number
            except psutil.NoSuchProcess:
                pass
            except psutil.Error:
                continue
            _undo_engine_install(record)
        except (OSError, ValueError, KeyError, TypeError):
            if time.time() - folder.stat().st_mtime < 86400:
                continue  # nothing was installed yet; another launcher may be filling it right now
        shutil.rmtree(folder, ignore_errors=True)


@contextmanager
def _engine_install(mc_dir: str, mc_version: str, loader: str, cancelled: Callable[[], bool]):
    """Lets the programs of this install see Cancel, and undoes an engine that failed (or, at the next start, was cut short)."""
    # ignore_cleanup_errors: an antivirus holding the journal must not fail a finished install
    with tempfile.TemporaryDirectory(prefix="vega_engine_", ignore_cleanup_errors=True) as journal:
        files = [(path, shutil.copy2(path, os.path.join(journal, str(i))), _file_stamp(path))
                 for i, path in enumerate(_shared_files(mc_dir, mc_version) if "forge" in loader else ())]
        record = {"pid": os.getpid(), "mc_dir": os.path.abspath(mc_dir), "mc_version": mc_version, "loader": loader,
                  "before": sorted(_installed_versions(mc_dir)), "files": files}
        with open(os.path.join(journal, "install.json"), "w", encoding="utf-8") as f:
            json.dump(record, f)
        _engine_request.cancelled = cancelled
        _engine_request.installed_jvms = set()
        _engine_request.assets = beside = {"pool": ThreadPoolExecutor(1), "stop": threading.Event(), "started": {}}
        try:
            yield
            _wait_for_assets(beside["started"])
        except BaseException:
            _undo_engine_install(record)
            raise
        finally:
            del _engine_request.cancelled
            del _engine_request.installed_jvms
            del _engine_request.assets
            beside["stop"].set()
            beside["pool"].shutdown()
            for _ in range(10):  # emptied: a journal that stays behind would undo a good engine at the next start
                try:
                    open(os.path.join(journal, "install.json"), "w").close()
                    break
                except OSError:
                    time.sleep(0.2)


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
_engine_request = threading.local()  # .active while minecraft_launcher_lib asks for a file; .cancelled of this thread's install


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
        active = getattr(_engine_request, "active", False)
        send = lambda address: _unless_cancelled(lambda: orig_request(self, method, address, **kwargs)) if active \
            else orig_request(self, method, address, **kwargs)
        response = send(url)
        if response.status_code == 404 and str(url).startswith("https://maven.minecraftforge.net/") and "?" not in url:
            # Its cache can keep a wrong "not found" for hours; a query goes past that cache
            response.close()
            response = send(f"{url}?t={int(time.time())}")
            if response.status_code == 404 and "/forge/1.20.1-47.1." in url:
                # NeoForge's builds for 1.20.1 still call themselves Forge, but only NeoForge's own site has them
                response.close()
                response = send(url.replace("https://maven.minecraftforge.net/net/minecraftforge/",
                                            "https://maven.neoforged.net/releases/net/neoforged/"))
        # The library skips a file silently on any answer but 200. Right for "not found", wrong for a busy server.
        if active and (response.status_code >= 500 or response.status_code in (408, 429)):
            response.close()
            response.raise_for_status()
        return response

    request._vega_default_timeout = True
    requests.Session.request = request


def _retry_library_downloads() -> None:
    """minecraft_launcher_lib asks once per file: one stall (seen with maven.minecraftforge.net) undid a whole
    modpack install. It also leaves the half-written file, which it takes for a good one when it has no checksum."""
    import requests
    from urllib3.exceptions import HTTPError  # the library reads response.raw, so these come through unwrapped
    from minecraft_launcher_lib import _helper, forge, install, runtime
    from minecraft_launcher_lib.exceptions import InvalidChecksum
    if getattr(_helper.download_file, "_vega_retry", False):
        return

    def retrying(func, writes_file=False):
        def call(*args, **kwargs):
            callback = kwargs.get("callback") or next((a for a in args if isinstance(a, dict)), {})
            if "cancelled" in callback:  # libraries download in threads of their own, which do not know the install yet
                _engine_request.cancelled = callback["cancelled"]
            # Forge asks for the files of the game three times in one install, and each time they were all hashed again
            verified = callback.get("vega_verified", {})
            if writes_file and not kwargs.get("sha1") and os.path.normpath(args[1]) in callback.get("vega_listed_elsewhere", ()):
                return False
            before = _file_stamp(args[1]) if writes_file else None
            if before and kwargs.get("sha1") and not kwargs.get("overwrite") and verified.get(args[1]) == (kwargs["sha1"], before):
                _stop_if_cancelled()
                return False

            def remove_partial():  # but not an older file that the download has not touched yet
                if writes_file and _file_stamp(args[1]) != before:
                    try:
                        os.remove(args[1])
                    except OSError:
                        pass
            for wait in (1, 4, None):
                _engine_request.active = True
                try:
                    done = func(*args, **kwargs)
                    # The library ignores "not found". A checksum means the game needs the file; it runs without a sound, though.
                    if writes_file and not done and kwargs.get("sha1") and not os.path.isfile(args[1]) \
                            and f"{os.sep}assets{os.sep}" not in os.path.normpath(args[1]):
                        name = os.path.basename(args[1])
                        raise OSError(tx(f"A file the game needs was not found on the site: {name}. Try again later.",
                                         f"Oyunun ihtiyaç duyduğu bir dosya sitede bulunamadı: {name}. Biraz sonra yeniden dene."))
                    if writes_file and kwargs.get("sha1"):
                        verified[args[1]] = kwargs["sha1"], _file_stamp(args[1])
                    return done
                except (requests.RequestException, HTTPError, InvalidChecksum):
                    remove_partial()
                    if wait is None:
                        raise
                except _Cancelled:
                    remove_partial()
                    raise
                finally:
                    _engine_request.active = False
                _pause(wait)
        call._vega_retry = True
        return call

    for name in ("download_file", "get_requests_response_cache"):
        old = getattr(_helper, name)
        new = retrying(old, writes_file=name == "download_file")
        for module in [m for n, m in sys.modules.items() if n.startswith("minecraft_launcher_lib")]:
            if getattr(module, name, None) is old:  # each module imported the function by name
                setattr(module, name, new)
    old_install_libraries = install.install_libraries

    def install_libraries(version, libraries, path, callback, *args, **kwargs):
        # The library first tries every file on Mojang's site, also Forge's own with another address in the list: 58 slow "not found"
        artifacts = [(lib.get("downloads") or {}).get("artifact") or {} for lib in libraries]
        elsewhere = {os.path.normpath(os.path.join(path, "libraries", a["path"])) for a in artifacts
                     if a.get("path") and a.get("url") and not a["url"].startswith("https://libraries.minecraft.net/")}
        return old_install_libraries(version, libraries, path, {**callback, "vega_listed_elsewhere": elsewhere}, *args, **kwargs)
    for module in (install, forge):
        module.install_libraries = install_libraries
    _helper.shutil = SimpleNamespace(copyfileobj=_copy_unless_cancelled)  # that module's only use of it
    for module in (install, runtime):  # the version and Java lists are asked for directly
        module.requests = SimpleNamespace(get=retrying(requests.get), session=requests.session)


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
            # Not find_forge_version: it takes the first one, but Forge's list is not sorted (47.4.5 comes before 47.4.32)
            builds = [v for v in minecraft_launcher_lib.forge.list_forge_versions() if v.split("-")[0] == mc_version]
            forge_version = max(builds, key=lambda v: cmp_to_key(compare_versions)(v.split("-")[1]), default=None)
            if not forge_version:
                raise Exception(tx(f"Forge was not found for Minecraft {mc_version}.", f"Forge {mc_version} için bulunamadı."))
        target_version_arg = forge_version if f"{mc_version}-" in str(forge_version) else forge_file_version(mc_version, forge_version)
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
        unsupported = tx(f"NeoForge only supports Minecraft 1.20.2 and newer ({mc_version} is not supported). For 1.20.1 choose Forge.",
                         f"NeoForge yalnızca Minecraft 1.20.2 ve üzerini destekler ({mc_version} desteklenmiyor). "
                         f"1.20.1 için lütfen Forge seçin.")
        if not mc_versions.is_loader_supported_for_version("neoforge", mc_version):
            raise Exception(unsupported)
        import minecraft_launcher_lib.mod_loader
        _patch_neoforge_versions()
        neo = minecraft_launcher_lib.mod_loader.get_mod_loader("neoforge")
        clean_loader = re.sub(r"^neoforge[-_]?", "", loader_version, flags=re.IGNORECASE).strip() if loader_version else None
        try:
            clean_loader = clean_loader or neo.get_latest_loader_version(mc_version)
            if not clean_loader:
                raise Exception(tx(f"NeoForge was not found for Minecraft {mc_version}.", f"NeoForge {mc_version} için bulunamadı."))
            installed_ver = neo.install(mc_version, mc_dir, loader_version=clean_loader, callback=callback, java=java)
        except Exception as e:
            if "is not supported" in str(e).lower() or "unsupportedversion" in type(e).__name__.lower():
                raise Exception(unsupported) from e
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
            # every candidate, not the first: the mod's own version can look like one ("jei-26.1-1.10.2.jar")
            for v in dict.fromkeys(re.findall(
                    r"(?<![\d.])((?:1\.(?:[7-9]|\d{2})|" + mc_versions._YEAR + r"\.\d{1,2})(?:\.\d{1,2})?)(?!\.?\d)", name)):
                counts[v] = counts.get(v, 0) + 1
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

    @staticmethod
    def loader_build(software: str, mc_version: str, engine_id: Optional[str]) -> Optional[str]:
        """The build inside a client engine id ("1.20.1-forge-47.4.10" -> "47.4.10"), or None when that id is for
        another loader or Minecraft version than the server being installed."""
        name, mc = software.lower(), re.escape(mc_version)
        if "neoforge" in name:
            m = re.fullmatch(r"neoforge-(\d.*)", engine_id or "")
            if m and mc_versions.extract_base_version(engine_id, default=None) != mc_version:
                return None
        elif "forge" in name:
            # Forge's old installers write "1.7.10-Forge10.13.4.1614-1.7.10" or "Forge 10.13.4.1614-1.7.10"
            m = re.fullmatch(rf"(?i)(?={mc}-|.*-{mc}$)(?:{mc}-)?forge[- ]?(\d[\d.]*)(?:-{mc})?", engine_id or "")
        elif "fabric" in name:
            m = re.fullmatch(rf"fabric-loader-(\d.*)-{mc}", engine_id or "")
        elif "quilt" in name:
            m = re.fullmatch(rf"quilt-loader-(\d.*)-{mc}", engine_id or "")
        else:
            return None
        return m.group(1) if m else None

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

        ensure_safe_natives_extraction()  # retries, timeouts and Cancel for the library's downloads
        try:
            _install_jvm_once(component, target_mc_dir, callback=callback)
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
            "cancelled": _cancelled,
            "vega_verified": {},  # see _retry_library_downloads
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
            with _engine_install(target_mc_dir, mc_ver, loader, _cancelled):
                self.backend.install_vanilla(mc_ver, target_mc_dir, callback=cb)
            return mc_ver

        name, install = installers[loader]
        if on_progress:
            on_progress(0, 0, tx(f"Installing {name} {mc_ver}...", f"{name} {mc_ver} kuruluyor...", lang))
        # This Java only runs the installer, and Quilt's needs 17 even for a Java 8 game.
        java_for = "1.20.1" if loader == "quilt" and mc_versions.required_java_major(mc_ver) < 17 else mc_ver
        with _engine_install(target_mc_dir, mc_ver, loader, _cancelled):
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
        loader_version: Optional[str] = None,
    ) -> Path:
        """`loader_version` installs exactly that Forge/NeoForge/Fabric build (the one the client profile plays with)
        instead of the site's current pick, except a Fabric build that is not safe. `accept_loader` marks an upgrade the mods asked for: take the newest build,
        and raise before touching the server when even that one does not satisfy them."""
        def _log(msg: str):
            if on_log:
                on_log(msg)

        def _prog(pct: int):
            if on_progress:
                on_progress(pct)

        def _cancelled() -> bool:
            return bool(is_cancelled and is_cancelled())

        from mod_manager import ModrinthAPI, _wait_before_try

        def _retrying(action: Callable):
            """Forge's site often drops a file: three tries, unless the answer cannot change (no such file, no Java)."""
            for attempt in range(3):
                _wait_before_try(attempt, _cancelled)
                if _cancelled():
                    raise Exception(tx("Server download cancelled.", "Sunucu indirme işlemi iptal edildi.", lang))
                try:
                    return action()
                except OSError as e:
                    status = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "code", None) or 0
                    if attempt == 2 or isinstance(e, (FileNotFoundError, PermissionError)) or (
                            400 <= status < 500 and status not in (408, 429)):
                        raise
                    _log(tx(f"[WARNING] A file could not be downloaded, trying again ({attempt + 2}/3)...",
                            f"[UYARI] Bir dosya indirilemedi, yeniden deneniyor ({attempt + 2}/3)...", lang))

        def _fetch_json(address: str):
            request = urllib.request.Request(address, headers=ModrinthAPI.HEADERS)
            try:
                with urllib.request.urlopen(request, timeout=15) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except (http.client.HTTPException, ValueError) as e:  # cut off, or a "busy" page instead of the list
                raise OSError(f"{address}: {e}") from e

        url = ""
        is_installer = False

        if "purpur" in software.lower():
            url = f"https://api.purpurmc.org/v2/purpur/{version}/latest/download"
        elif "fabric" in software.lower():
            if loader_version and compare_versions(loader_version, FABRIC_LOG4J_SAFE) < 0:
                loader_version = None  # Log4Shell; before 0.12 there is no server file either. Newer ones run the same mods
            if not loader_version:
                _log(tx("Fetching Fabric metadata...", "Fabric meta verileri alınıyor...", lang))
                meta_json = _retrying(lambda: _fetch_json("https://meta.fabricmc.net/v2/versions/loader"))
                loader_version = next((item["version"] for item in meta_json if item.get("stable")), None)
                if not loader_version and meta_json:
                    loader_version = meta_json[0].get("version")
                if not loader_version:
                    loader_version = "0.15.11"
            url = f"https://meta.fabricmc.net/v2/versions/loader/{version}/{loader_version}/1.0.1/server/jar"
        elif "forge" in software.lower() and "neoforge" not in software.lower():
            if not loader_version:
                _log(tx("Fetching Forge version data...", "Forge sürüm verileri alınıyor...", lang))
                promos = _retrying(lambda: _fetch_json(
                    "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json")).get("promos", {})
                stable, newest = promos.get(f"{version}-recommended"), promos.get(f"{version}-latest")
                loader_version = (newest or stable) if accept_loader else (stable or newest)
                if not loader_version:
                    raise Exception(tx(f"Forge version not found for {version}.", f"{version} için Forge sürümü bulunamadı.", lang))
            build = _retrying(lambda: forge_file_version(version, loader_version))
            url = f"https://maven.minecraftforge.net/net/minecraftforge/forge/{build}/forge-{build}-installer.jar"
            is_installer = True
        elif "neoforge" in software.lower():
            if not loader_version:
                _log(tx("Fetching NeoForge version data...", "NeoForge sürüm verileri alınıyor...", lang))
                neo_data = _retrying(lambda: _fetch_json("https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge"))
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
                loader_version = valid_versions[-1]
            url = f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{loader_version}/neoforge-{loader_version}-installer.jar"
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

        def _download():
            with requests.get(url, headers=ModrinthAPI.HEADERS, stream=True, timeout=20) as response:
                response.raise_for_status()
                total_size = int(response.headers.get("Content-Length") or 0)

                def _on_written(downloaded: int):
                    if _cancelled():
                        raise Exception(tx("Server download cancelled.", "Sunucu indirme işlemi iptal edildi.", lang))
                    # -1 = unknown length: the UI shows a busy bar instead of a stuck 0%
                    _prog(min(100, int(downloaded * 100 / total_size)) if total_size > 0 else -1)

                save_response(response, download_path, _on_written)

        _ensure_default_http_timeout()  # also gets past a wrong "not found" of Forge's site
        _retrying(_download)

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

                def _run_installer():
                    def _show(line: str):
                        _log(tx(f"Installing: {line.strip()[:80]}", f"Kurulum: {line.strip()[:80]}", lang))

                    _engine_request.cancelled = _cancelled
                    try:
                        done = run_cancellable([console_java(java_exe), "-jar", installer_path, "--installServer"], server_dir, on_line=_show)
                    except _Cancelled:
                        raise Exception(tx("Server download cancelled.", "Sunucu indirme işlemi iptal edildi.", lang)) from None
                    finally:
                        del _engine_request.cancelled
                    if done.returncode and _installer_download_failed(done.stdout):  # what did download is kept and not fetched again
                        raise OSError(tx(
                            f"{software} could not be installed: a file could not be downloaded. Check your internet connection and try again later.",
                            f"{software} kurulamadı: bir dosya indirilemedi. İnternetini kontrol edip biraz sonra yeniden dene.", lang))
                    return done.returncode

                exit_code = _retrying(_run_installer)
                if exit_code == 0:
                    _log(tx(f"[INFO] {software} installation completed.", f"[BİLGİ] {software} kurulumu tamamlandı.", lang))
                    # Only Forge before 1.17 is started as server.jar; a newer run.bat calls its forge-*-shim.jar by name
                    has_run_bat = os.path.exists(os.path.join(server_dir, "run.bat"))
                    for f in [] if has_run_bat else os.listdir(server_dir):
                        f_low = f.lower()
                        if (f.startswith("forge-") or f.startswith("neoforge-") or f_low.startswith("forge-") or f_low.startswith("neoforge-")) and f_low.endswith(".jar") and not f_low.endswith("-shim.jar"):  # a shim is the previous engine's
                            replace_file(os.path.join(server_dir, f), os.path.join(server_dir, "server.jar"))
                            break
                else:
                    raise Exception(
                        tx(f"{software} installation failed (Code: {exit_code}).", f"{software} kurulumu başarısız oldu (Kod: {exit_code}).", lang)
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

        # Older launcher versions put a Playit mod here for the previous game version; playit_agent.py replaces it
        for sub, engine in (("plugins", "purpur"), ("mods", "fabric"), ("mods", "forge"), ("mods", "neoforge")):
            old_playit = os.path.join(server_dir, sub, f"playit-{engine}.jar")
            if os.path.exists(old_playit):
                try:
                    os.remove(old_playit)
                    _log(tx("[INFO] Removed the old Playit mod. The launcher asks for permission to use Playit's own program when "
                            "the server starts; the internet address will be a new one.",
                            "[BİLGİ] Eski Playit modu kaldırıldı. Sunucu başlarken launcher, Playit'in kendi programı için izin ister; "
                            "internet adresi değişir.", lang))
                except OSError as e:
                    _log(tx(f"[WARNING] The old Playit mod could not be removed: {e}", f"[UYARI] Eski Playit modu kaldırılamadı: {e}", lang))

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
