import contextlib
import hashlib
import http.client
import io
import json
import os
import sys
import subprocess
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import runtime_provisioner
from java_provisioner import JavaProvisioner
from runtime_provisioner import (RuntimeProvisioner, RuntimeSpec, is_version_installed,
                                 resolve_forge_version_id)


def _touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _install_version(mc_dir, version_id, with_json=True):
    os.makedirs(os.path.join(mc_dir, "versions", version_id), exist_ok=True)
    if with_json:
        _touch(os.path.join(mc_dir, "versions", version_id, f"{version_id}.json"), b"{}")


class EngineDownloadRetryTests(unittest.TestCase):
    """A real server that stops in the middle of the file, as maven.minecraftforge.net did."""
    def _download(self, stalls):
        requests_seen, release = [], threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests_seen.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", "8")
                self.end_headers()
                self.wfile.write(b"half")
                self.wfile.flush()
                if len(requests_seen) <= stalls:
                    release.wait(10)
                else:
                    self.wfile.write(b"done")

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(release.set)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "forge-installer.jar")
        runtime_provisioner.ensure_safe_natives_extraction()
        from minecraft_launcher_lib import forge
        error = None
        with mock.patch.object(runtime_provisioner, "_DEFAULT_HTTP_TIMEOUT", (5, 0.3)), \
                mock.patch.object(runtime_provisioner.time, "sleep"):
            try:
                forge.download_file(f"http://127.0.0.1:{server.server_port}/x.jar", path)
            except Exception as e:
                error = e
        return path, len(requests_seen), error

    def test_a_stalled_engine_file_is_downloaded_again(self):
        path, tries, error = self._download(stalls=2)
        self.assertEqual((error, tries), (None, 3))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"halfdone")

    def test_giving_up_leaves_no_half_file(self):
        path, tries, error = self._download(stalls=99)
        self.assertEqual(tries, 3)
        self.assertIn("Read timed out", str(error))
        self.assertFalse(os.path.exists(path))


    def _answers(self, *answers, sha1=None):
        """(result, requests made) of an engine file whose server answers with these (status, body) pairs in turn."""
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, body = answers[min(len(seen), len(answers) - 1)]
                seen.append(self.path)
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        runtime_provisioner.ensure_safe_natives_extraction()
        from minecraft_launcher_lib import install
        with tempfile.TemporaryDirectory() as d, mock.patch.object(runtime_provisioner.time, "sleep"):
            url = f"http://127.0.0.1:{server.server_port}/x.jar"
            try:
                result = install.download_file(url, os.path.join(d, "x.jar"), sha1=sha1)
            except Exception as e:
                result = type(e).__name__
            return result, len(seen)

    def test_a_busy_server_or_a_damaged_file_is_asked_again(self):
        good = hashlib.sha1(b"good").hexdigest()
        self.assertEqual(self._answers((503, b""), (429, b""), (200, b"good")), (True, 3))
        self.assertEqual(self._answers((503, b"")), ("HTTPError", 3))  # was skipped without a word
        self.assertEqual(self._answers((404, b"")), (False, 1))  # normal: the library then tries the next address
        self.assertEqual(self._answers((200, b"baad"), (200, b"good"), sha1=good), (True, 2))


    def test_cancel_does_not_wait_for_a_silent_or_slow_server(self):
        # maven.minecraftforge.net kept silent for 16 s before it sent the installer
        release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/silent":
                    release.wait(8)
                self.send_response(200)
                self.send_header("Content-Length", "800000")
                self.end_headers()
                try:
                    if self.path == "/stall":  # stops halfway through the file
                        self.wfile.write(b"x" * 100)
                        release.wait(8)
                    for _ in range(80):
                        self.wfile.write(b"x" * 10000)
                        release.wait(0.1)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(release.set)
        runtime_provisioner.ensure_safe_natives_extraction()
        from minecraft_launcher_lib import install

        def library_in_a_worker(url, mc, callback):
            name = {"name": "a:b:1", "downloads": {"artifact": {"url": url, "path": "b.jar", "sha1": "0"}}, "url": url}
            install.install_libraries("v", [name], mc, callback)
        ways = {"file": lambda url, mc, callback: install.download_file(url, os.path.join(mc, "b.jar")), "library": library_in_a_worker}
        for path in ("silent", "stall", "slow"):
            for way, download in ways.items():
                with self.subTest(path=path, way=way), tempfile.TemporaryDirectory() as mc, \
                        mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="java"):
                    cancel_at = time.monotonic() + 0.7
                    url = f"http://127.0.0.1:{server.server_port}/{path}"
                    backend = mock.Mock(install_forge=lambda _v, _d, _l, callback, java: download(url, mc, callback))
                    with self.assertRaisesRegex(Exception, "iptal"):
                        RuntimeProvisioner(installer_backend=backend, mc_dir=mc).install_client_runtime(
                            RuntimeSpec("1.20.1", "forge"), is_cancelled=lambda: time.monotonic() > cancel_at)
                    self.assertLess(time.monotonic() - cancel_at, 1.5)
                    self.assertEqual([f for _, _, names in os.walk(mc) for f in names], [])  # half a file would count as a good one

        def optifine(url, mc, callback):
            with mock.patch.object(optifine_installer, "SITE", url):
                optifine_installer.install("1.20.1", mc, None, callback, "java", None)
        import optifine_installer
        cancel_at = time.monotonic() + 0.7
        with tempfile.TemporaryDirectory() as mc, mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="java"):
            backend = mock.Mock(install_optifine=lambda _v, d, _l, callback, java: optifine(
                f"http://127.0.0.1:{server.server_port}", d, callback))
            with mock.patch.object(Handler, "do_GET", lambda self: release.wait(8)), self.assertRaisesRegex(Exception, "iptal"):
                RuntimeProvisioner(installer_backend=backend, mc_dir=mc).install_client_runtime(
                    RuntimeSpec("1.20.1", "optifine"), is_cancelled=lambda: time.monotonic() > cancel_at)
        self.assertLess(time.monotonic() - cancel_at, 1.5)

    def test_a_download_that_never_started_keeps_the_old_file(self):
        # Mojang had changed 1.20.1.json; Cancel or no internet deleted the old one, and with it every engine built on it
        import requests
        runtime_provisioner.ensure_safe_natives_extraction()
        from minecraft_launcher_lib import install
        with tempfile.TemporaryDirectory() as mc, mock.patch.object(runtime_provisioner, "_pause"), \
                mock.patch("requests.get", side_effect=requests.ConnectionError("offline")):
            old = os.path.join(mc, "1.20.1.json")
            with open(old, "w") as f:
                f.write("{}")
            with self.assertRaises(requests.ConnectionError):
                install.download_file("http://127.0.0.1:9/x", old, {}, sha1="0" * 40)
            self.assertTrue(os.path.isfile(old))

    def test_java_download_can_be_cancelled_too(self):
        def java(*_args, **_kwargs):
            self.assertTrue(hasattr(runtime_provisioner._engine_request, "cancelled"))
            return "java"
        with tempfile.TemporaryDirectory() as mc, mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", side_effect=java):
            RuntimeProvisioner(installer_backend=mock.Mock(), mc_dir=mc).install_client_runtime(RuntimeSpec("1.20.1", "fabric"))

    def test_java_install_is_reused_only_within_the_same_engine_install(self):
        from minecraft_launcher_lib import install, runtime

        runtime_provisioner.ensure_safe_natives_extraction()
        component = "java-runtime-delta"
        with tempfile.TemporaryDirectory() as mc, mock.patch.object(runtime, "install_jvm_runtime") as download, \
                mock.patch.object(runtime, "get_executable_path", return_value="java") as executable:
            with runtime_provisioner._engine_install(mc, "1.21.1", "fabric", lambda: False):
                runtime_provisioner._install_jvm_once(component, mc)
                install.install_jvm_runtime(component, mc)
                download.assert_called_once_with(component, mc)

                executable.return_value = None
                install.install_jvm_runtime(component, mc)
                self.assertEqual(download.call_count, 2)

            executable.return_value = "java"
            with runtime_provisioner._engine_install(mc, "1.21.1", "fabric", lambda: False):
                install.install_jvm_runtime(component, mc)
                self.assertEqual(download.call_count, 3)

    def test_forge_step_runs_again_only_when_its_files_changed(self):
        with tempfile.TemporaryDirectory() as d:
            source, out = os.path.join(d, "in.jar"), os.path.join(d, "out.jar")
            runs = []

            def write(path, text):
                with open(path, "w") as f:
                    f.write(text)

            def program(command, *_args, **_kwargs):
                runs.append(command)
                write(out, "made")
                return subprocess.CompletedProcess(command, 0, "")

            def step(java="java"):
                with mock.patch.object(runtime_provisioner, "run_cancellable", program):
                    runtime_provisioner._run_engine_step([java, "-cp", "x", "Main", "--input", source, "--output", out])
                return len(runs)
            write(source, "a")
            self.assertEqual((step(), step(), step(java="other java")), (1, 1, 1))
            write(out, "broken")
            self.assertEqual((step(), step()), (2, 2))
            os.remove(out)
            self.assertEqual(step(), 3)
            write(source, "b")
            self.assertEqual((step(), step()), (4, 4))

    def test_files_of_one_install_are_checked_once_and_asked_at_the_listed_address(self):
        import hashlib
        import requests
        from minecraft_launcher_lib import _helper, install
        runtime_provisioner.ensure_safe_natives_extraction()
        sha1 = hashlib.sha1(b"jar").hexdigest()
        lib = lambda name, host: {"name": f"g:{name}:1", "downloads": {"artifact": {
            "url": f"https://{host}/g/{name}/1/{name}-1.jar", "path": f"g/{name}/1/{name}-1.jar", "sha1": sha1}}}
        asked = []

        def send(_adapter, request, **_kwargs):
            import io
            from urllib3 import HTTPResponse
            asked.append(request.url)
            response = requests.Response()
            response.status_code, response.url, response.request = 200, request.url, request
            response.raw = HTTPResponse(io.BytesIO(b"jar"), status=200, preload_content=False)
            return response
        with tempfile.TemporaryDirectory() as mc, mock.patch("requests.adapters.HTTPAdapter.send", send), \
                mock.patch.object(_helper, "get_sha1_hash", wraps=_helper.get_sha1_hash) as checks:
            libraries = [lib("forge", "maven.minecraftforge.net"), lib("mojang", "libraries.minecraft.net")]
            callback = {"cancelled": lambda: False, "vega_verified": {}}
            install.install_libraries("v", libraries, mc, callback)
            self.assertEqual(sorted(asked), ["https://libraries.minecraft.net/g/mojang/1/mojang-1.jar",
                                             "https://maven.minecraftforge.net/g/forge/1/forge-1.jar"])
            checks.reset_mock()
            install.install_libraries("v", libraries, mc, callback)
            checks.assert_not_called()
            with open(os.path.join(mc, "libraries", "g", "forge", "1", "forge-1.jar"), "w") as f:
                f.write("changed since")
            install.install_libraries("v", libraries, mc, callback)
            self.assertEqual(len(asked), 3)
            install.install_libraries("v", libraries, mc, {"cancelled": lambda: False, "vega_verified": {}})  # the next install
            self.assertEqual(checks.call_count, 4)

    def test_engine_waits_for_the_game_files_it_loads_beside(self):
        import threading
        go, calls = threading.Event(), []

        def assets(data, path, callback):
            calls.append(data)
            while not go.wait(0.01):
                if callback["cancelled"]():
                    raise OSError("stopped")
            if data.get("bad"):
                raise OSError("no sounds")
        data = {"assetIndex": {"sha1": "1"}}
        beside = lambda d: runtime_provisioner._install_assets_beside(assets, d, "mc", {"cancelled": lambda: False})
        with tempfile.TemporaryDirectory() as mc:
            with runtime_provisioner._engine_install(mc, "1.21.1", "fabric", lambda: False):
                beside(data)
                beside(data)  # the loader's own version lists the same files
                threading.Timer(0.3, go.set).start()
            self.assertEqual((go.is_set(), len(calls)), (True, 1))
            with self.assertRaisesRegex(OSError, "no sounds"):
                with runtime_provisioner._engine_install(mc, "1.21.1", "fabric", lambda: False):
                    beside({**data, "bad": True})
            go.clear()
            with self.assertRaisesRegex(ValueError, "installer"):  # and does not wait when something else failed
                with runtime_provisioner._engine_install(mc, "1.21.1", "fabric", lambda: False):
                    beside(data)
                    raise ValueError("installer")

    def test_wrong_404_from_the_cache_of_forges_site_is_asked_again(self):
        # 2026-12-31: a 404 for the existing 47.4.32 installer stayed in the site's cache; the same address with a query worked
        import requests
        asked = []

        def send(_adapter, request, **_kwargs):
            asked.append(request.url)
            response = requests.Response()
            response.status_code, response.url, response.request = 200 if "?" in request.url and "there" in request.url else 404, request.url, request
            response._content = b""
            return response
        runtime_provisioner.ensure_safe_natives_extraction()
        with mock.patch("requests.adapters.HTTPAdapter.send", send):
            for url, status, tries in (("https://maven.minecraftforge.net/there.jar", 200, 2),
                                       ("https://maven.minecraftforge.net/missing.jar", 404, 2),
                                       ("https://maven.minecraftforge.net/net/minecraftforge/forge/1.20.1-47.1.99/a.jar", 404, 3),
                                       ("https://libraries.minecraft.net/there.jar", 404, 1)):
                with self.subTest(url=url):
                    asked.clear()
                    self.assertEqual(requests.get(url).status_code, status)
                    self.assertEqual(len(asked), tries)
                    if tries == 3:  # a NeoForge build for 1.20.1, which only NeoForge's site has
                        self.assertEqual(asked[-1], "https://maven.neoforged.net/releases/net/neoforged/forge/1.20.1-47.1.99/a.jar")

    def test_install_fails_when_a_needed_library_does_not_exist_on_the_site(self):
        import requests
        missing = requests.Response()
        missing.status_code = 404
        runtime_provisioner.ensure_safe_natives_extraction()
        from minecraft_launcher_lib import install
        with tempfile.TemporaryDirectory() as mc, mock.patch("requests.Session.request", return_value=missing):
            library = {"name": "a:need:1", "downloads": {"artifact": {"url": "https://x/need.jar", "path": "need.jar", "sha1": "0" * 40}}}
            with self.assertRaisesRegex(OSError, "need.jar"):  # the engine counted as installed, but could not start
                install.install_libraries("v", [library], mc, {})
            _touch(os.path.join(mc, "libraries", "need.jar"), b"came with the installer")
            install.install_libraries("v", [library], mc, {})
            # the game runs without one of its sounds
            self.assertFalse(install.download_file("https://x/s", os.path.join(mc, "assets", "objects", "s"), {}, sha1="0" * 40))

    def test_java_for_a_server_is_downloaded_with_retries(self):
        import minecraft_launcher_lib.runtime as rt
        with tempfile.TemporaryDirectory() as mc, mock.patch.dict(os.environ, {"APPDATA": mc}), \
                mock.patch.object(runtime_provisioner.DEFAULT_JAVA_PROVISIONER, "find_system_compatible_java", return_value=None), \
                mock.patch.object(runtime_provisioner.DEFAULT_JAVA_PROVISIONER, "find_portable_temurin", return_value=None), \
                mock.patch.object(runtime_provisioner, "ensure_safe_natives_extraction") as patch_library, \
                mock.patch.object(rt, "install_jvm_runtime", side_effect=lambda *a, **k: patch_library.assert_called()) as download:
            with self.assertRaises(RuntimeError):  # nothing was really downloaded
                RuntimeProvisioner(mc_dir=mc).ensure_java_runtime("1.20.1", mc)
        download.assert_called_once()
        patch_library.assert_called()

    def test_newest_forge_is_chosen_from_an_unsorted_list(self):
        listed = ["1.20.1-47.4.5", "1.20.1-47.4.0", "1.21.1-52.1.24", "1.20.1-47.4.10", "1.20.1-47.4.32", "1.20.1-47.4.28",
                  "1.7.10-10.13.4.1614-1.7.10", "1.7.10-10.13.4.1558-1.7.10"]
        for mc, newest in (("1.20.1", "1.20.1-47.4.32"), ("1.7.10", "1.7.10-10.13.4.1614-1.7.10")):
            with mock.patch("minecraft_launcher_lib.forge.list_forge_versions", return_value=listed), \
                    mock.patch("minecraft_launcher_lib.forge.install_forge_version") as install:
                runtime_provisioner.DefaultClientInstallerBackend().install_forge(mc, "C:/none")
            self.assertEqual(install.call_args[0][0], newest)


class EngineInstallStepTests(unittest.TestCase):
    """The Java programs a Forge/NeoForge client install runs, with outputs seen when a connection was cut."""
    CUT = "java.net.SocketException: Unexpected end of file from server"

    def _step(self, *results):
        runtime_provisioner.ensure_safe_natives_extraction()
        from minecraft_launcher_lib import fabric, forge, quilt
        from minecraft_launcher_lib.mod_loader import _neoforge
        for other in (_neoforge, fabric, quilt):
            self.assertIs(other.subprocess.run, forge.subprocess.run)
        runs = [mock.Mock(stdout=out, returncode=code) for out, code in results]
        with mock.patch.object(runtime_provisioner, "run_cancellable", side_effect=runs, create=True) as run, \
                mock.patch.object(runtime_provisioner.time, "sleep"):
            try:
                forge.subprocess.run(["java", "-jar", "x.jar"], startupinfo=None)
                error = None
            except Exception as e:
                error = str(e)
        return run.call_count, error

    def test_a_step_that_lost_its_connection_runs_again(self):
        fabric = "java.io.IOException: Request to https://meta.fabricmc.net/v2/versions/loader using DIRECT failed: meta.fabricmc.net"
        for output in (self.CUT, fabric, "Caused by: java.net.http.HttpTimeoutException: request timed out"):
            self.assertEqual(self._step((output, 1), ("ok", 0)), (2, None), output)
        tries, error = self._step(*[(self.CUT, 1)] * 3)
        self.assertEqual(tries, 3)
        self.assertIn("indirilemedi", error)

    def test_a_failed_step_is_never_taken_for_a_finished_install(self):
        tries, error = self._step(("FileNotFoundException: client-srg.jar", 1))
        self.assertEqual(tries, 1)
        self.assertIn("client-srg.jar", error)

    def _cancel_after(self, seconds, install):
        """Seconds between Cancel and the end of `install(java command)`, run by a client engine install."""
        cancel_at = time.monotonic() + seconds
        backend = mock.Mock(install_forge=lambda *_, **__: install())
        with tempfile.TemporaryDirectory() as mc, \
                mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="java"), \
                self.assertRaisesRegex(Exception, "iptal"):
            RuntimeProvisioner(installer_backend=backend, mc_dir=mc).install_client_runtime(
                RuntimeSpec("1.20.1", "forge"), is_cancelled=lambda: time.monotonic() > cancel_at)
        return time.monotonic() - cancel_at

    def test_cancel_ends_a_running_installer_and_its_children_at_once(self):
        import psutil
        runtime_provisioner.ensure_safe_natives_extraction()
        from minecraft_launcher_lib import forge
        with tempfile.TemporaryDirectory() as d:
            pids = os.path.join(d, "pids")
            child = "import time; time.sleep(30)"
            parent = (f"import os, subprocess, sys; p = subprocess.Popen([sys.executable, '-c', {child!r}]); "
                      f"open({pids!r}, 'w').write(f'{{os.getpid()}} {{p.pid}}'); p.wait()")
            waited = self._cancel_after(1.5, lambda: forge.subprocess.run([sys.executable, "-c", parent]))
            with open(pids) as f:
                started = [int(pid) for pid in f.read().split()]
        self.assertLess(waited, 5)
        self.assertEqual([pid for pid in started if psutil.pid_exists(pid)], [])

    def test_cancel_ends_the_wait_before_the_next_try(self):
        runtime_provisioner.ensure_safe_natives_extraction()
        from minecraft_launcher_lib import forge
        failing = f"print({self.CUT!r}); raise SystemExit(1)"
        self.assertLess(self._cancel_after(1, lambda: forge.subprocess.run([sys.executable, "-c", failing])), 1)

    def test_output_arrives_line_by_line_while_the_program_runs(self):
        seen = []
        code = "import time; print('one', flush=True); time.sleep(1.5); print('two'); raise SystemExit(3)"
        done = runtime_provisioner.run_cancellable([sys.executable, "-c", code],
                                                   on_line=lambda line: seen.append((line.strip(), time.monotonic())))
        self.assertEqual(([s for s, _ in seen], done.returncode, done.stdout), (["one", "two"], 3, "one\ntwo\n"))
        self.assertGreater(seen[1][1] - seen[0][1], 0.5)

    def test_a_program_that_never_ends_is_stopped_at_its_time_limit(self):
        import subprocess
        begun = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            runtime_provisioner.run_cancellable([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)
        self.assertLess(time.monotonic() - begun, 5)

    def test_a_cancelled_install_gives_back_the_files_other_engines_use(self):
        # Real Forge 1.20.1: Cancel left half of client-srg.jar, which the two installed Forge versions also start with
        for loader, ours in (("forge", "net/minecraftforge/forge/1.20.1-47.4.10/client.jar"),
                             ("neoforge", "net/neoforged/neoforge/20.1.9/client.jar")):
            for error in (OSError("cancelled"), None):
                with self.subTest(loader=loader, error=error), tempfile.TemporaryDirectory() as mc:
                    paths = [os.path.join(mc, "libraries", *p.split("/")) for p in
                             ("net/minecraft/client/1.20.1-2023/client-srg.jar", "de/oceanlabs/mcp/mcp_config/1.20.1-2023/map.txt", ours)]
                    for path in paths:
                        os.makedirs(os.path.dirname(path))
                        with open(path, "w") as f:
                            f.write("whole file")

                    def install(*_, **__):
                        os.remove(paths[1])
                        for path in (paths[0], paths[2]):
                            with open(path, "w") as f:
                                f.write("new")
                        if error:
                            raise error
                        return "id"
                    backend = mock.Mock(**{f"install_{loader}.side_effect": install})
                    with mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="java"), \
                            self.assertRaises(OSError) if error else contextlib.nullcontext():
                        RuntimeProvisioner(installer_backend=backend, mc_dir=mc).install_client_runtime(RuntimeSpec("1.20.1", loader))
                    now = [open(p).read() if os.path.exists(p) else None for p in paths]
                    self.assertEqual(now, ["whole file"] * 3 if error else ["new", None, "new"])

    def test_a_failed_install_does_not_look_installed(self):
        others = ("neoforge-21.1.269", "fabric-loader-0.16.10-1.21.4")  # finished by another install meanwhile
        for loader, new in (("forge", "1.20.1-forge-47.4.10"), ("fabric", "fabric-loader-0.16.10-1.20.1"),
                            ("quilt", "quilt-loader-0.26.4-1.20.1"), ("vanilla", "1.20.1")):
            for has_game_jar in (False, True):
                with self.subTest(loader=loader, has_game_jar=has_game_jar), tempfile.TemporaryDirectory() as mc:
                    put = lambda v, kind="json": _touch(os.path.join(mc, "versions", v, f"{v}.{kind}"))
                    old = "1.20.1-forge-47.4.0"
                    put(old)

                    def fails(*_, **__):
                        for version in ("1.20.1", new, *others):
                            put(version)
                        if has_game_jar:
                            put("1.20.1", "jar")
                        raise OSError("cut")
                    backend = mock.Mock(**{f"install_{loader}.side_effect": fails})
                    with mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="java"), self.assertRaises(OSError):
                        RuntimeProvisioner(installer_backend=backend, mc_dir=mc).install_client_runtime(RuntimeSpec("1.20.1", loader))
                    left = {v for v in ("1.20.1", new, old, *others) if runtime_provisioner.is_version_installed(mc, v)}
                    self.assertEqual(left, {old, *others} | ({"1.20.1"} if has_game_jar else set()))

    @unittest.skipUnless(os.name == "nt", "open files can be deleted")
    def test_a_journal_in_use_does_not_cost_a_finished_engine(self):
        from pathlib import Path
        name = "fabric-loader-0.16.10-1.20.1"
        with tempfile.TemporaryDirectory() as root:
            mc, temp = os.path.join(root, "mc"), os.path.join(root, "temp")
            os.makedirs(temp)
            with mock.patch.object(tempfile, "tempdir", temp):
                with runtime_provisioner._engine_install(mc, "1.20.1", "fabric", lambda: False):
                    _install_version(mc, name)
                    [journal] = Path(temp).glob("vega_engine_*/install.json")
                    held = open(journal)  # an antivirus looks at it
                held.close()
                self.assertTrue(journal.exists())
                with mock.patch("psutil.Process", side_effect=AssertionError("nothing left to undo")):  # the next start
                    runtime_provisioner.recover_interrupted_engine_installs()
            self.assertTrue(is_version_installed(mc, name))

    def test_an_install_cut_short_is_undone_at_the_next_start(self):
        # A power cut or a forced close: no cleanup of ours runs, so a real process dies in the middle of it
        with tempfile.TemporaryDirectory() as root:
            mc, temp = os.path.join(root, "mc"), os.path.join(root, "temp")
            os.makedirs(temp)
            shared = os.path.join(mc, "libraries", "net", "minecraft", "client", "1.20.1-2023", "client-srg.jar")
            put = lambda path, text="{}": (os.makedirs(os.path.dirname(path), exist_ok=True), open(path, "w").write(text))
            version = lambda v: os.path.join(mc, "versions", v, f"{v}.json")
            put(shared, "whole file")
            put(version("1.20.1-forge-47.4.0"))
            code = ("import os, sys\nfrom runtime_provisioner import _engine_install\nmc, shared, new = sys.argv[1:]\n"
                    "with _engine_install(mc, '1.20.1', 'forge', lambda: False):\n"
                    "    open(shared, 'w').write('ha')\n    os.makedirs(os.path.dirname(new)); open(new, 'w').write('{}')\n    os._exit(1)")
            repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            subprocess.run([sys.executable, "-c", code, mc, shared, version("1.20.1-forge-47.4.10")], cwd=repo,
                           env={**os.environ, "TEMP": temp, "TMP": temp, "TMPDIR": temp})
            self.assertTrue(runtime_provisioner.is_version_installed(mc, "1.20.1-forge-47.4.10"))
            [cut] = os.listdir(temp)
            record = os.path.join(temp, cut, "install.json")
            with open(record) as f:
                data = json.load(f)
            put(record, json.dumps({**data, "pid": os.getpid()}))  # after a restart another program has the number
            os.utime(record, (1, 1))
            for name, age in (("vega_engine_old", 90000), ("vega_engine_now", 0)):  # without a record: older launchers, or one just starting
                os.makedirs(os.path.join(temp, name))
                os.utime(os.path.join(temp, name), (time.time() - age,) * 2)
            with mock.patch("tempfile.gettempdir", return_value=temp):
                with runtime_provisioner._engine_install(mc, "1.20.1", "fabric", lambda: False):
                    runtime_provisioner.recover_interrupted_engine_installs()
                    self.assertEqual(len(os.listdir(temp)), 2)  # the install of a running launcher is left alone
            self.assertEqual(os.listdir(temp), ["vega_engine_now"])
            with open(shared) as f:
                self.assertEqual(f.read(), "whole file")
            self.assertEqual(os.listdir(os.path.join(mc, "versions", "1.20.1-forge-47.4.10")), [])
            self.assertTrue(runtime_provisioner.is_version_installed(mc, "1.20.1-forge-47.4.0"))


class JavaProvisionerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mc = self.tmp.name
        self.prov = JavaProvisioner(default_mc_dir=self.mc)

    def tearDown(self):
        self.tmp.cleanup()

    def _majors(self, mapping):
        def major(exe):
            return next((v for k, v in mapping.items() if k in exe.replace("\\", "/")), None)
        p1 = mock.patch("java_provisioner.get_java_major_version", side_effect=major)
        p1.start()
        self.addCleanup(p1.stop)

    def test_java_16_no_longer_accepted_for_17(self):
        self._majors({"jdk16": 16, "jdk17": 17})
        self.assertFalse(JavaProvisioner.is_java_compatible("C:/jdk16/bin/java.exe", 17))
        self.assertTrue(JavaProvisioner.is_java_compatible("C:/jdk17/bin/java.exe", 17))

    def test_runtime_statuses_share_a_fresh_system_scan(self):
        portable = os.path.join(self.mc, "runtime", "temurin-17", "bin", "javaw.exe")
        _touch(portable)
        self._majors({"temurin-17": 17, "jdk8": 8, "jdk21": 21, "jdk25": 25})
        discovered = ["jdk8/java", "jdk21/java", "jdk25/java"]
        with mock.patch.object(self.prov, "_system_java_candidates", side_effect=lambda: iter(discovered)) as scan, \
             mock.patch("java_provisioner.get_java_full_version_string", return_value=None):
            statuses = self.prov.get_all_statuses()
            scan.assert_called_once_with()
            self.assertEqual([statuses[major]["path"] for major in (8, 17, 21, 25)],
                             ["jdk8/java", portable, "jdk21/java", "jdk25/java"])
            discovered.remove("jdk21/java")
            self.assertEqual(self.prov.get_all_statuses()[21]["path"], "jdk25/java")
            self.assertEqual(scan.call_count, 2)

    def test_portable_temurin_prefers_javaw(self):
        base = os.path.join(self.mc, "runtime", "temurin-17", "jdk-17", "bin")
        _touch(os.path.join(base, "java.exe"))
        _touch(os.path.join(base, "javaw.exe"))
        self._majors({"temurin-17": 17})
        found = self.prov.find_portable_temurin(17, self.mc)
        self.assertEqual(os.path.basename(found), "javaw.exe")
        self.assertIsNone(self.prov.find_portable_temurin(21, self.mc))

    def test_resolve_prefers_compatible_custom_java_then_portable(self):
        custom = os.path.join(self.mc, "custom", "jdk21", "bin", "java.exe")
        _touch(custom)
        portable = os.path.join(self.mc, "runtime", "temurin-21", "bin", "javaw.exe")
        _touch(portable)
        self._majors({"jdk21": 21, "temurin-21": 21})
        with mock.patch.object(JavaProvisioner, "find_system_compatible_java", return_value=None):
            self.assertEqual(self.prov.resolve_java_runtime("1.21.1", self.mc, custom_java=custom), (21, custom))
            self.assertEqual(self.prov.resolve_java_runtime("1.21.1", self.mc)[1], portable)
            # incompatible custom Java (21 for a Java 17 version) is skipped
            self.assertEqual(self.prov.resolve_java_runtime("1.20.1", self.mc, custom_java=custom), (17, None))

    def test_resolve_neoforge_id_needs_java_17(self):
        with mock.patch.object(JavaProvisioner, "find_system_compatible_java", return_value=None):
            self.assertEqual(self.prov.resolve_java_runtime("neoforge-20.4.237", self.mc)[0], 17)

    def _fake_download(self, payload: bytes, *, checksum: str | None = None, content_length: int | None = None):
        import hashlib, json
        sha = checksum if checksum is not None else hashlib.sha256(payload).hexdigest()
        meta_bytes = json.dumps([{"binary": {"package": {"link": "https://example.invalid/jdk.zip", "checksum": sha}}}]).encode("utf-8")

        def _open(req, timeout=30):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            resp = mock.MagicMock()
            resp.__enter__.return_value = resp
            if "/assets/latest/" in url:
                resp.headers = {"Content-Length": str(len(meta_bytes))}
                stream = io.BytesIO(meta_bytes)
            else:
                cl = len(payload) if content_length is None else content_length
                resp.headers = {"Content-Length": str(cl)}
                stream = io.BytesIO(payload)
            resp.read.side_effect = lambda n=-1: stream.read(n)
            return resp

        return mock.patch("java_provisioner.urllib.request.urlopen", side_effect=_open)

    def _zip(self, members):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name in members:
                z.writestr(name, "bin")
        return buf.getvalue()

    def test_temurin_install_extracts_and_swaps_in(self):
        self._majors({"temurin-17": 17})
        payload = self._zip(["jdk-17.0.9/bin/javaw.exe", "jdk-17.0.9/bin/java.exe", "jdk-17.0.9/lib/modules"])
        progress = []
        with self._fake_download(payload):
            exe = self.prov.download_and_install_temurin(17, self.mc, on_progress=lambda c, t, s: progress.append(c))
        final_dir = os.path.join(self.mc, "runtime", "temurin-17")
        self.assertTrue(exe.startswith(final_dir))
        self.assertFalse(os.path.exists(final_dir + ".partial"))
        self.assertFalse(any(f.endswith(".tmp") for f in os.listdir(final_dir)))
        self.assertEqual(progress[-1], 100)

    def test_temurin_rejects_bad_sha256_and_incomplete_download(self):
        self._majors({"temurin-17": 17})
        payload = self._zip(["jdk-17/bin/javaw.exe"])
        with self._fake_download(payload, checksum="0" * 64), self.assertRaises(ValueError):
            self.prov.download_and_install_temurin(17, self.mc)
        self.assertFalse(os.path.exists(os.path.join(self.mc, "runtime", "temurin-17")))

        with self._fake_download(payload, content_length=len(payload) + 100), self.assertRaises(IOError):
            self.prov.download_and_install_temurin(17, self.mc)
        self.assertFalse(os.path.exists(os.path.join(self.mc, "runtime", "temurin-17")))

    def test_cancelled_temurin_leaves_no_half_jdk(self):
        self._majors({"temurin-17": 17})
        payload = self._zip(["jdk/bin/javaw.exe"] + [f"jdk/lib/f{i}" for i in range(5)])
        calls = {"n": 0}

        def cancel_during_extract():
            calls["n"] += 1
            return calls["n"] > 3  # download finishes, extraction is cancelled midway
        with self._fake_download(payload), self.assertRaises(Exception):
            self.prov.download_and_install_temurin(17, self.mc, is_cancelled=cancel_during_extract)
        self.assertFalse(os.path.exists(os.path.join(self.mc, "runtime", "temurin-17")))
        self.assertFalse(os.path.exists(os.path.join(self.mc, "runtime", "temurin-17.partial")))
        self.assertIsNone(self.prov.find_portable_temurin(17, self.mc))


class _FakeBackend:
    def __init__(self):
        self.calls = []

    def install_vanilla(self, mc, mc_dir, callback=None):
        callback["setMax"](10)
        for i in range(11):
            callback["setProgress"](i)
        self.calls.append(("vanilla", mc, None, None))

    def _loader(name):
        def install(self, mc, mc_dir, loader_version=None, callback=None, java=None):
            self.calls.append((name, mc, loader_version, java))
            return f"{name}-id"
        return install

    install_fabric = _loader("fabric")
    install_quilt = _loader("quilt")
    install_forge = _loader("forge")
    install_neoforge = _loader("neoforge")
    install_optifine = _loader("optifine")


class JavaDownloadLockTests(unittest.TestCase):
    def test_two_downloads_of_the_same_java_become_one(self):
        prov, installed, results = JavaProvisioner("C:/none"), [], []

        def download(*_):
            time.sleep(0.6)
            installed.append("java.exe")
            return "java.exe"
        with mock.patch.object(prov, "_download_temurin", side_effect=download) as real, \
                mock.patch.object(prov, "find_portable_temurin", side_effect=lambda *_: installed[0] if installed else None):
            threads = [threading.Thread(target=lambda: results.append(prov.download_and_install_temurin(21))) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
        self.assertEqual((results, real.call_count), (["java.exe"] * 2, 1))


class RuntimeProvisionerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mc = self.tmp.name
        self.backend = _FakeBackend()
        self.prov = RuntimeProvisioner(installer_backend=self.backend, mc_dir=self.mc)

    def tearDown(self):
        self.tmp.cleanup()

    def test_is_version_installed_requires_json(self):
        _install_version(self.mc, "1.20.1", with_json=False)
        self.assertFalse(is_version_installed(self.mc, "1.20.1"))
        _install_version(self.mc, "1.20.1")
        self.assertTrue(is_version_installed(self.mc, "1.20.1"))
        self.assertFalse(is_version_installed(self.mc, ""))

    def test_find_installed_loader_matches_exact_mc_version(self):
        for vid in ("fabric-loader-0.16.10-1.21.4", "fabric-loader-0.16.10-1.21",
                    "1.20.1-forge-47.4.0", "neoforge-21.1.77", "neoforge-21.0.167", "1.21.1"):
            _install_version(self.mc, vid)
        _install_version(self.mc, "fabric-loader-0.15.0-1.20.1", with_json=False)  # aborted download
        find = self.prov.find_installed_loader_version
        self.assertEqual(find("1.21", "fabric"), "fabric-loader-0.16.10-1.21")
        self.assertEqual(find("1.21.4", "fabric"), "fabric-loader-0.16.10-1.21.4")
        self.assertIsNone(find("1.20.1", "fabric"))
        self.assertEqual(find("1.20.1", "forge"), "1.20.1-forge-47.4.0")
        self.assertIsNone(find("1.21.1", "forge"))  # neoforge is not forge
        self.assertEqual(find("1.21.1", "neoforge"), "neoforge-21.1.77")
        self.assertEqual(find("1.21", "neoforge"), "neoforge-21.0.167")
        self.assertEqual(find("1.21.1", "vanilla"), "1.21.1")
        self.assertIsNone(find("", "fabric"))

    def test_find_installed_loader_prefers_the_newest_or_the_asked_one(self):
        for vid in ("neoforge-21.1.77", "neoforge-21.1.228", "fabric-loader-0.9.3-1.20.1", "fabric-loader-0.16.10-1.20.1"):
            _install_version(self.mc, vid)
        find = self.prov.find_installed_loader_version
        self.assertEqual(find("1.21.1", "neoforge"), "neoforge-21.1.228")
        self.assertEqual(find("1.20.1", "fabric"), "fabric-loader-0.16.10-1.20.1")
        self.assertEqual(find("1.20.1", "fabric", loader_version="0.9.3"), "fabric-loader-0.9.3-1.20.1")
        self.assertIsNone(find("1.20.1", "fabric", loader_version="0.16.1"))

    def test_resolve_forge_version_id(self):
        _install_version(self.mc, "1.20.1-forge-47.4.0")
        self.assertEqual(resolve_forge_version_id(self.mc, "1.20.1", "47.4.0"), "1.20.1-forge-47.4.0")
        _install_version(self.mc, "1.12.2-forge1.12.2-14.23.5.2860")  # legacy naming
        _install_version(self.mc, "neoforge-20.2.88")
        self.assertEqual(resolve_forge_version_id(self.mc, "1.12.2", "14.23.5.2860"), "1.12.2-forge1.12.2-14.23.5.2860")
        self.assertEqual(resolve_forge_version_id(self.mc, "1.19.2", "43.0.0"), "1.19.2-forge-43.0.0")

    def test_neoforge_versions_for_year_based_minecraft(self):
        import minecraft_launcher_lib.mod_loader as ml
        from minecraft_launcher_lib.mod_loader import _neoforge
        listed = ["0.25w14craftmine.3-beta", "21.1.1", "21.1.2-beta", "26.1.0.5", "26.1.2.7", "26.4.1.0-beta", "26.4.1.1-beta"]
        saved = {n: getattr(_neoforge.Neoforge, n) for n in ("get_minecraft_versions", "get_loader_versions")}
        self.addCleanup(lambda: [setattr(_neoforge.Neoforge, n, f) for n, f in saved.items()])
        runtime_provisioner._patch_neoforge_versions()
        with mock.patch.object(_neoforge, "get_requests_response_cache") as get:
            get.return_value.json.return_value = {"versions": listed}
            neo = ml.get_mod_loader("neoforge")
            for mc, want in {"1.21.1": "21.1.1", "26.1": "26.1.0.5", "26.1.2": "26.1.2.7", "26.4.1": "26.4.1.1-beta"}.items():
                self.assertTrue(neo.is_minecraft_version_supported(mc))
                self.assertEqual(neo.get_latest_loader_version(mc), want)

    def test_install_dispatch_passes_java_and_loader_version(self):
        with mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="C:/java.exe"):
            for loader in ("fabric", "quilt", "forge", "neoforge"):
                out = self.prov.install_client_runtime(RuntimeSpec("1.20.4", loader, loader_version="9.9"))
                self.assertEqual(out, f"{loader}-id")
        self.assertEqual([c[0] for c in self.backend.calls], ["fabric", "quilt", "forge", "neoforge"])
        self.assertTrue(all(c[2] == "9.9" and c[3] == "C:/java.exe" for c in self.backend.calls))

    def test_quilt_installer_never_runs_on_java_8(self):
        with mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="j") as ensure:
            for loader, mc in (("quilt", "1.16.5"), ("quilt", "1.21.1"), ("fabric", "1.16.5")):
                self.prov.install_client_runtime(RuntimeSpec(mc, loader))
        self.assertEqual([c.args[0] for c in ensure.call_args_list], ["1.20.1", "1.21.1", "1.16.5"])
        self.assertEqual(self.backend.calls[0][1], "1.16.5")

    def test_vanilla_and_unknown_loader_install_vanilla_with_forward_only_progress(self):
        progress = []
        out = self.prov.install_client_runtime(RuntimeSpec("1.21.1", "vanilla"),
                                               on_progress=lambda c, t, s: progress.append(c) if t else None)
        self.assertEqual(out, "1.21.1")
        self.assertEqual(progress, sorted(progress))
        self.assertLess(progress[-1], 100)
        self.assertEqual(self.prov.install_client_runtime(RuntimeSpec("1.21.1", "rift")), "1.21.1")

    def test_cancel_stops_install(self):
        with self.assertRaises(Exception):
            self.prov.install_client_runtime(RuntimeSpec("1.21.1"), is_cancelled=lambda: True)
        self.assertEqual(self.backend.calls, [])

    def test_find_system_java_strict_rejects_16_for_17(self):
        exe16 = os.path.join(self.mc, "jdk16", "bin", "java.exe")
        _touch(exe16)
        with mock.patch("java_provisioner.get_java_major_version", return_value=16), \
             mock.patch("java_provisioner.shutil.which", return_value=None), \
             mock.patch.dict(os.environ, {"JAVA_HOME": os.path.join(self.mc, "jdk16")}), \
             mock.patch("java_provisioner.glob.glob", return_value=[]):
            self.assertIsNone(JavaProvisioner().find_system_compatible_java(17))
            self.assertEqual(JavaProvisioner().find_system_compatible_java(16), exe16)

    def test_jvm_component_fallback(self):
        with mock.patch("minecraft_launcher_lib.runtime.get_version_runtime_information", side_effect=OSError):
            self.assertEqual(runtime_provisioner.get_required_jvm_info("1.17.1", self.mc), ("java-runtime-alpha", 16))
            self.assertEqual(runtime_provisioner.get_required_jvm_info("1.20.1", self.mc), ("java-runtime-gamma", 17))
            self.assertEqual(runtime_provisioner.get_required_jvm_info("1.21.1", self.mc), ("java-runtime-delta", 21))
            self.assertEqual(runtime_provisioner.get_required_jvm_info("1.12.2", self.mc), ("jre-legacy", 8))

    def test_quilt_without_version_returns_real_installed_id(self):
        from runtime_provisioner import DefaultClientInstallerBackend
        with mock.patch("minecraft_launcher_lib.quilt.get_latest_loader_version", return_value="0.26.4"), \
             mock.patch("minecraft_launcher_lib.quilt.install_quilt") as inst, \
             mock.patch("runtime_provisioner.ensure_safe_natives_extraction"):
            vid = DefaultClientInstallerBackend().install_quilt("1.20.1", self.mc)
        self.assertEqual(vid, "quilt-loader-0.26.4-1.20.1")
        self.assertEqual(inst.call_args.kwargs["loader_version"], "0.26.4")

    def test_detect_client_runtime(self):
        detect = RuntimeProvisioner.detect_client_runtime
        self.assertEqual(detect({"version": "1.21.1", "loader": "Fabric"}), RuntimeSpec("1.21.1", "fabric"))
        self.assertEqual(detect({"version": "neoforge-21.1.77"}), RuntimeSpec("1.21.1", "neoforge"))
        self.assertEqual(detect(None), RuntimeSpec("1.20.1", "vanilla"))
        prof = os.path.join(self.mc, "prof")
        for name in ("a-forge.jar", "b-forge.jar", "c-fabric.jar"):
            _touch(os.path.join(prof, "mods", name))
        self.assertEqual(detect({"version": "1.20.1", "path": prof}).loader, "forge")

    def test_guess_mc_version_from_mods(self):
        mods = os.path.join(self.mc, "mods")
        for name in ("create-1.20.1-6.0.jar", "jei-1.20.1-15.jar", "ftb-1.20.1.jar", "other.jar"):
            _touch(os.path.join(mods, name))
        self.assertEqual(RuntimeProvisioner.guess_mc_version_from_mods(mods), "1.20.1")
        self.assertIsNone(RuntimeProvisioner.guess_mc_version_from_mods(os.path.join(self.mc, "none")))
        new = os.path.join(self.mc, "mods26")  # the mods' own versions look like Minecraft ones too
        for name in ("jei-26.1-1.10.2.jar", "sodium-mc26.1-1.9.0.jar", "fabric-api-0.150.0+26.1.jar"):
            _touch(os.path.join(new, name))
        self.assertEqual(RuntimeProvisioner.guess_mc_version_from_mods(new), "26.1")


if __name__ == "__main__":
    unittest.main()


class NeoForgeServerVersionTests(unittest.TestCase):
    def test_installer_matches_the_minecraft_version(self):
        listing = b'{"versions": ["21.1.9", "21.1.200", "21.10.1", "26.1.2.7", "26.4.0.33-beta", "26.4.0.34-beta", "26.4.1.5-beta"]}'
        for mc, neo in (("1.21.1", "21.1.200"), ("26.1.2", "26.1.2.7"), ("26.4", "26.4.0.34-beta"), ("26.4.1", "26.4.1.5-beta")):
            with tempfile.TemporaryDirectory() as d, \
                    mock.patch("mod_manager._RETRY_WAITS", (0, 0)), \
                    mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: io.BytesIO(listing)), \
                    mock.patch.object(runtime_provisioner.requests, "get", side_effect=OSError("stop"), create=True) as get:
                with self.assertRaises(OSError):
                    RuntimeProvisioner().provision_server_runtime("NeoForge (Mod)", mc, os.path.join(d, "server.jar"))
                self.assertIn(f"/neoforge-{neo}-installer.jar", get.call_args[0][0])


class ForgeServerUpgradeTests(unittest.TestCase):
    def _installer_url(self, **kw):
        promos = b'{"promos": {"1.18.2-recommended": "40.3.0", "1.18.2-latest": "40.3.12"}}'
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("mod_manager._RETRY_WAITS", (0, 0)), \
                mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: io.BytesIO(promos)), \
                mock.patch.object(runtime_provisioner.requests, "get", side_effect=OSError("stop"), create=True) as get:
            with self.assertRaises(Exception):
                RuntimeProvisioner().provision_server_runtime("Forge (Mod)", "1.18.2", os.path.join(d, "server.jar"), **kw)
            return get.call_args[0][0] if get.called else None

    def test_upgrade_takes_latest_and_never_installs_a_build_the_mods_reject(self):
        self.assertIn("1.18.2-40.3.0-installer", self._installer_url())  # a new server stays on the stable build
        self.assertIn("1.18.2-40.3.12-installer", self._installer_url(accept_loader=lambda v: v == "40.3.12"))
        self.assertIsNone(self._installer_url(accept_loader=lambda v: False))

    def test_a_server_made_from_a_profile_gets_the_profiles_own_build(self):
        self.assertIn("1.18.2-40.2.1-installer", self._installer_url(loader_version="40.2.1"))
        build = RuntimeProvisioner.loader_build
        for old_id in ("Forge 10.13.4.1614-1.7.10", "1.7.10-Forge10.13.4.1614-1.7.10"):  # as Forge's own installer names it
            self.assertEqual(build("Forge (Mod)", "1.7.10", old_id), "10.13.4.1614")
            self.assertIsNone(build("Forge (Mod)", "1.7.2", old_id))
        known = ["1.7.10-10.13.4.1614-1.7.10", "1.7.10-10.13.2.1291"]
        with mock.patch("minecraft_launcher_lib.forge.list_forge_versions", return_value=known):
            self.assertEqual(runtime_provisioner.forge_file_version("1.7.10", "10.13.4.1614"), known[0])
            self.assertEqual(runtime_provisioner.forge_file_version("1.7.10", "10.13.2.1291"), known[1])
        for software, mc, engine, want in (
                ("Forge (Mod)", "1.20.1", "1.20.1-forge-47.4.10", "47.4.10"),
                ("NeoForge (Mod)", "26.4", "neoforge-26.4.0.34-beta", "26.4.0.34-beta"),
                ("Fabric (Mod)", "1.21.1", "fabric-loader-0.16.10-1.21.1", "0.16.10"),
                ("quilt", "1.20.1", "quilt-loader-0.31.0-beta.9-1.20.1", "0.31.0-beta.9"),
                ("Forge (Mod)", "1.20.4", "1.20.1-forge-47.4.10", None),  # the server is for another Minecraft version
                ("NeoForge (Mod)", "1.21.4", "neoforge-21.1.228", None),
                ("Forge (Mod)", "1.21.1", "neoforge-21.1.228", None),
                ("Fabric (Mod)", "1.21.1", "quilt-loader-0.26.0-1.21.1", None),
                ("Purpur (Plugin)", "1.20.1", "1.20.1-forge-47.4.10", None),
                ("Forge (Mod)", "1.20.1", None, None)):
            self.assertEqual(build(software, mc, engine), want, (software, mc, engine))

    def _install(self, mc, forge, *creates, before=(), code=0):
        """File names in the server folder after an install whose Forge installer writes `creates`."""
        promos = ('{"promos": {"%s-latest": "%s"}}' % (mc, forge)).encode()

        def installer(cmd, cwd, **_):
            for name in creates:
                _touch(os.path.join(cwd, name))
            return mock.Mock(stdout=io.StringIO(""), returncode=code)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("urllib.request.urlopen", side_effect=[io.BytesIO(promos)]), \
                mock.patch.object(runtime_provisioner.requests, "get", return_value=mock.MagicMock(headers={}), create=True), \
                mock.patch("runtime_provisioner.save_response"), \
                mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="java"), \
                mock.patch("runtime_provisioner.subprocess.Popen", side_effect=installer):
            for name in before:
                _touch(os.path.join(d, name))
            with self.assertRaises(Exception) if code else contextlib.nullcontext():
                RuntimeProvisioner().provision_server_runtime("Forge (Mod)", mc, os.path.join(d, "server.jar"))
            return sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n)))

    LIBS_FAILED = "These libraries failed to download. Try again.\norg.ow2.asm:asm:9.9.1\nThere was an error during installation\n"

    def _flaky_install(self, runs, download=(None,), cancel_after=None):
        """(installer runs, downloads, error, log) when the installer ends as `runs` says and the jar download raises `download`."""
        logs, started = [], []

        def installer(cmd, cwd, **_):
            output, code = runs[len(started)]
            started.append(1)
            return mock.Mock(stdout=io.StringIO(output), returncode=code)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("mod_manager._RETRY_WAITS", (0, 0)), \
                mock.patch.object(runtime_provisioner.requests, "get", create=True,
                                  side_effect=[e or mock.MagicMock(headers={}) for e in download]) as get, \
                mock.patch("runtime_provisioner.save_response"), \
                mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="java"), \
                mock.patch("runtime_provisioner.subprocess.Popen", side_effect=installer):
            error = None
            try:
                RuntimeProvisioner().provision_server_runtime(
                    "Forge (Mod)", "1.20.1", os.path.join(d, "server.jar"), on_log=logs.append, loader_version="47.4.10",
                    is_cancelled=lambda: cancel_after is not None and any(cancel_after in line for line in logs))
            except Exception as e:
                error = str(e)
            return len(started), get.call_count, error, "\n".join(logs)

    def test_a_library_that_did_not_download_is_tried_again(self):
        runs, _, error, log = self._flaky_install([(self.LIBS_FAILED, 1), ("ok", 0)])
        self.assertEqual((runs, error), (2, None))
        neoforge = "java.net.SocketException: Unexpected end of file from server\nA problem installing was detected, install cannot continue\n"
        self.assertEqual(self._flaky_install([(neoforge, 1), ("ok", 0)])[0], 2)
        self.assertIn("yeniden deneniyor", log)
        runs, _, error, _ = self._flaky_install([(self.LIBS_FAILED, 1)] * 3)
        self.assertEqual(runs, 3)
        self.assertIn("indirilemedi", error)  # says it is the download, not the server

    def test_an_installer_error_that_is_no_download_is_not_repeated(self):
        self.assertEqual(self._flaky_install([("Processor failed, invalid outputs:", 1)])[0], 1)

    def test_a_skipped_mirror_is_not_blamed_for_another_error(self):
        output = "Failed to establish connection to https://files.minecraftforge.net/mirrors-2.0.json\n  Processor failed, invalid outputs:\n"
        runs, _, error, _ = self._flaky_install([(output, 1)] * 3)
        self.assertEqual(runs, 1)
        self.assertNotIn("indirilemedi", error)

    def test_half_a_version_list_is_asked_for_again(self):
        cut = mock.MagicMock()
        cut.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b"{")
        good = b'{"promos": {"1.20.1-recommended": "47.4.10"}}'
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("mod_manager._RETRY_WAITS", (0, 0)), \
                mock.patch("urllib.request.urlopen", side_effect=[cut, io.BytesIO(b"<html>busy</html>"), io.BytesIO(good)]), \
                mock.patch.object(runtime_provisioner.requests, "get", side_effect=FileNotFoundError("stop"), create=True) as get:
            with self.assertRaises(FileNotFoundError):
                RuntimeProvisioner().provision_server_runtime("Forge (Mod)", "1.20.1", os.path.join(d, "server.jar"))
        self.assertIn("47.4.10", get.call_args[0][0])

    def test_stop_ends_the_retries(self):
        runs, _, error, _ = self._flaky_install([(self.LIBS_FAILED, 1)] * 3, cancel_after="yeniden deneniyor")
        self.assertEqual(runs, 1)
        self.assertIn("iptal", error)

    def test_the_installer_download_is_tried_again_unless_the_file_does_not_exist(self):
        self.assertEqual(self._flaky_install([("ok", 0)], download=(OSError("timed out"), None))[:3], (1, 2, None))
        missing = OSError("404")
        missing.response = mock.Mock(status_code=404)
        self.assertEqual(self._flaky_install([], download=(missing,))[1], 1)

    def test_new_engine_gets_no_playit_mod_and_drops_the_launchers_old_one(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("playit-purpur.jar", "own-playit-addon.jar"):
                _touch(os.path.join(d, "plugins", name))
            with mock.patch.object(runtime_provisioner.requests, "get", return_value=mock.MagicMock(headers={}), create=True) as get, \
                    mock.patch("runtime_provisioner.save_response", side_effect=lambda r, dest, *_: _touch(dest)):
                RuntimeProvisioner().provision_server_runtime("Purpur (Plugin)", "1.21.1", os.path.join(d, "server.jar"))
            get.assert_called_once()  # the engine only
            self.assertEqual(os.listdir(os.path.join(d, "plugins")), ["own-playit-addon.jar"])

    def test_fabric_build_with_log4shell_is_replaced_by_the_newest(self):
        listing = mock.MagicMock()
        listing.__enter__.return_value.read.return_value = b'[{"version": "0.99.0", "stable": false}, {"version": "0.98.0", "stable": true}]'
        for pinned, used in (("0.11.6", "0.98.0"), ("0.12.11", "0.98.0"), ("0.12.12", "0.12.12"), ("0.16.10", "0.16.10")):
            with tempfile.TemporaryDirectory() as d, \
                    mock.patch("runtime_provisioner.urllib.request.urlopen", return_value=listing), \
                    mock.patch.object(runtime_provisioner.requests, "get", return_value=mock.MagicMock(headers={}), create=True) as get, \
                    mock.patch("runtime_provisioner.save_response", side_effect=lambda r, dest, *_: _touch(dest)):
                RuntimeProvisioner().provision_server_runtime("Fabric (Mod)", "1.16.5", os.path.join(d, "server.jar"), loader_version=pinned)
            self.assertIn(f"/loader/1.16.5/{used}/", get.call_args[0][0], pinned)

    def test_jar_that_run_bat_calls_keeps_its_name(self):
        shim = "forge-1.20.4-49.2.13-shim.jar"
        self.assertEqual(self._install("1.20.4", "49.2.13", "run.bat", shim), [shim, "run.bat"])
        self.assertEqual(self._install("1.16.5", "36.2.42", "forge-1.16.5-36.2.42.jar"), ["server.jar"])  # no run.bat

    def test_a_silent_server_installer_is_cancelled_at_once(self):
        import subprocess
        real, begun = subprocess.Popen, []

        def installer(cmd, **kw):
            if cmd[0] == "taskkill":
                return real(cmd, **kw)
            begun.append(time.monotonic())
            return real([sys.executable, "-c", "import time; time.sleep(30)"], **kw)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(runtime_provisioner.requests, "get", return_value=mock.MagicMock(headers={}), create=True), \
                mock.patch("runtime_provisioner.save_response"), \
                mock.patch.object(RuntimeProvisioner, "ensure_java_runtime", return_value="java"), \
                mock.patch("runtime_provisioner.subprocess.Popen", side_effect=installer), \
                self.assertRaisesRegex(Exception, "iptal"):
            RuntimeProvisioner().provision_server_runtime(
                "Forge (Mod)", "1.20.1", os.path.join(d, "server.jar"), loader_version="47.4.10",
                is_cancelled=lambda: bool(begun) and time.monotonic() > begun[0] + 0.5)
        self.assertLess(time.monotonic() - begun[0], 5)

    def test_a_forge_jar_that_cannot_be_renamed_is_not_a_finished_install(self):
        with mock.patch("runtime_provisioner.replace_file", side_effect=PermissionError("locked")), \
                self.assertRaises(PermissionError):
            self._install("1.16.5", "36.2.42", "forge-1.16.5-36.2.42.jar")

    def test_switching_to_old_forge_drops_the_new_ones_run_bat(self):
        old = ("run.bat", "run.sh", "forge-1.20.4-49.2.13-shim.jar")
        jar = "forge-1.7.10-10.13.4.1614.jar"  # sorts after the shim
        self.assertEqual(self._install("1.7.10", "10.13.4.1614", jar, before=old),
                         ["forge-1.20.4-49.2.13-shim.jar", "run.bat.old", "run.sh.old", "server.jar"])
        self.assertEqual(self._install("1.7.10", "10.13.4.1614", before=old, code=1), sorted(old))  # failed: still starts

    def test_broken_mojang_java_is_not_used(self):
        import minecraft_launcher_lib.runtime as rt
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "java.exe")
            _touch(exe)
            for major, want in ((None, "system"), (17, exe)):
                with mock.patch.object(rt, "get_executable_path", return_value=exe), \
                        mock.patch("java_provisioner.get_java_major_version", return_value=major), \
                        mock.patch.object(runtime_provisioner.DEFAULT_JAVA_PROVISIONER, "find_portable_temurin", return_value=None), \
                        mock.patch.object(runtime_provisioner.DEFAULT_JAVA_PROVISIONER, "find_system_compatible_java", return_value="system"):
                    self.assertEqual(RuntimeProvisioner(mc_dir=d).ensure_java_runtime("1.20.1", d), want)

    @unittest.skipUnless(os.name == "nt", "chmod is needed elsewhere")
    def test_java_download_does_not_run_chmod_on_windows(self):
        # With Git's Unix tools on PATH each call opened a terminal window
        import subprocess
        import minecraft_launcher_lib.runtime as rt
        comp, plat = "java-runtime-gamma", rt._get_jvm_platform_string()
        exe = {"type": "file", "executable": True, "downloads": {"raw": {"url": "u", "sha1": "s"}}}
        reply = mock.Mock(json=mock.Mock(side_effect=lambda: {  # one body serves both manifests
            plat: {comp: [{"manifest": {"url": "u"}, "version": {"name": "17"}}]}, "files": {"bin/java.exe": exe}}))
        java = runtime_provisioner.DEFAULT_JAVA_PROVISIONER

        def play(d):
            RuntimeProvisioner(mc_dir=d).ensure_java_runtime("1.20.1", d)

        def install(d):
            with mock.patch("minecraft_launcher_lib.install.install_minecraft_version",
                            side_effect=lambda version, mc, callback=None: rt.install_jvm_runtime(comp, mc)):
                runtime_provisioner.DefaultClientInstallerBackend().install_vanilla("1.20.1", d)

        for start in (play, install):
            with self.subTest(start.__name__), tempfile.TemporaryDirectory() as d, \
                    mock.patch.object(rt, "subprocess", subprocess), \
                    mock.patch.object(runtime_provisioner, "_NATIVES_PATCHED", False), \
                    mock.patch.dict(os.environ, {"APPDATA": d}), \
                    mock.patch.object(rt.requests, "get", return_value=reply), \
                    mock.patch.object(rt, "download_file", side_effect=lambda url, path, **kw: _touch(path)), \
                    mock.patch("runtime_provisioner.get_required_jvm_info", return_value=(comp, 17)), \
                    mock.patch.object(java, "find_portable_temurin", return_value=None), \
                    mock.patch.object(java, "find_system_compatible_java", return_value=None), \
                    mock.patch("subprocess.run") as run:
                start(d)
                self.assertTrue(os.path.isfile(os.path.join(d, "runtime", comp, plat, comp, "bin", "java.exe")))
                run.assert_not_called()


class ServerRuntimeDetectionTests(unittest.TestCase):
    """Forge/NeoForge installers leave run.bat + libraries/, no versioned server jar; the game version
    must come from libraries/ or the server is started with the 1.20.1 fallback's Java 17 and crashes
    with 'Unsupported major.minor version 65.0'."""

    def _server(self, *lib_dirs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for parts in lib_dirs:
            os.makedirs(os.path.join(tmp.name, "libraries", *parts))
        open(os.path.join(tmp.name, "run.bat"), "w").close()
        return tmp.name

    def test_neoforge_server_reads_version_from_minecraft_server_library(self):
        d = self._server(("net", "neoforged", "neoforge", "21.1.268"),
                         ("net", "neoforged", "neoform", "1.21.1-20240808.144430"),
                         ("net", "minecraft", "server", "1.21.1"),
                         ("net", "minecraft", "server", "1.21.1-20240808.144430"))
        spec = RuntimeProvisioner.detect_server_runtime(d)
        self.assertEqual((spec.mc_version, spec.loader), ("1.21.1", "neoforge"))
        self.assertEqual(JavaProvisioner().get_required_java_version(spec.mc_version), 21)
        import join_pack
        self.assertEqual(join_pack.detect_pack_runtime(d), ("1.21.1", "neoforge", "21.1.268"))

    def test_forge_server_reads_version_from_forge_folder(self):
        d = self._server(("net", "minecraftforge", "forge", "1.20.4-49.0.30"))
        spec = RuntimeProvisioner.detect_server_runtime(d)
        self.assertEqual((spec.mc_version, spec.loader), ("1.20.4", "forge"))

    def test_jar_based_servers_read_version_inside_server_jar(self):
        # Purpur/Paper (paperclip) and the Fabric launcher are just "server.jar"; the 1.20.1 fallback gave 1.21.x Java 17
        for entry, data, want in (
                ("META-INF/versions.list", "abc123\t1.21.4\t1.21.4/purpur-1.21.4.jar\n", "1.21.4"),
                ("install.properties", "fabric-loader-version=0.16.9\ngame-version=1.21.1\n", "1.21.1"),
                ("version.json", '{"id": "1.20.6", "name": "1.20.6"}', "1.20.6")):
            d = self._server()
            with zipfile.ZipFile(os.path.join(d, "server.jar"), "w") as z:
                z.writestr(entry, data)
            os.remove(os.path.join(d, "run.bat"))
            self.assertEqual(RuntimeProvisioner.detect_server_runtime(d).mc_version, want, entry)

    def test_switched_from_forge_to_purpur_uses_server_jar_not_old_libraries(self):
        # Live: Forge 1.20.1 -> Purpur 1.21.4 kept libraries/net/minecraft/server/1.20.1 and got Java 17
        d = self._server(("net", "minecraft", "server", "1.20.1"), ("net", "minecraftforge", "forge", "1.20.1-47.4.0"))
        os.replace(os.path.join(d, "run.bat"), os.path.join(d, "run.bat.old"))
        with zipfile.ZipFile(os.path.join(d, "server.jar"), "w") as z:
            z.writestr("META-INF/versions.list", "abc\t1.21.4\t1.21.4/purpur-1.21.4.jar\n")
        spec = RuntimeProvisioner.detect_server_runtime(d)
        self.assertEqual((spec.mc_version, spec.loader), ("1.21.4", "purpur"))  # loader drives the Modrinth filter

    def test_switched_to_old_forge_reads_the_jar_manifest(self):
        # Live: Forge 1.20.1 -> 1.16.5 took 1.20.1 from the old libraries/, got Java 17 and crashed
        for mc, main, rest, forge in (
                ("1.16.5", "net.minecraftforge.server.ServerMain", "libraries/net/minecraft/server/1.16.5-2021\r\n 0115.111550/x.jar"
                 "\r\nServerLaunchArgs: --fml.forgeVersion 36.2.34 --x", "36.2.34"),
                ("1.12.2", "net.minecraftforge.fml.relauncher.ServerLaunchWrapper", "a.jar minecraft_ser\r\n ver.1.12.2.jar", None),
                ("1.7.10", "cpw.mods.fml.relauncher.ServerLaunchWrapper", "minecraft_server.1.7.10.jar", None)):
            d = self._server(("net", "minecraft", "server", "1.20.1"), ("net", "minecraftforge", "forge", "1.20.1-47.4.0"))
            os.remove(os.path.join(d, "run.bat"))
            with zipfile.ZipFile(os.path.join(d, "server.jar"), "w") as z:
                z.writestr("META-INF/MANIFEST.MF", f"Manifest-Version: 1.0\r\nMain-Class: {main}\r\nClass-Path: {rest}\r\n")
            spec = RuntimeProvisioner.active_server_engine(d)
            self.assertEqual((spec.mc_version, spec.loader, spec.loader_version), (mc, "forge", forge))
            self.assertEqual(RuntimeProvisioner.detect_server_runtime(d).mc_version, mc)

    def test_minecraft_server_library_folder_names_are_compared_as_versions(self):
        d = self._server(("net", "minecraft", "server", "1.21.9"), ("net", "minecraft", "server", "1.21.10"))
        self.assertEqual(RuntimeProvisioner.detect_server_runtime(d).mc_version, "1.21.10")  # not the string max
        d = self._server(("net", "minecraft", "server", "1.20.4-20231207.154220"))
        self.assertEqual(RuntimeProvisioner.detect_server_runtime(d).mc_version, "1.20.4")
