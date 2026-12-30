import contextlib
import io
import os
import tempfile
import threading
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
                    mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: io.BytesIO(listing)), \
                    mock.patch.object(runtime_provisioner.requests, "get", side_effect=OSError("stop"), create=True) as get:
                with self.assertRaises(OSError):
                    RuntimeProvisioner().provision_server_runtime("NeoForge (Mod)", mc, os.path.join(d, "server.jar"))
                self.assertIn(f"/neoforge-{neo}-installer.jar", get.call_args[0][0])


class ForgeServerUpgradeTests(unittest.TestCase):
    def _installer_url(self, **kw):
        promos = b'{"promos": {"1.18.2-recommended": "40.3.0", "1.18.2-latest": "40.3.12"}}'
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: io.BytesIO(promos)), \
                mock.patch.object(runtime_provisioner.requests, "get", side_effect=OSError("stop"), create=True) as get:
            with self.assertRaises(Exception):
                RuntimeProvisioner().provision_server_runtime("Forge (Mod)", "1.18.2", os.path.join(d, "server.jar"), **kw)
            return get.call_args[0][0] if get.called else None

    def test_upgrade_takes_latest_and_never_installs_a_build_the_mods_reject(self):
        self.assertIn("1.18.2-40.3.0-installer", self._installer_url())  # a new server stays on the stable build
        self.assertIn("1.18.2-40.3.12-installer", self._installer_url(accept_loader=lambda v: v == "40.3.12"))
        self.assertIsNone(self._installer_url(accept_loader=lambda v: False))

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

    def test_new_engine_gets_no_playit_mod_and_drops_the_launchers_old_one(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("playit-purpur.jar", "own-playit-addon.jar"):
                _touch(os.path.join(d, "plugins", name))
            with mock.patch.object(runtime_provisioner.requests, "get", return_value=mock.MagicMock(headers={}), create=True) as get, \
                    mock.patch("runtime_provisioner.save_response", side_effect=lambda r, dest, *_: _touch(dest)):
                RuntimeProvisioner().provision_server_runtime("Purpur (Plugin)", "1.21.1", os.path.join(d, "server.jar"))
            get.assert_called_once()  # the engine only
            self.assertEqual(os.listdir(os.path.join(d, "plugins")), ["own-playit-addon.jar"])

    def test_jar_that_run_bat_calls_keeps_its_name(self):
        shim = "forge-1.20.4-49.2.13-shim.jar"
        self.assertEqual(self._install("1.20.4", "49.2.13", "run.bat", shim), [shim, "run.bat"])
        self.assertEqual(self._install("1.16.5", "36.2.42", "forge-1.16.5-36.2.42.jar"), ["server.jar"])  # no run.bat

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
