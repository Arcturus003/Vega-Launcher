import os
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QProgressDialog  # noqa: E402

import java_provisioner  # noqa: E402
from java_provisioner import JavaProvisioner, is_java_executable_name, swap_in_dir  # noqa: E402
from launch_pipeline import GameLaunchPipeline  # noqa: E402


class JavaPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_only_java_executables_are_run(self):
        self.assertTrue(is_java_executable_name(r"C:\jdk\bin\javaw.exe"))
        self.assertFalse(is_java_executable_name(r"C:\Windows\notepad.exe"))
        notepad = os.path.join(self.tmp.name, "notepad.exe")
        open(notepad, "w").close()
        prov = JavaProvisioner()
        with mock.patch.object(prov, "is_java_compatible", return_value=True) as check, \
             mock.patch.object(prov, "find_portable_temurin", return_value=None), \
             mock.patch.object(prov, "find_mojang_runtime", return_value=None), \
             mock.patch.object(prov, "find_system_compatible_java", return_value=None):
            _major, path = prov.resolve_java_runtime("1.21.1", self.tmp.name, custom_java=notepad)
        self.assertNotEqual(path, notepad)
        self.assertNotIn(notepad, [c.args[0] for c in check.call_args_list])  # never executed

    def test_jdk_folder_is_not_used_as_executable(self):
        opts = GameLaunchPipeline(mc_dir=self.tmp.name).build_launch_options(
            {"name": "x", "uuid": "0", "token": "0"}, self.tmp.name, java_path=self.tmp.name)
        self.assertNotIn("executablePath", opts)


class SwapDirTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.final = os.path.join(self.tmp.name, "temurin-21")
        self.new = self.final + ".partial"
        for d, name in ((self.final, "old.txt"), (self.new, "new.txt")):
            os.makedirs(d)
            open(os.path.join(d, name), "w").close()

    def test_swap_replaces_folder(self):
        swap_in_dir(self.new, self.final)
        self.assertEqual(os.listdir(self.final), ["new.txt"])
        self.assertFalse(os.path.exists(self.final + ".old"))

    def test_failed_swap_keeps_old_jdk(self):
        real_replace = os.replace
        def flaky(src, dst):
            if src == self.new:
                raise PermissionError("in use")
            return real_replace(src, dst)
        with mock.patch.object(java_provisioner.os, "replace", side_effect=flaky):
            with self.assertRaises(PermissionError):
                swap_in_dir(self.new, self.final)
        self.assertEqual(os.listdir(self.final), ["old.txt"])


class _Download(QThread):
    download_finished = Signal(bool, str)
    progress_status = Signal(str)
    progress_val = Signal(int, int)
    instances = []

    def __init__(self, release=None, **kw):
        super().__init__()
        self.release = release or threading.Event()
        self._is_cancelled = False
        _Download.instances.append(self)

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        self.release.wait(5)


class SettingsWindowTests(unittest.TestCase):
    """The real window on a temp data dir; the user's launcher_config.json is never touched."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        import main
        with mock.patch.object(main.QTimer, "singleShot"):
            cls.w = main.VegaLauncher(data_dir=cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.w._is_closing = True
        cls.w.deleteLater()
        QApplication.processEvents()
        cls.tmp.cleanup()

    def test_apply_ram_keeps_selected_profile(self):
        w = self.w
        for pid in ("a", "b"):
            w.profile_session.create_profile(pid, {"name": pid.upper(), "ram": 2048, "version": "1.21.1",
                                                   "path": os.path.join(self.tmp.name, "profiles", pid)},
                                             w.ms_login, w.settings)
        w.refresh_profile_list()
        w.profile_list.setCurrentItem(w._get_profile_item("b"))
        w.spin_default_ram.setValue(6144)
        with mock.patch("settings_page.QMessageBox.information"):
            w._apply_ram_to_all_profiles()
        self.assertEqual(w.get_selected_profile()[0], "b")
        self.assertEqual({p["ram"] for p in w.profiles.values()}, {6144})

    def test_second_java_download_waits_for_the_first(self):
        _Download.instances.clear()
        with mock.patch("java_provisioner.JavaDownloadThread", _Download), \
             mock.patch.object(QProgressDialog, "exec", lambda dlg: None):
            self.w._install_temurin_manual(21)
            self.w._install_temurin_manual(21)
        self.assertEqual(len(_Download.instances), 1)
        _Download.instances[0].release.set()
        self.assertTrue(_Download.instances[0].wait(5000))

    def test_updater_threads_are_stopped_on_close(self):
        th = _Download()
        th.start()
        self.w._app_updater = mock.Mock(_threads=[th])
        stopped = []
        with mock.patch("main.park_thread", lambda t, *s: stopped.append(t)), \
             mock.patch.object(th, "wait", return_value=False):
            self.w.closeEvent(mock.Mock())
        self.assertIn(th, stopped)
        th.release.set()
        self.assertTrue(QThread.wait(th, 5000))


if __name__ == "__main__":
    unittest.main()
