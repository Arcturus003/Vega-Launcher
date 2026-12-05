import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from runtime_provisioner import (
    DefaultClientInstallerBackend,
    RuntimeInstallThread,
    RuntimeProvisioner,
    RuntimeSpec,
)
import shutil
from PySide6.QtWidgets import QApplication
import re


class FakeClientInstallerBackend:
    """Mock backend satisfying the installer seam for testing."""
    def __init__(self):
        self.calls = []
        self.received_java = {}

    def install_vanilla(self, version_id, mc_dir, callback=None):
        self.calls.append(("vanilla", version_id, mc_dir))
        if callback and "setProgress" in callback:
            if "setMax" in callback:
                callback["setMax"](100)
            callback["setProgress"](50)
            callback["setProgress"](100)

    def install_fabric(self, mc_version, mc_dir, loader_version=None, callback=None, java=None):
        self.calls.append(("fabric", mc_version, mc_dir, loader_version))
        self.received_java["fabric"] = java
        return f"fabric-loader-{loader_version or '0.15.7'}-{mc_version}"

    def install_quilt(self, mc_version, mc_dir, loader_version=None, callback=None, java=None):
        self.calls.append(("quilt", mc_version, mc_dir, loader_version))
        self.received_java["quilt"] = java
        return f"quilt-loader-{loader_version or '0.25.0'}-{mc_version}"

    def install_forge(self, mc_version, mc_dir, forge_version=None, callback=None, java=None):
        self.calls.append(("forge", mc_version, mc_dir, forge_version))
        self.received_java["forge"] = java
        return f"{mc_version}-forge-{forge_version or '47.2.0'}"

    def install_neoforge(self, mc_version, mc_dir, loader_version=None, callback=None, java=None):
        self.calls.append(("neoforge", mc_version, mc_dir, loader_version))
        self.received_java["neoforge"] = java
        return f"neoforge-{loader_version or '20.4.80'}-{mc_version}"


class TestRuntimeProvisionerModule(unittest.TestCase):
    def test_runtime_spec_properties(self):
        spec = RuntimeSpec(mc_version="1.20.1", loader=" Fabric ", loader_version="0.15.7")
        self.assertEqual(spec.mc_version, "1.20.1")
        self.assertEqual(spec.loader, " Fabric ")
        self.assertEqual(spec.normalized_loader, "fabric")
        self.assertEqual(spec.loader_version, "0.15.7")
        self.assertFalse(spec.is_server)

    def test_extract_base_version(self):
        self.assertEqual(RuntimeProvisioner.extract_base_version("1.20.1"), "1.20.1")
        self.assertEqual(RuntimeProvisioner.extract_base_version("fabric-loader-0.15.7-1.20.1"), "1.20.1")
        self.assertEqual(RuntimeProvisioner.extract_base_version("1.19.4-forge-45.1.0"), "1.19.4")
        self.assertEqual(RuntimeProvisioner.extract_base_version("1.16.5"), "1.16.5")
        self.assertEqual(RuntimeProvisioner.extract_base_version(None), "1.20.1")
        self.assertIsNone(RuntimeProvisioner.extract_base_version(None, default=None))
        self.assertIsNone(RuntimeProvisioner.extract_base_version("no_version_here", default=None))

    def test_detect_client_runtime_explicit(self):
        spec = RuntimeProvisioner.detect_client_runtime({"loader": "fabric", "version": "1.20.1"})
        self.assertEqual(spec.loader, "fabric")
        self.assertEqual(spec.mc_version, "1.20.1")

        spec_neo = RuntimeProvisioner.detect_client_runtime({"loader": "neoforge", "game_version": "1.20.4"})
        self.assertEqual(spec_neo.loader, "neoforge")
        self.assertEqual(spec_neo.mc_version, "1.20.4")

    def test_detect_client_runtime_inferred(self):
        self.assertEqual(
            RuntimeProvisioner.detect_client_runtime({"version": "fabric-loader-0.15.7-1.20.1"}).loader,
            "fabric"
        )
        self.assertEqual(
            RuntimeProvisioner.detect_client_runtime({"version": "quilt-loader-1.20.1"}).loader,
            "quilt"
        )
        self.assertEqual(
            RuntimeProvisioner.detect_client_runtime({"version": "1.20.1-forge-47.2.0"}).loader,
            "forge"
        )
        self.assertEqual(
            RuntimeProvisioner.detect_client_runtime({"version": "1.20.4-neoforge-20.4.80"}).loader,
            "neoforge"
        )
        self.assertEqual(
            RuntimeProvisioner.detect_client_runtime({"version": "1.20.1"}).loader,
            "vanilla"
        )
        self.assertEqual(
            RuntimeProvisioner.detect_client_runtime({}).loader,
            "vanilla"
        )
        self.assertEqual(
            RuntimeProvisioner.detect_client_runtime(None).loader,
            "vanilla"
        )

    def test_detect_client_runtime_mods_voting(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            mods_dir = os.path.join(temp_dir, "mods")
            os.makedirs(mods_dir, exist_ok=True)
            with open(os.path.join(mods_dir, "sodium-fabric-1.20.1.jar"), "w") as f:
                f.write("jar")
            with open(os.path.join(mods_dir, "iris-fabric-1.20.1.jar"), "w") as f:
                f.write("jar")
            with open(os.path.join(mods_dir, "jei-forge-1.20.1.jar"), "w") as f:
                f.write("jar")

            spec = RuntimeProvisioner.detect_client_runtime({"version": "1.20.1", "path": temp_dir})
            self.assertEqual(spec.loader, "fabric")

    def test_detect_server_runtime(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            # Purpur jar
            with open(os.path.join(temp_dir, "purpur-1.20.1-2100.jar"), "w") as f:
                f.write("jar")
            spec = RuntimeProvisioner.detect_server_runtime(temp_dir)
            self.assertEqual(spec.loader, "purpur")
            self.assertEqual(spec.mc_version, "1.20.1")
            self.assertTrue(spec.is_server)

        with tempfile.TemporaryDirectory() as temp_dir:
            # Libraries detection for Forge
            forge_lib = os.path.join(temp_dir, "libraries", "net", "minecraftforge")
            os.makedirs(forge_lib, exist_ok=True)
            spec = RuntimeProvisioner.detect_server_runtime(temp_dir)
            self.assertEqual(spec.loader, "forge")
            self.assertTrue(spec.is_server)

        # Nonexistent dir
        spec_empty = RuntimeProvisioner.detect_server_runtime("/nonexistent/dir")
        self.assertEqual(spec_empty.loader, "purpur")
        self.assertEqual(spec_empty.mc_version, "1.20.1")

    def test_install_client_runtime_all_loaders(self):
        backend = FakeClientInstallerBackend()
        provisioner = RuntimeProvisioner(installer_backend=backend, mc_dir="/mock/minecraft")

        progress_calls = []
        def _on_prog(cur, tot, msg):
            progress_calls.append((cur, tot, msg))

        # Vanilla
        res_v = provisioner.install_client_runtime(
            RuntimeSpec(mc_version="1.20.1", loader="vanilla"),
            on_progress=_on_prog,
        )
        self.assertEqual(res_v, "1.20.1")
        self.assertEqual(backend.calls[-1], ("vanilla", "1.20.1", "/mock/minecraft"))

        # Fabric
        res_fab = provisioner.install_client_runtime(
            RuntimeSpec(mc_version="1.20.1", loader="fabric", loader_version="0.15.7"),
            on_progress=_on_prog,
        )
        self.assertEqual(res_fab, "fabric-loader-0.15.7-1.20.1")
        self.assertEqual(backend.calls[-1], ("fabric", "1.20.1", "/mock/minecraft", "0.15.7"))

        # Quilt
        res_q = provisioner.install_client_runtime(
            RuntimeSpec(mc_version="1.20.1", loader="quilt", loader_version="0.25.0"),
            on_progress=_on_prog,
        )
        self.assertEqual(res_q, "quilt-loader-0.25.0-1.20.1")
        self.assertEqual(backend.calls[-1], ("quilt", "1.20.1", "/mock/minecraft", "0.25.0"))

        # Forge
        res_fg = provisioner.install_client_runtime(
            RuntimeSpec(mc_version="1.20.1", loader="forge", loader_version="47.2.0"),
            on_progress=_on_prog,
        )
        self.assertEqual(res_fg, "1.20.1-forge-47.2.0")
        self.assertEqual(backend.calls[-1], ("forge", "1.20.1", "/mock/minecraft", "47.2.0"))

        # NeoForge
        res_neo = provisioner.install_client_runtime(
            RuntimeSpec(mc_version="1.20.4", loader="neoforge", loader_version="20.4.80"),
            on_progress=_on_prog,
        )
        self.assertEqual(res_neo, "neoforge-20.4.80-1.20.4")
        self.assertEqual(backend.calls[-1], ("neoforge", "1.20.4", "/mock/minecraft", "20.4.80"))

        # Verify progress messages were received
        self.assertTrue(len(progress_calls) > 0)

    def test_install_client_runtime_cancellation(self):
        backend = FakeClientInstallerBackend()
        provisioner = RuntimeProvisioner(installer_backend=backend, mc_dir="/mock/minecraft")

        with self.assertRaises(Exception) as ctx:
            provisioner.install_client_runtime(
                RuntimeSpec(mc_version="1.20.1", loader="vanilla"),
                is_cancelled=lambda: True,
            )
        self.assertIn("iptal edildi", str(ctx.exception))

    def test_provision_server_runtime_purpur_and_cancellation(self):
        provisioner = RuntimeProvisioner()

        class DummyResponse:
            def __init__(self, data=b"mock-server-binary-content"):
                self.data = io.BytesIO(data)
                self.headers = {"Content-Length": str(len(data))}

            def getheader(self, name, default=None):
                return self.headers.get(name, default)

            def read(self, chunk_size=-1):
                return self.data.read(chunk_size)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                pass

        with tempfile.TemporaryDirectory() as temp_dir:
            server_jar = os.path.join(temp_dir, "server.jar")
            logs = []
            progress = []

            with patch("urllib.request.urlopen", return_value=DummyResponse(b"purpur-data")):
                out_path = provisioner.provision_server_runtime(
                    software="purpur",
                    version="1.20.1",
                    target_path=server_jar,
                    on_progress=progress.append,
                    on_log=logs.append,
                )
                self.assertEqual(str(out_path), server_jar)
                self.assertTrue(os.path.exists(server_jar))
                with open(server_jar, "rb") as f:
                    self.assertEqual(f.read(), b"purpur-data")
                self.assertTrue(len(progress) > 0)
                self.assertIn(100, progress)

            # Unknown Content-Length: report busy (-1) instead of a stuck 0%
            nolen = DummyResponse(b"purpur-data"); nolen.headers = {}
            progress.clear()
            with patch("urllib.request.urlopen", return_value=nolen):
                provisioner.provision_server_runtime(
                    software="purpur", version="1.20.1", target_path=server_jar,
                    on_progress=progress.append,
                )
            self.assertIn(-1, progress)
            self.assertEqual(progress[-1], 100)

            # Test cancellation
            with patch("urllib.request.urlopen", return_value=DummyResponse(b"data")):
                with self.assertRaises(Exception) as ctx:
                    provisioner.provision_server_runtime(
                        software="purpur",
                        version="1.20.1",
                        target_path=server_jar,
                        is_cancelled=lambda: True,
                    )
                self.assertIn("iptal edildi", str(ctx.exception))

    def test_runtime_install_thread_signals(self):
        backend = FakeClientInstallerBackend()
        spec = RuntimeSpec(mc_version="1.20.1", loader="fabric", loader_version="0.15.7")
        provisioner = RuntimeProvisioner(installer_backend=backend, mc_dir="/mock/minecraft")

        thread = RuntimeInstallThread(
            spec=spec,
            mc_dir="/mock/minecraft",
            provisioner=provisioner,
        )

        progress_updates = []
        progress_vals = []
        finished_results = []

        thread.progress_update.connect(lambda msg: progress_updates.append(msg))
        thread.progress_val.connect(lambda val: progress_vals.append(val))
        thread.task_finished.connect(lambda success, ver: finished_results.append((success, ver)))

        thread.run()

        self.assertEqual(len(finished_results), 1)
        self.assertTrue(finished_results[0][0])  # success
        self.assertEqual(finished_results[0][1], "fabric-loader-0.15.7-1.20.1")
        self.assertTrue(len(progress_updates) > 0)


class TestProfileEngineIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_add_profile_dialog_engine_selection(self):
        from main import AddProfileDialog
        dlg = AddProfileDialog()
        self.assertTrue(dlg.engine_combo.count() >= 5)

        # Select NeoForge
        idx = dlg.engine_combo.findData("neoforge")
        self.assertGreaterEqual(idx, 0)
        dlg.engine_combo.setCurrentIndex(idx)
        dlg.name_input.setText("Neo Adventure")

        data = dlg.get_data()
        self.assertEqual(data["name"], "Neo Adventure")
        self.assertEqual(data["loader"], "neoforge")
        self.assertIn("1.20.1", dlg.version_input.currentText())

    def test_find_installed_engine_version(self):
        from main import VegaLauncher
        with tempfile.TemporaryDirectory() as tmp_dir:
            versions_dir = Path(tmp_dir) / "versions"
            versions_dir.mkdir(parents=True, exist_ok=True)
            (versions_dir / "fabric-loader-0.15.11-1.20.1").mkdir()
            (versions_dir / "neoforge-20.4.80-1.20.4").mkdir()
            (versions_dir / "1.19.4-forge-45.1.0").mkdir()
            (versions_dir / "quilt-loader-0.25.0-1.20.1").mkdir()
            (versions_dir / "1.20.1").mkdir()

            mock_launcher = MagicMock(spec=VegaLauncher)
            mock_launcher.mc_dir = tmp_dir

            # Unbound method call passing mock_launcher
            found_fabric = VegaLauncher._find_installed_engine_version(mock_launcher, "1.20.1", "fabric")
            self.assertEqual(found_fabric, "fabric-loader-0.15.11-1.20.1")

            found_neoforge = VegaLauncher._find_installed_engine_version(mock_launcher, "1.20.4", "neoforge")
            self.assertEqual(found_neoforge, "neoforge-20.4.80-1.20.4")

            found_forge = VegaLauncher._find_installed_engine_version(mock_launcher, "1.19.4", "forge")
            self.assertEqual(found_forge, "1.19.4-forge-45.1.0")

            found_quilt = VegaLauncher._find_installed_engine_version(mock_launcher, "1.20.1", "quilt")
            self.assertEqual(found_quilt, "quilt-loader-0.25.0-1.20.1")

            found_vanilla = VegaLauncher._find_installed_engine_version(mock_launcher, "1.20.1", "vanilla")
            self.assertEqual(found_vanilla, "1.20.1")

            # Missing engine returns None
            found_missing = VegaLauncher._find_installed_engine_version(mock_launcher, "1.16.5", "neoforge")
            self.assertIsNone(found_missing)

    def test_add_profile_triggers_engine_install(self):
        from PySide6.QtWidgets import QDialog
        from main import VegaLauncher

        mock_launcher = MagicMock(spec=VegaLauncher)
        mock_launcher.profiles = {}
        mock_launcher.save_config = MagicMock()
        mock_launcher.refresh_profile_list = MagicMock()
        mock_launcher._get_profile_item = MagicMock(return_value=None)
        mock_launcher.on_profile_selected = MagicMock()
        mock_launcher._generate_unique_profile_name = MagicMock(return_value=("TestPack", "/dummy/path"))
        mock_launcher.install_engine_for_profile = MagicMock()

        dummy_dialog = MagicMock()
        dummy_dialog.exec.return_value = QDialog.Accepted
        dummy_dialog.get_data.return_value = {
            "name": "AutoEngineProfile",
            "version": "1.20.1",
            "loader": "neoforge",
            "ram": 4096
        }

        with patch("main.AddProfileDialog", return_value=dummy_dialog), patch("main.os.makedirs"):
            VegaLauncher.add_profile(mock_launcher)

            # Verifies profile was registered with loader
            self.assertEqual(len(mock_launcher.profiles), 1)
            pid = list(mock_launcher.profiles.keys())[0]
            self.assertEqual(mock_launcher.profiles[pid]["loader"], "neoforge")
            mock_launcher.install_engine_for_profile.assert_called_once_with(pid, "1.20.1", "neoforge")


class TestInstallProgressIsMonotonic(unittest.TestCase):
    def test_multi_stage_install_never_moves_the_bar_backwards(self):
        """minecraft_launcher_lib restarts its count per stage; the user-facing bar must not."""
        from runtime_provisioner import RuntimeProvisioner, RuntimeSpec

        class StagedBackend:
            def install_vanilla(self, version_id, mc_dir, callback=None):
                for stage_len in (40, 3000, 120):  # libraries, assets, runtime
                    callback["setStatus"]("stage")
                    callback["setMax"](stage_len)
                    for i in range(0, stage_len + 1, max(1, stage_len // 20)):
                        callback["setProgress"](i)

        events = []
        prov = RuntimeProvisioner(installer_backend=StagedBackend(), mc_dir=tempfile.mkdtemp())
        prov.install_client_runtime(RuntimeSpec(mc_version="1.20.1", loader="vanilla"),
                                    on_progress=lambda c, t, m: events.append((c, t, m)))
        values = [c for c, t, m in events if t > 0]
        self.assertTrue(values)
        self.assertEqual(values, sorted(values), values)
        self.assertLessEqual(values[-1], 100)
        self.assertGreater(values[-1], 80)
        self.assertTrue(all(t == 0 for c, t, m in events if m), "status-only updates must not carry a value")


class TestInstallHttpTimeout(unittest.TestCase):
    def test_requests_without_timeout_get_a_default(self):
        """minecraft_launcher_lib passes no timeout; a stalled server must not hang installs forever."""
        import requests
        import runtime_provisioner as rp
        rp._ensure_default_http_timeout()
        rp._ensure_default_http_timeout()  # idempotent: no double wrapping
        sent = []

        def fake_send(req, **kw):
            sent.append(kw.get("timeout"))
            raise requests.ConnectionError("offline")

        with patch("requests.adapters.HTTPAdapter.send", side_effect=fake_send):
            for kwargs in ({}, {"timeout": 5}):
                with self.assertRaises(requests.ConnectionError):
                    requests.get("https://example.invalid/x", stream=True, **kwargs)
        self.assertEqual(sent, [rp._DEFAULT_HTTP_TIMEOUT, 5])


class TestJavaRuntimeProvisioning(unittest.TestCase):
    def test_get_java_major_version(self):
        from runtime_provisioner import get_java_major_version

        with patch("runtime_provisioner.os.path.isfile", return_value=True):
            # Java 21
            mock_res_21 = MagicMock(stdout='openjdk version "21.0.2" 2024-01-16\nOpenJDK Runtime Environment')
            with patch("runtime_provisioner.subprocess.run", return_value=mock_res_21):
                self.assertEqual(get_java_major_version("/dummy/java.exe"), 21)

            # Java 17
            mock_res_17 = MagicMock(stdout='java version "17.0.9" 2023-10-17 LTS')
            with patch("runtime_provisioner.subprocess.run", return_value=mock_res_17):
                self.assertEqual(get_java_major_version("/dummy/java.exe"), 17)

            # Java 8 legacy format
            mock_res_8 = MagicMock(stdout='java version "1.8.0_361"\nJava(TM) SE Runtime Environment')
            with patch("runtime_provisioner.subprocess.run", return_value=mock_res_8):
                self.assertEqual(get_java_major_version("/dummy/java.exe"), 8)

            # Malformed output
            mock_res_err = MagicMock(stdout="Not recognized")
            with patch("runtime_provisioner.subprocess.run", return_value=mock_res_err):
                self.assertIsNone(get_java_major_version("/dummy/java.exe"))

        # Missing file
        self.assertIsNone(get_java_major_version("/nonexistent/file"))

    def test_get_required_jvm_info(self):
        from runtime_provisioner import get_required_jvm_info

        # 1.20.1 requires Java 17 (gamma)
        comp_17, maj_17 = get_required_jvm_info("1.20.1")
        self.assertEqual(comp_17, "java-runtime-gamma")
        self.assertEqual(maj_17, 17)

        # 1.21.1 requires Java 21 (delta)
        comp_21, maj_21 = get_required_jvm_info("1.21.1")
        self.assertEqual(comp_21, "java-runtime-delta")
        self.assertEqual(maj_21, 21)

        # 1.16.5 requires Java 8 (legacy)
        comp_8, maj_8 = get_required_jvm_info("1.16.5")
        self.assertEqual(comp_8, "jre-legacy")
        self.assertEqual(maj_8, 8)

    def test_find_system_java_respects_version(self):
        backend = FakeClientInstallerBackend()
        provisioner = RuntimeProvisioner(installer_backend=backend)

        with patch("runtime_provisioner.shutil.which", return_value="C:\\system\\java.exe"):
            # System java is 8, requirement is 17 -> reject
            with patch("runtime_provisioner.get_java_major_version", return_value=8):
                self.assertIsNone(provisioner.find_system_java(min_major=17))

            # System java is 21, requirement is 17 -> accept
            with patch("runtime_provisioner.get_java_major_version", return_value=21):
                self.assertEqual(provisioner.find_system_java(min_major=17), "C:\\system\\java.exe")

    def test_ensure_java_runtime_uses_installed_mojang(self):
        backend = FakeClientInstallerBackend()
        provisioner = RuntimeProvisioner(installer_backend=backend)

        with patch("minecraft_launcher_lib.runtime.get_executable_path", return_value="/mojang/java.exe"), \
             patch("runtime_provisioner.os.path.isfile", return_value=True):
            resolved = provisioner.ensure_java_runtime("1.20.1", "/mock/mc")
            self.assertEqual(resolved, "/mojang/java.exe")

    def test_ensure_java_runtime_provisions_on_clean_machine(self):
        backend = FakeClientInstallerBackend()
        provisioner = RuntimeProvisioner(installer_backend=backend)

        exec_paths = [None, None, "/downloaded/mojang/java.exe"]
        def mock_get_path(*args, **kwargs):
            return exec_paths.pop(0) if exec_paths else "/downloaded/mojang/java.exe"

        mock_install = MagicMock()
        status_msgs = []

        with patch("minecraft_launcher_lib.runtime.get_executable_path", side_effect=mock_get_path), \
             patch("minecraft_launcher_lib.runtime.install_jvm_runtime", mock_install), \
             patch.object(provisioner, "find_system_java", return_value=None), \
             patch("runtime_provisioner.os.path.isfile", return_value=True):
            resolved = provisioner.ensure_java_runtime(
                "1.20.1",
                "/mock/mc",
                on_progress=lambda c, t, msg: status_msgs.append(msg),
            )
            self.assertEqual(resolved, "/downloaded/mojang/java.exe")
            mock_install.assert_called_once()
            self.assertTrue(any("Java 17" in m for m in status_msgs))

    def test_ensure_java_runtime_failure_clean_error(self):
        backend = FakeClientInstallerBackend()
        provisioner = RuntimeProvisioner(installer_backend=backend)

        with patch("minecraft_launcher_lib.runtime.get_executable_path", return_value=None), \
             patch.object(provisioner, "find_system_java", return_value=None), \
             patch("minecraft_launcher_lib.runtime.install_jvm_runtime", side_effect=Exception("Connection timed out")):
            with self.assertRaises(RuntimeError) as ctx:
                provisioner.ensure_java_runtime("1.20.1", "/mock/mc", lang="tr")
            self.assertIn("indirilemedi", str(ctx.exception))

    def test_install_client_runtime_passes_java(self):
        backend = FakeClientInstallerBackend()
        provisioner = RuntimeProvisioner(installer_backend=backend, mc_dir="/mock/mc")

        with patch.object(provisioner, "ensure_java_runtime", return_value="/custom/resolved/java.exe"):
            res = provisioner.install_client_runtime(
                RuntimeSpec(mc_version="1.20.1", loader="fabric", loader_version="0.15.7")
            )
            self.assertEqual(res, "fabric-loader-0.15.7-1.20.1")
            self.assertEqual(backend.received_java.get("fabric"), "/custom/resolved/java.exe")

    def test_launch_pipeline_auto_resolves_java(self):
        from launch_pipeline import GameLaunchPipeline

        pipeline = GameLaunchPipeline(mc_dir="/mock/mc")
        mock_backend = MagicMock()
        mock_backend.get_minecraft_command.return_value = ["/resolved/java.exe", "-jar", "client.jar"]
        pipeline.backend = mock_backend

        with patch("runtime_provisioner.RuntimeProvisioner.ensure_java_runtime", return_value="/resolved/java.exe"), \
             patch("launch_pipeline.subprocess.Popen") as mock_popen, \
             patch("launch_pipeline.os.makedirs"), \
             patch("launch_pipeline.os.path.exists", return_value=True):
            mock_proc = MagicMock(pid=1234)
            mock_popen.return_value = mock_proc

            session = pipeline.launch(
                profile_id="p1",
                profile_data={"version": "1.20.1", "path": "/mock/game/p1"},
                auth_session={"name": "Player", "uuid": "1111", "token": "tok"},
            )
            self.assertEqual(session.pid, "1234")
            # Verify options passed to backend included executablePath
            call_options = mock_backend.get_minecraft_command.call_args[0][2]
            self.assertEqual(call_options.get("executablePath"), "/resolved/java.exe")


class TestLoaderVersionCompatibility(unittest.TestCase):
    def test_is_loader_supported_for_version(self):
        # NeoForge only supports 1.20.2+
        self.assertFalse(RuntimeProvisioner.is_loader_supported_for_version("neoforge", "1.20.1"))
        self.assertFalse(RuntimeProvisioner.is_loader_supported_for_version("neoforge", "1.12.2"))
        self.assertFalse(RuntimeProvisioner.is_loader_supported_for_version("neoforge", "1.19.4"))
        self.assertTrue(RuntimeProvisioner.is_loader_supported_for_version("neoforge", "1.20.2"))
        self.assertTrue(RuntimeProvisioner.is_loader_supported_for_version("neoforge", "1.20.4"))
        self.assertTrue(RuntimeProvisioner.is_loader_supported_for_version("neoforge", "1.21.1"))

        # Fabric supports 1.14+
        self.assertFalse(RuntimeProvisioner.is_loader_supported_for_version("fabric", "1.12.2"))
        self.assertTrue(RuntimeProvisioner.is_loader_supported_for_version("fabric", "1.14.4"))
        self.assertTrue(RuntimeProvisioner.is_loader_supported_for_version("fabric", "1.20.1"))

        # Forge supports older and modern
        self.assertTrue(RuntimeProvisioner.is_loader_supported_for_version("forge", "1.12.2"))
        self.assertTrue(RuntimeProvisioner.is_loader_supported_for_version("forge", "1.20.1"))

    def test_get_supported_loaders(self):
        # 1.20.1: Fabric and Forge (NeoForge excluded)
        loaders_1201 = RuntimeProvisioner.get_supported_loaders("1.20.1")
        self.assertIn("Fabric", loaders_1201)
        self.assertIn("Forge", loaders_1201)
        self.assertNotIn("NeoForge", loaders_1201)

        # 1.20.4: Fabric, Forge, NeoForge
        loaders_1204 = RuntimeProvisioner.get_supported_loaders("1.20.4")
        self.assertIn("Fabric", loaders_1204)
        self.assertIn("Forge", loaders_1204)
        self.assertIn("NeoForge", loaders_1204)

        # 1.12.2: Forge only (Fabric and NeoForge excluded)
        loaders_1122 = RuntimeProvisioner.get_supported_loaders("1.12.2")
        self.assertIn("Forge", loaders_1122)
        self.assertNotIn("Fabric", loaders_1122)
        self.assertNotIn("NeoForge", loaders_1122)

    def test_engine_install_dialog_loader_filtering(self):
        from PySide6.QtWidgets import QApplication
        from engine_installer import EngineInstallDialog
        app = QApplication.instance() or QApplication([])

        mock_main = MagicMock()
        mock_main.mc_dir = "/mock/mc"
        mock_main.settings = {"theme": "electric_amethyst", "language": "tr"}

        # Dialog for 1.20.1 profile with neoforge misconfigured
        pdata_1201 = {"name": "Test 1.20.1", "version": "1.20.1", "loader": "neoforge"}
        dlg_1201 = EngineInstallDialog(pdata_1201, "pid_1", mock_main)
        items_1201 = [dlg_1201.engine_combo.itemText(i) for i in range(dlg_1201.engine_combo.count())]
        self.assertIn("Fabric", items_1201)
        self.assertIn("Forge", items_1201)
        self.assertNotIn("NeoForge", items_1201)
        self.assertEqual(dlg_1201.engine_combo.currentText(), "Forge")

        # Dialog for 1.21.1 profile
        pdata_1211 = {"name": "Test 1.21.1", "version": "1.21.1", "loader": "neoforge"}
        dlg_1211 = EngineInstallDialog(pdata_1211, "pid_2", mock_main)
        items_1211 = [dlg_1211.engine_combo.itemText(i) for i in range(dlg_1211.engine_combo.count())]
        self.assertIn("NeoForge", items_1211)
        self.assertEqual(dlg_1211.engine_combo.currentText(), "NeoForge")

    def test_install_neoforge_raises_on_unsupported_version(self):
        from runtime_provisioner import DefaultClientInstallerBackend
        backend = DefaultClientInstallerBackend()
        with self.assertRaises(Exception) as ctx:
            backend.install_neoforge("1.20.1", "/mock/mc")
        self.assertIn("1.20.2 ve üzerini destekler", str(ctx.exception))


class TestClientInstallerBackend(unittest.TestCase):
    def test_installer_backend_passes_loader_version(self):
        """Modpacks pin a loader version; the backend must hand it to minecraft_launcher_lib unchanged."""
        import minecraft_launcher_lib
        from runtime_provisioner import DefaultClientInstallerBackend
        backend = DefaultClientInstallerBackend()
        with tempfile.TemporaryDirectory() as mc_dir, \
                patch.object(minecraft_launcher_lib.fabric, "install_fabric") as fabric, \
                patch.object(minecraft_launcher_lib.quilt, "install_quilt") as quilt:
            self.assertEqual(backend.install_fabric("1.20.1", mc_dir, loader_version="0.15.7"),
                             "fabric-loader-0.15.7-1.20.1")
            self.assertEqual(backend.install_quilt("1.20.1", mc_dir, loader_version="0.24.0"),
                             "quilt-loader-0.24.0-1.20.1")
        self.assertEqual(fabric.call_args.kwargs["loader_version"], "0.15.7")
        self.assertEqual(quilt.call_args.kwargs["loader_version"], "0.24.0")

    def test_default_client_installer_neoforge_signature(self):
        """Verify DefaultClientInstallerBackend.install_neoforge conforms to ModLoader.install signature."""
        from runtime_provisioner import DefaultClientInstallerBackend
        from unittest.mock import MagicMock, patch

        backend = DefaultClientInstallerBackend()
        mock_neo = MagicMock()
        mock_neo.install.return_value = "neoforge-21.1.65"
        with patch("minecraft_launcher_lib.mod_loader.get_mod_loader", return_value=mock_neo):
            res = backend.install_neoforge(
                "1.21.1",
                "/fake/mc",
                loader_version="neoforge-21.1.65",
                callback={"setStatus": lambda s: None},
                java="/fake/bin/java.exe",
            )
            self.assertEqual(res, "neoforge-21.1.65")
            mock_neo.install.assert_called_once()
            args, kwargs = mock_neo.install.call_args
            self.assertEqual(args, ("1.21.1", "/fake/mc"))
            self.assertEqual(kwargs.get("loader_version"), "21.1.65")
            self.assertEqual(kwargs.get("java"), "/fake/bin/java.exe")

    def test_neoforge_install_with_real_modloader_no_typeerror(self):
        """Verify real ModLoader.install does not raise TypeError regarding argument counts."""
        from runtime_provisioner import DefaultClientInstallerBackend
        from minecraft_launcher_lib.mod_loader import get_mod_loader
        from unittest.mock import MagicMock, patch

        backend = DefaultClientInstallerBackend()
        neo = get_mod_loader("neoforge")
        with patch.object(neo, "_base") as mock_base, \
             patch("minecraft_launcher_lib.mod_loader.is_version_valid", return_value=True), \
             patch("minecraft_launcher_lib.mod_loader.install_minecraft_version"):
            mock_base.install = MagicMock()
            mock_base.get_minecraft_versions = MagicMock(return_value=["1.21.1"])
            mock_base.get_installed_version = MagicMock(return_value="neoforge-21.1.65")
            with patch("minecraft_launcher_lib.mod_loader.get_mod_loader", return_value=neo):
                res = backend.install_neoforge("1.21.1", "/fake/mc", loader_version="21.1.65", java="java")
                self.assertEqual(res, "neoforge-21.1.65")

    def test_safe_natives_extraction_prevents_winerror_183(self):
        """Verify ensure_safe_natives_extraction prevents META-INF extraction and handles existing files."""
        import tempfile
        import shutil
        import zipfile
        import runtime_provisioner
        import minecraft_launcher_lib.natives

        runtime_provisioner.ensure_safe_natives_extraction()

        tmp_dir = tempfile.mkdtemp()
        jar_path = os.path.join(tmp_dir, "test-natives.jar")
        extract_dir = os.path.join(tmp_dir, "natives")

        # Create a mock jar containing both a DLL and META-INF files
        with zipfile.ZipFile(jar_path, "w") as zf:
            zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
            zf.writestr("META-INF/INDEX.LIST", "JarIndex-Version: 1.0\n")
            zf.writestr("test_native.dll", "mock_dll_bytes")

        # Extract using the patched function
        minecraft_launcher_lib.natives.extract_natives_file(jar_path, extract_dir, {"exclude": []})

        # test_native.dll must be extracted, but META-INF must be excluded
        self.assertTrue(os.path.exists(os.path.join(extract_dir, "test_native.dll")))
        self.assertFalse(os.path.exists(os.path.join(extract_dir, "META-INF")))

        # Re-extracting should not raise FileExistsError / WinError 183
        try:
            minecraft_launcher_lib.natives.extract_natives_file(jar_path, extract_dir, {"exclude": []})
        except Exception as e:
            self.fail(f"Re-extracting raised unexpected error: {e}")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)



class TestLoaderVersionResolution(unittest.TestCase):
    def test_neoforge_dynamic_version_resolution(self):
        """Verify NeoForge dynamic version prefix logic handles modern and edge versions."""
        test_cases = [
            ("1.20.2", "20.2."),
            ("1.20.4", "20.4."),
            ("1.21", "21.0."),
            ("1.21.1", "21.1."),
            ("1.21.2", "21.2."),
            ("1.21.3", "21.3."),
            ("1.21.4", "21.4."),
        ]
        import re
        for version, expected_prefix in test_cases:
            m = re.match(r"^1\.(\d+)(?:\.(\d+))?$", version)
            self.assertIsNotNone(m)
            self.assertFalse(int(m.group(1)) < 20 or (int(m.group(1)) == 20 and int(m.group(2) or 0) < 2))
            prefix = f"{m.group(1)}.{m.group(2) or '0'}."
            self.assertEqual(prefix, expected_prefix)

        # Unsupported versions (< 1.20.2)
        invalid_versions = ["1.19.4", "1.18.2", "1.16.5", "1.20.1"]
        for version in invalid_versions:
            m = re.match(r"^1\.(\d+)(?:\.(\d+))?$", version)
            is_unsupported = not m or int(m.group(1)) < 20 or (int(m.group(1)) == 20 and int(m.group(2) or 0) < 2)
            self.assertTrue(is_unsupported)

    def test_runtime_provisioner_neoforge_base_minor_matching(self):
        """Verify find_installed_loader_version distinguishes 1.21 (21.0.x) from 1.21.1 (21.1.x)."""
        from runtime_provisioner import RuntimeProvisioner

        with tempfile.TemporaryDirectory() as tmp_dir:
            versions_dir = os.path.join(tmp_dir, "versions")
            os.makedirs(os.path.join(versions_dir, "neoforge-21.0.167"), exist_ok=True)
            os.makedirs(os.path.join(versions_dir, "neoforge-21.1.65"), exist_ok=True)

            rp = RuntimeProvisioner(mc_dir=tmp_dir)

            # 1.21.1 should match 21.1.65
            found_21_1 = rp.find_installed_loader_version("1.21.1", "neoforge")
            self.assertEqual(found_21_1, "neoforge-21.1.65")

            # 1.21 base should match 21.0.167 (NOT 21.1.65)
            found_21_0 = rp.find_installed_loader_version("1.21", "neoforge")
            self.assertEqual(found_21_0, "neoforge-21.0.167")



class TestEngineRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_find_installed_engine_version_modern_neoforge(self):
        """Verify _find_installed_engine_version finds modern NeoForge directory without MC version in folder name."""
        from main import VegaLauncher
        import tempfile

        tmp_dir = tempfile.mkdtemp()
        try:
            versions_dir = os.path.join(tmp_dir, "versions")
            os.makedirs(os.path.join(versions_dir, "neoforge-21.1.65"), exist_ok=True)
            os.makedirs(os.path.join(versions_dir, "neoforge-20.4.80"), exist_ok=True)

            mock_launcher = MagicMock()
            mock_launcher.mc_dir = tmp_dir
            # For 1.21.1 -> should match neoforge-21.1.65
            found = VegaLauncher._find_installed_engine_version(mock_launcher, "1.21.1", "neoforge")
            self.assertEqual(found, "neoforge-21.1.65")

            # For 1.20.4 -> should match neoforge-20.4.80
            found_204 = VegaLauncher._find_installed_engine_version(mock_launcher, "1.20.4", "neoforge")
            self.assertEqual(found_204, "neoforge-20.4.80")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_find_installed_engine_version_delegation(self):
        """Verify _find_installed_engine_version delegates to DEFAULT_PROVISIONER."""
        from main import VegaLauncher
        with tempfile.TemporaryDirectory() as tmp_dir:
            vd = Path(tmp_dir) / "versions"
            vd.mkdir()
            (vd / "neoforge-21.1.265").mkdir()

            mock_launcher = MagicMock(spec=VegaLauncher)
            mock_launcher.mc_dir = tmp_dir

            res = VegaLauncher._find_installed_engine_version(mock_launcher, "1.21.1", "neoforge")
            self.assertEqual(res, "neoforge-21.1.265")

    def test_install_engine_for_profile_rejects_incompatible(self):
        """Verify install_engine_for_profile rejects unsupported version upfront without launching thread."""
        from main import VegaLauncher
        mock_launcher = MagicMock(spec=VegaLauncher)
        mock_launcher.settings = {"language": "tr"}
        mock_launcher.profiles = {"p1": {"name": "Test"}}

        with patch("main.QMessageBox.warning") as mock_warn, \
             patch("main.RuntimeInstallThread") as mock_thread, \
             patch("main.QProgressDialog") as mock_dlg:
            VegaLauncher.install_engine_for_profile(mock_launcher, "p1", "1.20.1", "neoforge")
            mock_warn.assert_called_once()
            self.assertIn("NeoForge", mock_warn.call_args[0][2])
            mock_thread.assert_not_called()
            mock_dlg.assert_not_called()

    def test_missing_engine_recovery_uses_game_version(self):
        """Verify missing engine recovery uses pdata['game_version'] over custom version string."""
        from runtime_provisioner import RuntimeProvisioner
        pdata = {
            "name": "Custom Pack",
            "version": "CustomModpack_Alpha",
            "game_version": "1.21.1",
            "loader": "neoforge",
        }
        version = pdata.get("version")
        base_ver = pdata.get("game_version") or RuntimeProvisioner.extract_base_version(version, default=version)
        self.assertEqual(base_ver, "1.21.1")


if __name__ == "__main__":
    unittest.main()



class TestGuessMcVersionFromMods(unittest.TestCase):
    def _mods(self, names):
        d = tempfile.mkdtemp(prefix="vega_guess_")
        self.addCleanup(shutil.rmtree, d, True)
        for n in names:
            open(os.path.join(d, n), "wb").close()
        return d

    def test_majority_version_wins(self):
        d = self._mods(["create-1.21.1-6.0.jar", "jei-1.21.1-neoforge-19.jar", "sodium-1.21.1.jar",
                        "foo-1.20.1.jar", "plain.jar"])
        self.assertEqual(RuntimeProvisioner.guess_mc_version_from_mods(d), "1.21.1")

    def test_no_clear_majority_returns_none(self):
        d = self._mods(["a-1.21.1.jar", "b-1.20.1.jar", "c.jar", "d.jar", "e.jar", "f.jar", "g.jar"])
        self.assertIsNone(RuntimeProvisioner.guess_mc_version_from_mods(d))

    def test_ignores_non_jars_and_mod_versions(self):
        d = self._mods(["x-1.21.1.jar.disabled", "readme-1.21.1.txt", "lib-2.1.0.jar"])
        self.assertIsNone(RuntimeProvisioner.guess_mc_version_from_mods(d))

    def test_missing_dir_returns_none(self):
        self.assertIsNone(RuntimeProvisioner.guess_mc_version_from_mods(os.path.join(tempfile.gettempdir(), "nope_vega_x")))
