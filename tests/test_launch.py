import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox, QProgressBar, QPushButton  # noqa: E402

import i18n  # noqa: E402
from launch_pipeline import GameLaunchPipeline, prefer_high_performance_gpu, recommended_ram_mb  # noqa: E402


def _touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class _Backend:
    def __init__(self):
        self.calls = []

    def get_minecraft_command(self, version, mc_dir, options):
        self.calls.append((version, mc_dir, options))
        return ["java", "-version"]


class LaunchPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mc = os.path.join(self.tmp.name, ".minecraft")
        self.game = os.path.join(self.tmp.name, "profile")
        self.backend = _Backend()
        self.p = GameLaunchPipeline(mc_dir=self.mc, backend=self.backend)

    def tearDown(self):
        self.tmp.cleanup()

    def test_jvm_arguments(self):
        # In Turkish, mods would turn "DIAMOND" into "dıamond"
        english = ["-Duser.language=en", "-Duser.country=US"]
        self.assertEqual(self.p.build_jvm_arguments(2048), ["-Xmx2048m", "-Xms2048m", *english])
        self.assertEqual(self.p.build_jvm_arguments(2048, "-Duser.language=de"), ["-Xmx2048m", "-Xms2048m", "-Duser.language=de"])
        self.assertEqual(self.p.build_jvm_arguments(100), ["-Xmx512m", "-Xms512m", *english])
        self.assertEqual(self.p.build_jvm_arguments(4096, " -XX:+UseG1GC  -Dfoo=1 "),
                         ["-Xmx4096m", "-Xms4096m", *english, "-XX:+UseG1GC", "-Dfoo=1"])
        # quoted paths with spaces stay one argument
        self.assertEqual(self.p.build_jvm_arguments(2048, '-javaagent:"C:\\Program Files\\a.jar" -Dx=1'),
                         ["-Xmx2048m", "-Xms2048m", *english, "-javaagent:C:\\Program Files\\a.jar", "-Dx=1"])

    def test_user_heap_flags_replace_ours(self):
        # ours (-Xms4096m) plus a smaller user -Xmx makes the JVM refuse to start
        self.assertEqual(self.p.build_jvm_arguments(4096, "-Xmx2G -XX:+UseZGC"),
                         ["-Duser.language=en", "-Duser.country=US", "-Xmx2G", "-XX:+UseZGC"])
        # a user -Xms alone must not drop the profile's max heap
        self.assertEqual(self.p.build_jvm_arguments(8192, "-Xms1G"), ["-Xmx8192m", "-Duser.language=en", "-Duser.country=US", "-Xms1G"])

    def test_recommended_ram_floor(self):
        self.assertEqual(recommended_ram_mb(self.game, total_mb=32768), 0)  # no mods dir
        for i in range(120):
            _touch(os.path.join(self.game, "mods", f"m{i}.jar"))
        self.assertEqual(recommended_ram_mb(self.game, total_mb=32768), 6144)
        self.assertEqual(recommended_ram_mb(self.game, total_mb=8192), 4096)  # leaves the OS 4 GB
        for i in range(120, 260):
            _touch(os.path.join(self.game, "mods", f"m{i}.jar"))
        self.assertEqual(recommended_ram_mb(self.game, total_mb=32768), 8192)

    def test_launch_options(self):
        java = os.path.join(self.tmp.name, "java.exe")
        _touch(java)
        opts = self.p.build_launch_options({"name": "Steve", "id": "u1", "access_token": "t"}, self.game,
                                           ram_mb=3000, java_path=java, launcher_version="9.9")
        self.assertEqual((opts["username"], opts["uuid"], opts["token"]), ("Steve", "u1", "t"))
        self.assertEqual(opts["executablePath"], java)
        self.assertEqual(opts["launcherVersion"], "9.9")
        self.assertIn("-Xmx3000m", opts["jvmArguments"])
        opts = self.p.build_launch_options({}, self.game, java_path=os.path.join(self.tmp.name, "missing.exe"))
        self.assertNotIn("executablePath", opts)
        self.assertEqual((opts["username"], opts["uuid"]), ("Player", "a01e3843e5213998958af459800e4d11"))  # as Minecraft's own offline id

    def test_engine_installed_needs_version_json(self):
        os.makedirs(os.path.join(self.mc, "versions", "1.21.1"))
        self.assertFalse(self.p.is_engine_installed("1.21.1"))
        _touch(os.path.join(self.mc, "versions", "1.21.1", "1.21.1.json"))
        self.assertTrue(self.p.is_engine_installed("1.21.1"))

    def test_loader_detection(self):
        self.assertTrue(self.p.is_loader_version("fabric-loader-0.16-1.21.1"))
        self.assertFalse(self.p.is_loader_version("1.21.1"))
        self.assertEqual(self.p.detect_loader_type("neoforge-21.1.77"), "neoforge")
        self.assertEqual(self.p.detect_loader_type("1.20.1-forge-47.4.0"), "forge")
        self.assertEqual(self.p.detect_loader_type("1.21"), "vanilla")
        self.assertTrue(self.p.is_loader_version("1.20.1-OptiFine_HD_U_I6"))
        self.assertEqual(self.p.detect_loader_type("1.20.1-OptiFine_HD_U_I6"), "optifine")

    def test_launch_spawns_process_in_game_dir(self):
        proc = mock.Mock(pid=4321)
        with mock.patch("launch_pipeline.subprocess.Popen", return_value=proc) as popen:
            session = self.p.launch("pid1", {"version": "1.21.1", "path": self.game}, options={"x": 1})
        self.assertEqual((session.pid, session.version, session.profile_id), ("4321", "1.21.1", "pid1"))
        self.assertEqual(popen.call_args.kwargs["cwd"], self.game)
        self.assertEqual(self.backend.calls[0][2], {"x": 1})
        self.assertTrue(os.path.isdir(self.game))

    @unittest.skipUnless(os.name == "nt", "Windows power setting")
    def test_windows_may_not_slow_the_game_down(self):
        import ctypes
        self.backend.get_minecraft_command = lambda *a: [sys.executable, "-c", "import sys; sys.stdin.read()"]
        real = subprocess.Popen
        with mock.patch("launch_pipeline.subprocess.Popen", lambda cmd, **kw: real(cmd, stdin=subprocess.PIPE, **kw)):
            process = self.p.launch("p", {"version": "1.21.1", "path": self.game}, {}).process
        try:
            state = (ctypes.c_ulong * 3)(1, 0, 0)
            ok = ctypes.windll.kernel32.GetProcessInformation(
                ctypes.c_void_p(int(process._handle)), 4, ctypes.byref(state), ctypes.sizeof(state))
            self.assertTrue(ok)
            self.assertEqual(list(state), [1, 1, 0])  # speed limiting: decided by us, off
        finally:
            process.communicate()

    def test_launch_survives_a_refused_power_setting(self):
        with mock.patch("launch_pipeline.subprocess.Popen", return_value=mock.Mock(pid=7, _handle=7)), \
                mock.patch("ctypes.windll.kernel32.SetProcessInformation", side_effect=OSError, create=True):
            self.assertEqual(self.p.launch("p", {"version": "1.21.1", "path": self.game}, {}).pid, "7")

    def test_old_games_get_mojangs_logging_file_against_log4shell(self):
        from launch_pipeline import DefaultLaunchBackendAdapter
        for core, closed in (("2.0-beta9", True), ("2.8.1", True), ("2.14.1", True), ("2.15.0", False), ("2.19.0", False), (None, False)):
            version = {"id": "v", "type": "release", "mainClass": "M", "arguments": {"jvm": ["-cp", "${classpath}"], "game": []}, "assets": "1",
                       "libraries": [{"name": f"org.apache.logging.log4j:log4j-core:{core}"}] if core else [],
                       "logging": {"client": {"argument": "-Dlog4j.configurationFile=${path}", "file": {"id": "client-1.12.xml"}}}}
            _touch(os.path.join(self.mc, "versions", "v", "v.json"), json.dumps(version).encode())
            cmd = DefaultLaunchBackendAdapter().get_minecraft_command("v", self.mc, {"username": "a", "uuid": "b", "token": "c"})
            want = ["-Dlog4j.configurationFile=" + os.path.join(self.mc, "assets", "log_configs", "client-1.12.xml")] if closed else []
            self.assertEqual([a for a in cmd if a.startswith("-Dlog4j")], want, core)

    def _boosted(self, version="1.20.1-forge-47.4.10", mods=100, java="runtime/java-runtime-gamma/bin/java.exe", major=17):
        """JVM arguments the game gets for a profile with that many mods."""
        for i in range(mods):
            _touch(os.path.join(self.game, "mods", f"{i}.jar"))
        java = os.path.join(self.mc, *java.split("/"))
        with mock.patch("launch_pipeline.subprocess.Popen", return_value=mock.Mock(pid=1)), \
                mock.patch("java_provisioner.get_java_major_version", return_value=major):
            self.p.launch("p", {"version": version, "path": self.game}, {"executablePath": java, "jvmArguments": ["-Xmx1g"]})
        return self.backend.calls[-1][2]["jvmArguments"]

    def test_big_forge_packs_start_with_the_boost(self):
        agent = "-javaagent:" + os.path.join(self.mc, "vega-boost.jar")
        self.assertEqual(self._boosted(), [agent, "-Xmx1g"])
        self.assertEqual(self._boosted("neoforge-21.1.77", major=21), [agent, "-Xmx1g"])
        import zipfile
        with zipfile.ZipFile(os.path.join(self.mc, "vega-boost.jar")) as z:
            self.assertIn(b"Premain-Class: vega.Boost", z.read("META-INF/MANIFEST.MF"))
            self.assertIn("vega/VegaFast.bin", z.namelist())
            # a class of Java's own package would clash when Forge makes a module of this jar
            self.assertFalse([n for n in z.namelist() if n.endswith(".class") and not n.startswith("vega/")])

    def test_old_modernfix_does_not_hang_the_game(self):
        import zipfile
        mods = os.path.join(self.game, "mods")
        os.makedirs(mods)

        def modernfix(code):
            with zipfile.ZipFile(os.path.join(mods, "modernfix-forge-5.3.1+mc1.18.2.jar"), "w") as jar:
                jar.writestr("org/embeddedt/modernfix/forge/config/NightConfigFixer$MonitoringConfigTracker.class", code)

        unlock = "-javaagent:vega-boost.jar=unlock"
        modernfix(b"..protectFromSaving..")
        # Every Java is asked first: one that cannot load the agent would not start the game at all
        for java in ("runtime/java-runtime-gamma/bin/java.exe", "elsewhere/bin/java.exe"):
            for code, want in ((0, [unlock, "-Xmx1g"]), (1, ["-Xmx1g"])):
                with mock.patch("launch_pipeline.subprocess.run", return_value=mock.Mock(returncode=code)) as asked:
                    self.assertEqual(self._boosted("1.18.2-forge-40.2.10", mods=0, java=java), want)
                self.assertEqual((asked.call_args.args[0][1:], asked.call_args.kwargs["cwd"]), ([unlock, "-version"], self.game))
        self.assertTrue(os.path.isfile(os.path.join(self.game, "vega-boost.jar")))
        modernfix(b"newer, without the lock")
        self.assertEqual(self._boosted("1.18.2-forge-40.2.10", mods=99), ["-javaagent:" + os.path.join(self.mc, "vega-boost.jar"), "-Xmx1g"])

    def test_boost_stays_away_where_it_could_stop_the_game(self):
        for case in ({"mods": 99}, {"version": "fabric-loader-0.16.9-1.21.1"}, {"major": 8}, {"major": 16}, {"major": 25},
                     {"major": None}, {"java": "elsewhere/bin/java.exe"}):
            with self.subTest(case):
                self.tearDown(), self.setUp()
                self.assertEqual(self._boosted(**case), ["-Xmx1g"])

    def test_damaged_boost_copy_is_replaced_and_a_missing_one_is_harmless(self):
        copy = os.path.join(self.mc, "vega-boost.jar")
        _touch(copy, b"half")
        self.assertEqual(len(self._boosted()), 2)
        self.assertGreater(os.path.getsize(copy), 1000)
        with mock.patch("asset_paths.asset_path", return_value=os.path.join(self.mc, "none.jar")):
            self.assertEqual(self._boosted(), ["-Xmx1g"])
        os.remove(copy)
        with mock.patch("launch_pipeline.shutil.copyfile", side_effect=PermissionError):
            self.assertEqual(self._boosted(), ["-Xmx1g"])

    def test_launch_rejects_incomplete_profile(self):
        with self.assertRaises(ValueError):
            self.p.launch("p", {"path": self.game}, {})
        with self.assertRaises(ValueError):
            self.p.launch("p", {"version": "1.21.1"}, {})


from launch_flow import LaunchFlowMixin, ModScanThread  # noqa: E402


@unittest.skipUnless(os.name == "nt", "Windows registry")
class GpuPreferenceTests(unittest.TestCase):
    KEY = r"Software\VegaLauncherTests\UserGpuPreferences"  # never the real key

    def setUp(self):
        import winreg
        self.reg = winreg
        patcher = mock.patch("launch_pipeline.GPU_PREFERENCES_KEY", self.KEY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, r"Software\VegaLauncherTests")
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, self.KEY)
        winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY).Close()

    def _values(self):
        with self.reg.OpenKey(self.reg.HKEY_CURRENT_USER, self.KEY) as key:
            return dict(self.reg.EnumValue(key, i)[:2] for i in range(self.reg.QueryInfoKey(key)[1]))

    def test_launch_sets_high_performance(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = mock.Mock()
            backend.get_minecraft_command.return_value = ["C:/jre/bin/javaw.exe", "-version"]
            pipeline = GameLaunchPipeline(mc_dir=tmp, backend=backend)
            seen = []
            with mock.patch("launch_pipeline.subprocess.Popen",
                            side_effect=lambda *a, **k: seen.append(self._values()) or mock.Mock(pid=1)):
                pipeline.launch("p", {"version": "1.12.2", "path": tmp}, {})
        self.assertEqual(seen, [{r"C:\jre\bin\javaw.exe": "GpuPreference=2;"}])  # already set when Java starts

    def test_user_choice_is_kept(self):
        with self.reg.OpenKey(self.reg.HKEY_CURRENT_USER, self.KEY, 0, self.reg.KEY_WRITE) as key:
            self.reg.SetValueEx(key, r"c:\JRE\bin\javaw.exe", 0, self.reg.REG_SZ, "GpuPreference=1;")
        prefer_high_performance_gpu(r"C:\jre\bin\javaw.exe")
        self.assertEqual(self._values(), {r"c:\JRE\bin\javaw.exe": "GpuPreference=1;"})

    def test_bare_name_and_registry_error_are_harmless(self):
        prefer_high_performance_gpu("java")
        with mock.patch("winreg.CreateKeyEx", side_effect=PermissionError):
            prefer_high_performance_gpu(r"C:\jre\bin\javaw.exe")
        self.assertEqual(self._values(), {})


class _ActionBar:
    def __init__(self):
        self.play_btn = QPushButton("OYNA")
        self.progress = QProgressBar()


class _Host(LaunchFlowMixin, QMainWindow):
    def __init__(self, mc_dir):
        super().__init__()
        self.mc_dir = mc_dir
        self.settings = {"language": "tr"}
        self.profiles = {}
        self.ms_login = {"type": "offline", "name": "Steve"}
        self.action_bar = _ActionBar()
        self._active_threads = []
        self.launch_pipeline = GameLaunchPipeline(mc_dir=mc_dir, backend=_Backend())
        self.save_config = mock.Mock()
        self.install_engine_for_profile = mock.Mock()
        self._do_launch = mock.Mock()
        self._download_busy = mock.Mock(return_value=False)


class LaunchFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("tr")
        self.tmp = tempfile.TemporaryDirectory()
        self.mc = os.path.join(self.tmp.name, ".minecraft")
        self.w = _Host(self.mc)
        sound = mock.patch("launch_flow.ui_sound")
        self.sound = sound.start()
        self.addCleanup(sound.stop)
        self.java = mock.patch("java_provisioner.DEFAULT_JAVA_PROVISIONER.resolve_java_runtime",
                               return_value=(21, "C:/java/bin/javaw.exe"))
        self.java.start()
        self.scan = mock.patch.object(ModScanThread, "start", ModScanThread.run)  # answers at once
        self.scan.start()

    def tearDown(self):
        self.scan.stop()
        self.java.stop()
        self.w.deleteLater()
        self.tmp.cleanup()

    def _launching(self):
        self.w._is_launching = True
        self.w.action_bar.play_btn.setEnabled(False)
        self.w.action_bar.play_btn.setText("...")

    def _assert_play_restored(self):
        self.assertFalse(self.w._is_launching)
        self.assertTrue(self.w.action_bar.play_btn.isEnabled())
        self.assertEqual(self.w.action_bar.play_btn.text(), "OYNA")

    def test_token_thread_always_answers(self):
        from profile_dialogs import TokenValidationThread
        t = TokenValidationThread({"type": "msa"})
        got = []
        t.validation_finished.connect(got.append)
        with mock.patch("profile_dialogs.AuthenticationVault.is_network_available", return_value=True), \
             mock.patch("profile_dialogs.AuthenticationVault.validate_or_refresh_session",
                        side_effect=RuntimeError("vault broken")):
            t.run()
        self.assertEqual(got, [{"status": "error", "error_msg": "vault broken"}])

    def test_the_games_window_gets_the_modpacks_own_name(self):
        def window_name(version, **names):
            session = mock.Mock(version=version)
            with mock.patch.object(self.w.launch_pipeline, "launch", return_value=session), \
                    mock.patch("launch_flow.PlaytimeTrackerThread") as tracker, mock.patch("launch_flow.QTimer"):
                LaunchFlowMixin._do_launch(self.w, {}, version, self.mc, "p", {"path": self.tmp.name, **names})
            return tracker.call_args.kwargs["window_name"]
        self.assertEqual(window_name("neoforge-21.1.1", pack_name="DeceasedCraft", name="Ahmet'in oyunu"), "DeceasedCraft")
        self.assertEqual(window_name("fabric-loader-0.16.9-1.21.1", name="Imported  Pack"), "Imported Pack")
        self.assertEqual(window_name("1.20.1-forge-47.4.10", name=None), "")
        for plain in ("1.21.1", "1.20.1-OptiFine_HD_U_I6"):  # no modpack
            self.assertEqual(window_name(plain, name="Benim"), "")

    def test_old_minecraft_that_restarts_in_a_newer_java_gets_one(self):
        import json
        import zipfile
        prof = os.path.join(self.tmp.name, "prof")
        os.makedirs(os.path.join(prof, "mods"))
        os.makedirs(os.path.join(self.mc, "versions", "1.7.10"))
        _touch(os.path.join(self.mc, "versions", "1.7.10", "1.7.10.json"), b"{}")
        with zipfile.ZipFile(os.path.join(prof, "mods", "lwjgl3ify-3.1.0.jar"), "w") as jar:
            jar.writestr("me/eigenraven/lwjgl3ify/relauncher/RelauncherConfig.class", "x")
        config = os.path.join(prof, "config", "lwjgl3ify-relauncher.json")
        java8, java21, own = (os.path.join(self.tmp.name, n, "javaw.exe") for n in ("8", "21", "own"))
        for path in (java8, java21, own):
            _touch(path)
        pdata = {"version": "1.7.10", "path": prof, "ram": 5000}

        def play(modern):
            with mock.patch("java_provisioner.DEFAULT_JAVA_PROVISIONER.resolve_java_runtime",
                            side_effect=lambda mc_version, *a, **k: (21, modern) if mc_version == "1.21.1" else (8, java8)):
                self.w._continue_launch("p", pdata)
            if os.path.exists(config):
                with open(config, encoding="utf-8") as f:
                    return json.load(f)

        self.w._download_temurin_and_continue = mock.Mock()
        with mock.patch("launch_flow.QMessageBox.question", return_value=QMessageBox.Yes):
            self.assertIsNone(play(None))
        self.assertEqual(self.w._download_temurin_and_continue.call_args.args[2], 21)
        self.w._do_launch.assert_not_called()

        data = play(java21)
        self.assertEqual((data["javaInstallationsCache"], data["javaInstallation"]), ([java21], 0))
        self.assertEqual((data["maxMemoryMB"], data["forwardLogs"], data["hideSettingsOnLaunch"]), (5000, True, True))
        # the mod does not hand these on to the second Java
        safe_log = "-Dlog4j.configurationFile=" + os.path.join(self.mc, "assets", "log_configs", "client-1.7.xml")
        english = ["-Duser.language=en", "-Duser.country=US"]
        self.assertEqual(data["customOptions"], [safe_log, "-Xmx5000m", "-Xms5000m", *english])
        options = self.w._do_launch.call_args.args[0]
        self.assertEqual((options["executablePath"], options["jvmArguments"]), (java8, ["-Xmx3072m", "-Duser.language=en", "-Duser.country=US", "-Xms256m"]))

        # Another Java and JVM arguments in the launcher's settings reach the game; what the player typed in the mod stays
        java25 = os.path.join(self.tmp.name, "25", "javaw.exe")
        _touch(java25)
        data.update(hideSettingsOnLaunch=False, customOptions=["-Dx=1", *data["customOptions"], "-Dy=2"])
        with open(config, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertEqual(play(java21)["hideSettingsOnLaunch"], False)
        self.w.settings["jvm_args"] = "-Xmx7G -XX:+UseZGC"
        data = play(java25)
        self.assertEqual((data["javaInstallationsCache"], data["javaInstallation"]), ([java25, java21], 0))
        self.assertEqual(data["customOptions"], ["-Dx=1", "-Dy=2", safe_log, *english, "-Xmx7G", "-XX:+UseZGC"])
        self.assertEqual(data["garbageCollector"], "Custom")  # two collectors: Java would not start
        self.w.settings["jvm_args"] = ""
        self.assertEqual(play(java21)["customOptions"], ["-Dx=1", "-Dy=2", safe_log, "-Xmx5000m", "-Xms5000m", *english])

        data = play(java21)
        data.update(javaInstallationsCache=[java21, own], javaInstallation=1, hideSettingsOnLaunch=False)
        with open(config, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertEqual(play(java21), data)  # the player's own choice stays
        self.assertEqual(play(own), data)
        self.assertEqual(play(java21), data)  # also after the settings named the same Java for a while
        os.remove(own)
        self.assertEqual(play(java21)["javaInstallationsCache"][0], java21)
        with open(config, "w", encoding="utf-8") as f:
            f.write('{"javaInstallation": null}')
        self.assertEqual(play(java21)["javaInstallationsCache"], [java21])  # a damaged file does not stop the game

    def test_download_before_play_ends_in_play_error_or_cancel(self):
        import time
        from PySide6.QtCore import QThread, QTimer, Signal
        from PySide6.QtWidgets import QProgressDialog

        class Download(QThread):  # the signals of JavaDownloadThread
            progress_val, progress_status, download_finished = Signal(int, int), Signal(str), Signal(bool, str)
            answer, waits = (True, "java"), False

            def __init__(self, parent=None, **_):
                super().__init__(parent)
                self._is_cancelled = False

            def cancel(self):
                self._is_cancelled = True

            def run(self):
                self.progress_status.emit("half")
                self.progress_val.emit(5, 10)
                while self.waits and not self._is_cancelled:
                    time.sleep(0.01)
                self.download_finished.emit(*self.answer)

        self.w._continue_launch = mock.Mock()
        bar = self.w.action_bar

        def play(cancel=False, **how):
            self._launching()
            seen = []

            def look():
                dlg = self.w.findChildren(QProgressDialog)[-1]
                seen.append((dlg.labelText(), dlg.value(), bar.progress.value(), bar.play_btn.text()))
                dlg.findChild(QPushButton).click()

            with mock.patch("java_provisioner.JavaDownloadThread", type("D", (Download,), how)), \
                    mock.patch("launch_flow.QMessageBox.critical") as told:
                if cancel:
                    QTimer.singleShot(200, look)
                self.w._download_temurin_and_continue("p", {}, 21)
                for thread in self.w._active_threads:
                    thread.wait()
                self.app.processEvents()  # a cancelled window closes before its thread has answered
            self.assertTrue(bar.progress.isHidden())
            return seen, told.call_count

        self.assertEqual(play(), ([], 0))
        self.w._continue_launch.assert_called_once_with("p", {})
        self.assertEqual(play(answer=(False, "disk full")), ([], 1))
        self._assert_play_restored()
        self.assertEqual(play(cancel=True, waits=True), ([("half", 50, 50, "İndiriliyor...")], 0))
        self._assert_play_restored()
        self.assertEqual(self.w.statusBar().currentMessage(), "Java indirmesi iptal edildi.")
        self.w._continue_launch.assert_called_once()

    def test_offline_probe_runs_in_token_thread(self):
        from profile_dialogs import TokenValidationThread
        t = TokenValidationThread({"type": "msa"})
        got = []
        t.validation_finished.connect(got.append)
        with mock.patch("profile_dialogs.AuthenticationVault.is_network_available", return_value=False), \
             mock.patch("profile_dialogs.AuthenticationVault.validate_or_refresh_session") as validate:
            t.run()
        self.assertEqual(got, [{"status": "offline"}])
        validate.assert_not_called()

    def test_failed_validation_restores_play_and_explains(self):
        self._launching()
        self.w._on_token_validated({"status": "error", "error_msg": "vault broken"}, "p", {})
        self._assert_play_restored()
        self.assertIn("vault broken", self.w.statusBar().currentMessage())
        self.sound.assert_called_once_with("error")

    def test_account_changed_during_validation_stays_changed(self):
        checked = {"name": "Old", "id": "1", "type": "ms", "refresh_token": "r"}
        answer = {"status": "ok", "refreshed_login": {"name": "Old", "id": "1", "access_token": "new"}}
        self.w._token_val_thread = mock.Mock(ms_login=checked)
        self.w.save_config = mock.Mock()
        self.w._continue_launch = mock.Mock()
        for now in ({}, {"name": "Other", "id": "2"}):
            self._launching()
            self.w.ms_login = dict(now)
            self.w._on_token_validated(answer, "p", {})
            self.assertEqual(self.w.ms_login, now)
            self._assert_play_restored()
        self.w.save_config.assert_not_called()
        self.w._continue_launch.assert_not_called()
        self.w.ms_login = checked
        self.w._on_token_validated(answer, "p", {})
        self.assertEqual(checked["access_token"], "new")
        self.w._continue_launch.assert_called_once()

    def test_play_is_ignored_while_launching(self):
        self.w._is_launching = True
        with mock.patch.object(self.w, "get_selected_profile", create=True) as sel:
            self.w.on_play()
        sel.assert_not_called()

    def test_offline_account_launches_installed_vanilla(self):
        _touch(os.path.join(self.mc, "versions", "1.21.1", "1.21.1.json"))
        pdata = {"version": "1.21.1", "path": os.path.join(self.tmp.name, "p")}
        self.w.get_selected_profile = mock.Mock(return_value=("p", pdata))
        self.w.on_play()
        options, version = self.w._do_launch.call_args.args[:2]
        self.assertEqual(version, "1.21.1")
        self.assertEqual(options["username"], "Steve")

    def test_loader_profile_uses_installed_engine(self):
        _touch(os.path.join(self.mc, "versions", "fabric-loader-0.16.10-1.21.1", "fabric-loader-0.16.10-1.21.1.json"))
        self.w._find_installed_engine_version = lambda mc, loader: __import__("runtime_provisioner").RuntimeProvisioner(
            mc_dir=self.mc).find_installed_loader_version(mc, loader)
        self._launching()
        self.w._continue_launch("p", {"version": "1.21.1", "loader": "fabric", "path": self.tmp.name})
        self.assertEqual(self.w._do_launch.call_args.args[1], "fabric-loader-0.16.10-1.21.1")

    def test_outdated_loader_triggers_auto_upgrade_before_launch(self):
        import zipfile
        _touch(os.path.join(self.mc, "versions", "neoforge-21.1.267", "neoforge-21.1.267.json"))
        mods = os.path.join(self.tmp.name, "prof", "mods")
        os.makedirs(mods)
        with zipfile.ZipFile(os.path.join(mods, "createdeco.jar"), "w") as z:
            z.writestr("META-INF/neoforge.mods.toml",
                       '[[mods]]\nmodId="createdeco"\nversion="2.2.0"\n'
                       '[[dependencies.createdeco]]\nmodId="neoforge"\ntype="required"\nversionRange="[21.1.268,)"\n')
        self.w._find_installed_engine_version = lambda mc, loader: __import__("runtime_provisioner").RuntimeProvisioner(
            mc_dir=self.mc).find_installed_loader_version(mc, loader)
        self._launching()
        with mock.patch.object(self.w, "_upgrade_loader_and_launch") as upg:
            self.w._continue_launch("p", {"version": "1.21.1", "loader": "neoforge", "path": os.path.join(self.tmp.name, "prof")})
        upg.assert_called_once()
        self.assertEqual(upg.call_args.args[3:6], ("neoforge-21.1.267", "neoforge", ("createdeco", "[21.1.268,)")))
        self.w._do_launch.assert_not_called()

    def test_loader_no_build_can_satisfy_is_installed_only_once(self):
        ids = {"47.4.32": "1.20.1-forge-47.4.32", "47.4.40": "1.20.1-forge-47.4.40"}
        for v in ids.values():
            _touch(os.path.join(self.mc, "versions", v, f"{v}.json"))
        pdata = {"version": ids["47.4.32"], "loader": "forge", "path": self.tmp.name}
        self.w.profiles = {"p": pdata}
        self.w.save_config = mock.Mock()
        needed = ("wrongmc", "[48,)")  # a jar for another Minecraft version
        thread = mock.Mock(_is_cancelled=False)
        with mock.patch("launch_flow.RuntimeInstallThread", return_value=thread) as install, \
             mock.patch("launch_flow.QProgressDialog"), \
             mock.patch("mod_compat.loader_upgrade_needed", return_value=needed):
            self._launching()
            self.w._continue_launch("p", self.w.profiles["p"])
            thread.task_finished.connect.call_args.args[0](True, ids["47.4.32"])
            self.assertEqual(self.w._do_launch.call_count, 1)
            self._launching()
            self.w._continue_launch("p", self.w.profiles["p"])
            self.assertEqual((install.call_count, self.w._do_launch.call_count), (1, 2))
            self.w.profiles["p"]["version"] = ids["47.4.40"]  # another build: worth one more try
            self._launching()
            self.w._continue_launch("p", self.w.profiles["p"])
            self.assertEqual(install.call_count, 2)

    def test_mod_scan_runs_off_the_gui_thread(self):
        import threading
        import time
        self.scan.stop()
        self.addCleanup(self.scan.start)
        _touch(os.path.join(self.mc, "versions", "1.21.1", "1.21.1.json"))
        ran_in = []
        with mock.patch("mod_manager.relocate_misplaced_packs", side_effect=lambda p: ran_in.append(threading.get_ident()) or []):
            self._launching()
            self.w._continue_launch("p", {"version": "1.21.1", "path": self.tmp.name})
            self.w._do_launch.assert_not_called()
            deadline = time.monotonic() + 10
            while not self.w._do_launch.called and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
        self.w._do_launch.assert_called_once()
        self.assertNotEqual(ran_in, [threading.get_ident()])
        self.w.mod_scan_thread.wait()

    def test_failed_or_late_mod_scan(self):
        with mock.patch("mod_manager.relocate_misplaced_packs", side_effect=RuntimeError("disk gone")), \
             mock.patch("launch_flow.QMessageBox.critical") as told:
            self._launching()
            self.w._continue_launch("p", {"version": "1.21.1", "path": self.tmp.name})
        self.assertIn("disk gone", told.call_args.args[2])
        self._assert_play_restored()
        _touch(os.path.join(self.mc, "versions", "1.21.1", "1.21.1.json"))
        self.w._is_closing = True  # the answer arrives while the window closes
        self.w._continue_launch("p", {"version": "1.21.1", "path": self.tmp.name})
        self.w._do_launch.assert_not_called()

    def test_missing_loader_engine_offers_install_of_real_loader(self):
        self._launching()
        pdata = {"version": "fabric-loader-0.16.10-1.21.1", "loader": "vanilla", "path": self.tmp.name}
        with mock.patch("launch_flow.QMessageBox.question", return_value=QMessageBox.Yes):
            self.w._continue_launch("p", pdata)
        self.w.install_engine_for_profile.assert_called_once_with("p", "1.21.1", "fabric", "0.16.10")  # the very build
        self.w._do_launch.assert_not_called()
        self._assert_play_restored()

    def test_declined_java_download_restores_play(self):
        self.java.stop()
        with mock.patch("java_provisioner.DEFAULT_JAVA_PROVISIONER.resolve_java_runtime", return_value=(17, None)), \
             mock.patch("launch_flow.QMessageBox.question", return_value=QMessageBox.No):
            self._launching()
            self.w._continue_launch("p", {"version": "1.20.1", "path": self.tmp.name})
        self.java.start()
        self._assert_play_restored()
        self.w._do_launch.assert_not_called()

    def test_java_a_fabric_mod_asks_for_is_used(self):
        import zipfile
        engine = "fabric-loader-0.16.10-1.20.4"
        _touch(os.path.join(self.mc, "versions", engine, f"{engine}.json"))
        mods = os.path.join(self.tmp.name, "mods")
        os.makedirs(mods)
        with zipfile.ZipFile(os.path.join(mods, "m.jar"), "w") as z:
            z.writestr("fabric.mod.json", '{"id": "m", "depends": {"java": ">=21"}}')
        self.java.stop()
        with mock.patch("java_provisioner.DEFAULT_JAVA_PROVISIONER.resolve_java_runtime", return_value=(21, "j21")) as resolve:
            self._launching()
            self.w._continue_launch("p", {"version": engine, "loader": "fabric", "path": self.tmp.name})
        self.java.start()
        self.assertEqual(resolve.call_args.kwargs["min_major"], 21)
        self.w._do_launch.assert_called_once()

    def test_play_waits_for_a_running_pack_install(self):
        self.w.get_selected_profile = lambda: ("p", {"path": "x"})
        self.w._download_busy.return_value = True
        self.w._continue_launch = mock.Mock()
        self.w.on_play()
        self.w._continue_launch.assert_not_called()
        self._assert_play_restored()

    def test_play_waits_for_a_running_mod_update(self):
        self.w.get_selected_profile = lambda: ("p", {"path": "x"})
        self.w.installed_mods_panel = mock.Mock(is_updating_mods=mock.Mock(return_value=True))
        self.w._continue_launch = mock.Mock()
        with mock.patch("launch_flow.QMessageBox.information") as told:
            self.w.on_play()
        told.assert_called_once()
        self.w._continue_launch.assert_not_called()
        self.assertFalse(self.w._is_launching)


class EngineInstallDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("tr")
        self.main = mock.Mock(settings={"language": "tr"}, mc_dir="C:/mc", _api_threads=[])

    def test_offers_only_supported_loaders(self):
        from engine_installer import EngineInstallDialog
        d = EngineInstallDialog({"name": "P", "version": "1.20.1", "loader": "neoforge"}, "p", self.main)
        items = [d.engine_combo.itemText(i) for i in range(d.engine_combo.count())]
        self.assertEqual(items, ["Fabric", "Forge", "Quilt", "OptiFine"])
        self.assertEqual(d.engine_combo.currentText(), "Forge")
        d.deleteLater()

    def test_quilt_profile_keeps_quilt_selected(self):
        from engine_installer import EngineInstallDialog
        d = EngineInstallDialog({"name": "P", "version": "quilt-loader-0.26.0-1.20.1", "loader": "quilt"}, "p", self.main)
        self.assertEqual(d.engine_combo.currentText(), "Quilt")
        d.deleteLater()

    def test_install_runs_runtime_thread_and_saves_result(self):
        from engine_installer import EngineInstallDialog
        d = EngineInstallDialog({"name": "P", "version": "1.21.1", "loader": "fabric"}, "p", self.main)
        with mock.patch("engine_installer.RuntimeInstallThread") as thread_cls:
            d.start_install()
        spec = thread_cls.call_args.args[0]
        self.assertEqual((spec.mc_version, spec.loader), ("1.21.1", "fabric"))
        self.assertEqual(thread_cls.call_args.kwargs["mc_dir"], "C:/mc")
        self.assertFalse(d.install_btn.isEnabled())
        with mock.patch("engine_installer.QMessageBox.information"):
            d.on_install_finished(True, "fabric-loader-0.16.10-1.21.1")
        self.main.update_profile_runtime.assert_called_once_with("p", "fabric-loader-0.16.10-1.21.1", "fabric")
        d.deleteLater()

    def test_cancel_stops_a_running_install_and_the_window_can_be_used_again(self):
        from engine_installer import EngineInstallDialog
        for finished_anyway in (False, True):  # the install may end just before it sees Cancel
            with self.subTest(finished_anyway=finished_anyway), \
                    mock.patch("engine_installer.RuntimeInstallThread") as thread_cls, \
                    mock.patch("engine_installer.QMessageBox") as box, mock.patch("sound_manager.SoundManager.get_instance"):
                d = EngineInstallDialog({"name": "P", "version": "1.21.1", "loader": "fabric"}, "p", self.main)
                self.addCleanup(d.deleteLater)
                d.show()
                d.start_install()
                d.reject()  # Esc or the X must not throw a long install away
                thread_cls.return_value.cancel.assert_not_called()
                box.warning.assert_called_once()
                d.cancel_btn.click()
                thread_cls.return_value.cancel.assert_called_once()
                self.assertFalse(d.cancel_btn.isEnabled())
                self.assertTrue(d.isVisible())  # until the installer has really stopped
                d.on_install_finished(finished_anyway, "fabric-loader-0.16.10-1.21.1")
                box.critical.assert_not_called()  # cancelling is no error
                self.main.update_profile_runtime.assert_not_called()
                self.assertTrue(d.install_btn.isEnabled() and d.cancel_btn.isEnabled() and d.engine_combo.isEnabled())
                self.assertEqual((d.cancel_btn.text(), d.status_lbl.text()), ("İptal", "Kurulum iptal edildi."))
                d.start_install()
                d.on_install_finished(False, "no net")  # the next failure is a real one again
                box.critical.assert_called_once()
                d.cancel_btn.click()  # nothing is running: closes the window
                self.assertFalse(d.isVisible())

    def test_runtime_install_thread_reports_result(self):
        from runtime_provisioner import RuntimeInstallThread, RuntimeSpec
        prov = mock.Mock()
        prov.install_client_runtime.side_effect = lambda spec, **kw: (kw["on_progress"](40, 100, "half"), "1.21.1")[1]
        t = RuntimeInstallThread(RuntimeSpec("1.21.1"), mc_dir="C:/mc", provisioner=prov)
        vals, texts, done = [], [], []
        t.progress_val.connect(vals.append)
        t.progress_update.connect(texts.append)
        t.task_finished.connect(lambda ok, msg: done.append((ok, msg)))
        t.run()
        self.assertEqual((vals, texts, done), ([40, 100], ["half"], [(True, "1.21.1")]))
        prov.install_client_runtime.side_effect = RuntimeError("no net")
        t.run()
        self.assertEqual(done[-1], (False, "no net"))


if __name__ == "__main__":
    unittest.main()
