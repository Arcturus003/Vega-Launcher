import unittest
import os
from vanilla_thread import DownloadVanillaThread
from unittest.mock import MagicMock, patch
from main import VegaLauncher
from launch_pipeline import GameLaunchPipeline, LaunchSession
from playtime_tracker import PlaytimeTrackerThread
from PySide6.QtWidgets import QApplication

app = QApplication.instance()
if not app:
    app = QApplication([])


class TestLaunchFlow(unittest.TestCase):
    def test_vanilla_thread_cancellation(self):
        thread = DownloadVanillaThread("1.20.1", "dummy_mc_dir")
        self.assertFalse(thread._is_cancelled)
        
        thread.cancel()
        self.assertTrue(thread._is_cancelled)
        
        results = []
        thread.task_finished.connect(lambda ok, msg: results.append((ok, msg)))
        thread.run()
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0][0])

    def test_launch_options_dynamic_launcher_version(self):
        """Verify launch_pipeline sets launcherVersion to current release."""
        import main
        from launch_pipeline import GameLaunchPipeline

        pipeline = GameLaunchPipeline()
        opts = pipeline.build_launch_options(
            auth_session={"name": "Player"},
            game_directory="/fake/path",
        )
        self.assertEqual(opts.get("launcherVersion"), getattr(main, "__version__", "2.0.5"))



class TestLoaderProfileLaunch(unittest.TestCase):
    """A profile saved as base version + loader must start the installed loader, not vanilla."""

    def make_host(self, installed):
        import tempfile
        from launch_flow import LaunchFlowMixin

        from PySide6.QtWidgets import QWidget

        class Host(LaunchFlowMixin, QWidget):
            pass

        h = Host()
        self.addCleanup(h.deleteLater)
        h.mc_dir = tempfile.mkdtemp()
        h.settings = {}
        h.ms_login = {}
        h.launch_pipeline = GameLaunchPipeline(mc_dir=h.mc_dir, backend=MagicMock())
        h._find_installed_engine_version = MagicMock(return_value=installed)
        h._do_launch = MagicMock()
        h.install_engine_for_profile = MagicMock()
        return h

    def run_launch(self, host, pdata):
        with patch("java_provisioner.DEFAULT_JAVA_PROVISIONER.resolve_java_runtime", return_value=(21, "javaw.exe")), \
             patch("launch_flow.QMessageBox.critical", side_effect=AssertionError("critical dialog")), \
             patch("launch_flow.QMessageBox.question", return_value=QMessageBoxYes()) as ask:
            host._continue_launch("p1", pdata)
        return ask

    def test_base_version_with_loader_launches_installed_engine(self):
        h = self.make_host("neoforge-21.1.265")
        os.makedirs(os.path.join(h.mc_dir, "versions", "neoforge-21.1.265"))
        self.run_launch(h, {"version": "1.21.1", "loader": "neoforge", "path": h.mc_dir, "ram": 4096})
        h._find_installed_engine_version.assert_called_once_with("1.21.1", "neoforge")
        args = h._do_launch.call_args[0]
        self.assertEqual(args[1], "neoforge-21.1.265")
        self.assertEqual(args[4]["version"], "neoforge-21.1.265")

    def test_missing_engine_offers_install_instead_of_vanilla(self):
        h = self.make_host(None)
        ask = self.run_launch(h, {"version": "1.21.1", "loader": "neoforge", "path": h.mc_dir, "ram": 4096})
        h._do_launch.assert_not_called()
        ask.assert_called_once()
        h.install_engine_for_profile.assert_called_once_with("p1", "1.21.1", "neoforge")

    def test_vanilla_profile_unchanged(self):
        h = self.make_host("should-not-be-used")
        os.makedirs(os.path.join(h.mc_dir, "versions", "1.21.1"))
        self.run_launch(h, {"version": "1.21.1", "loader": "vanilla", "path": h.mc_dir, "ram": 4096})
        h._find_installed_engine_version.assert_not_called()
        self.assertEqual(h._do_launch.call_args[0][1], "1.21.1")


    def test_prewarm_probes_java_for_each_profile_version(self):
        import threading
        h = self.make_host(None)
        h.profiles = {"a": {"version": "1.21.1"}, "b": {"version": "1.20.1"}, "c": {"version": "1.21.1"}}
        with patch("java_provisioner.DEFAULT_JAVA_PROVISIONER.resolve_java_runtime", return_value=(21, None)) as rj:
            h.prewarm_launch()
            for t in threading.enumerate():
                if t.name == "launch-prewarm":
                    t.join(30)
        self.assertEqual(sorted(c.kwargs["mc_version"] for c in rj.call_args_list), ["1.20.1", "1.21.1"])


def QMessageBoxYes():
    from PySide6.QtWidgets import QMessageBox
    return QMessageBox.Yes


class TestDungeonsDownload(unittest.TestCase):
    def tearDown(self):
        app.processEvents()

    def test_dungeons_handle_download_validation(self):
        launcher = MagicMock(spec=VegaLauncher)
        launcher.settings = {"language": "en"}

        # 1a. Invalid extension (.exe)
        download_bad = MagicMock()
        download_bad.suggestedFileName.return_value = "trojan.exe"
        with patch("main.os.path.exists", return_value=True), patch("main.QMessageBox.warning") as mock_warn:
            VegaLauncher.handle_dungeons_download(launcher, download_bad)
            download_bad.cancel.assert_called_once()
            download_bad.accept.assert_not_called()
            mock_warn.assert_called_once()

        # 1b. None / empty filename
        download_none = MagicMock()
        download_none.suggestedFileName.return_value = None
        with patch("main.os.path.exists", return_value=True), patch("main.QMessageBox.warning"):
            VegaLauncher.handle_dungeons_download(launcher, download_none)
            download_none.cancel.assert_called_once()
            download_none.accept.assert_not_called()

        # 1c. Allowed uppercase .PAK
        download_pak = MagicMock()
        download_pak.suggestedFileName.return_value = "cool_skin.PAK"
        with patch("main.os.path.exists", return_value=True), \
             patch("main.CustomProgressOverlay"), \
             patch("main.os.makedirs"):
            VegaLauncher.handle_dungeons_download(launcher, download_pak)
            download_pak.accept.assert_called_once()
            download_pak.cancel.assert_not_called()

        # 1d. Allowed uppercase .ZIP
        download_zip = MagicMock()
        download_zip.suggestedFileName.return_value = "mod_pack.ZIP"
        with patch("main.os.path.exists", return_value=True), \
             patch("main.CustomProgressOverlay"), \
             patch("main.os.makedirs"):
            VegaLauncher.handle_dungeons_download(launcher, download_zip)
            download_zip.accept.assert_called_once()
            download_zip.cancel.assert_not_called()



class TestGameLaunchPipeline(unittest.TestCase):
    def setUp(self):
        self.mock_backend = MagicMock()
        self.mock_backend.get_minecraft_command.return_value = ["java", "-jar", "minecraft.jar"]
        self.pipeline = GameLaunchPipeline(mc_dir="dummy/.minecraft", backend=self.mock_backend)

    def test_build_jvm_arguments(self):
        args = self.pipeline.build_jvm_arguments(ram_mb=8192, extra_args="-XX:+UseG1GC -Dtest=true")
        self.assertIn("-Xmx8192m", args)
        self.assertIn("-Xms8192m", args)
        self.assertIn("-XX:+UseG1GC", args)
        self.assertIn("-Dtest=true", args)

    def test_big_mod_pack_gets_ram_floor_small_one_keeps_setting(self):
        import tempfile
        from launch_pipeline import recommended_ram_mb
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "mods"))
            for i in range(300):
                open(os.path.join(d, "mods", f"m{i}.jar"), "w").close()
            self.assertEqual(recommended_ram_mb(d, total_mb=24 * 1024), 8192)
            self.assertEqual(recommended_ram_mb(d, total_mb=8 * 1024), 4096)  # leaves the OS 4 GB
            with patch("launch_pipeline.recommended_ram_mb", return_value=8192):
                self.assertIn("-Xmx8192m", self.pipeline.build_launch_options({}, d, ram_mb=4096)["jvmArguments"])
                self.assertIn("-Xmx12288m", self.pipeline.build_launch_options({}, d, ram_mb=12288)["jvmArguments"])
        self.assertEqual(recommended_ram_mb("C:/does/not/exist"), 0)

    def test_build_launch_options(self):
        auth = {"name": "Alex", "id": "uuid-123", "access_token": "token-xyz"}
        opts = self.pipeline.build_launch_options(
            auth_session=auth,
            game_directory="C:/games/profile1",
            ram_mb=4096,
        )
        self.assertEqual(opts["username"], "Alex")
        self.assertEqual(opts["uuid"], "uuid-123")
        self.assertEqual(opts["token"], "token-xyz")
        self.assertEqual(opts["gameDirectory"], "C:/games/profile1")
        self.assertIn("-Xmx4096m", opts["jvmArguments"])

    def test_loader_detection(self):
        self.assertTrue(self.pipeline.is_loader_version("fabric-loader-0.15.7-1.20.4"))
        self.assertTrue(self.pipeline.is_loader_version("forge-47.2.0"))
        self.assertTrue(self.pipeline.is_loader_version("neoforge-20.4.167"))
        self.assertFalse(self.pipeline.is_loader_version("1.20.4"))

        self.assertEqual(self.pipeline.detect_loader_type("fabric-loader-0.15.7-1.20.4"), "fabric")
        self.assertEqual(self.pipeline.detect_loader_type("forge-47.2.0"), "forge")
        self.assertEqual(self.pipeline.detect_loader_type("neoforge-20.4.167"), "neoforge")
        self.assertEqual(self.pipeline.detect_loader_type("quilt-loader-0.20.0"), "quilt")
        self.assertEqual(self.pipeline.detect_loader_type("1.20.4"), "vanilla")

    @patch("runtime_provisioner.DEFAULT_PROVISIONER.ensure_java_runtime", return_value="C:/java/bin/java.exe")
    @patch("subprocess.Popen")
    @patch("os.makedirs")
    def test_launch_execution(self, mock_makedirs, mock_popen, mock_ensure_java):
        mock_proc = MagicMock()
        mock_proc.pid = 9999
        mock_popen.return_value = mock_proc

        pdata = {"version": "1.20.4", "path": "C:/dummy_profile", "ram": 4096}
        session = self.pipeline.launch(
            profile_id="p_test",
            profile_data=pdata,
            auth_session={"name": "Steve", "id": "123"},
            settings={"default_ram": 2048},
        )
        self.assertIsInstance(session, LaunchSession)
        self.assertEqual(session.pid, "9999")
        self.assertEqual(session.version, "1.20.4")
        self.assertEqual(session.profile_id, "p_test")
        self.mock_backend.get_minecraft_command.assert_called_once()
        mock_popen.assert_called_once()



class TestPlaytimeTrackerSafety(unittest.TestCase):
    def test_instant_crash_process(self):
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 1  # already dead
        tracker = PlaytimeTrackerThread(mock_proc, "profile_1")

        result = []
        tracker.tracking_finished.connect(lambda pid, elapsed: result.append((pid, elapsed)))
        tracker.run()

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][0], "profile_1")
        self.assertGreaterEqual(result[0][1], 0)

    def test_exception_during_poll(self):
        mock_proc = MagicMock()
        mock_proc.poll.side_effect = OSError("Handle closed")
        tracker = PlaytimeTrackerThread(mock_proc, "profile_1")

        result = []
        tracker.tracking_finished.connect(lambda pid, elapsed: result.append((pid, elapsed)))
        tracker.run()

        self.assertEqual(len(result), 1)
        self.assertGreaterEqual(result[0][1], 0)


    def test_loader_error_in_this_runs_log_is_reported_once(self):
        import os, tempfile, time
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "latest.log")
            with open(log, "w", encoding="utf-8") as f:
                f.write("[main/ERROR]: Incompatible mods found!" + chr(10))
            mock_proc = MagicMock()
            mock_proc.poll.side_effect = [None, None, None, 1]
            tracker = PlaytimeTrackerThread(mock_proc, "p", log_path=log)
            errors = []
            tracker.loader_error.connect(errors.append)
            tracker.run()
            self.assertEqual(errors, ["Incompatible mods found!"])

    def test_previous_runs_log_is_ignored(self):
        import os, tempfile, time
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "latest.log")
            with open(log, "w", encoding="utf-8") as f:
                f.write("Incompatible mods found!" + chr(10))
            old = time.time() - 600
            os.utime(log, (old, old))
            mock_proc = MagicMock()
            mock_proc.poll.side_effect = [None, 1]
            tracker = PlaytimeTrackerThread(mock_proc, "p", log_path=log)
            errors = []
            tracker.loader_error.connect(errors.append)
            tracker.run()
            self.assertEqual(errors, [])


class TestDungeonsModsResolver(unittest.TestCase):
    def test_resolve_dungeons_mods_dir_no_throw(self):
        from main import VegaLauncher
        # Must execute cleanly on any Windows system without crashing
        res = VegaLauncher.resolve_dungeons_mods_dir()
        if res is not None:
            self.assertTrue(os.path.isabs(res))
            self.assertTrue(res.endswith("~mods"))
