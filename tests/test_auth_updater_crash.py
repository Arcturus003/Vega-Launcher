import os
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402
import app_updater  # noqa: E402
from auth_vault import AuthenticationVault  # noqa: E402
from auth_window import create_offline_account, extract_auth_code  # noqa: E402
from crash_analyzer import CrashAnalyzer  # noqa: E402


def _write(path, text, age=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    t = time.time() - age
    os.utime(path, (t, t))


class CrashFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_old_jvm_crash_does_not_hide_new_crashes(self):
        _write(os.path.join(self.root, "hs_err_pid1.log"), "SIGSEGV", age=86400)
        crash = os.path.join(self.root, "crash-reports", "crash-1.txt")
        _write(crash, "---- Minecraft Crash Report ----")
        self.assertEqual(CrashAnalyzer.find_latest_crash_file(self.root, prefer_crash=True), (crash, True))

    def test_fresh_jvm_crash_wins(self):
        _write(os.path.join(self.root, "logs", "latest.log"), "log", age=60)
        hs = os.path.join(self.root, "hs_err_pid2.log")
        _write(hs, "SIGSEGV")
        self.assertEqual(CrashAnalyzer.find_latest_crash_file(self.root), (hs, True))

    def test_crash_report_keeps_the_exception_at_the_top(self):
        body = "java.lang.UnsupportedClassVersionError: class file version 69.0\n" + "\tMod list entry\n" * 2000
        _write(os.path.join(self.root, "crash-reports", "crash-1.txt"), body)
        report = CrashAnalyzer.analyze_profile(self.root, exit_code=1, lang="en")
        self.assertIn("Java 25", report.diagnosis)

    def test_sanitize_log(self):
        raw = (r"C:\Users\Eymen Acar\AppData C:/Users/eymen/.minecraft /home/bob/x "
               '--accessToken=abc.def "refresh_token": "M.R3_x" --uuid 0123456789abcdef0123456789abcdef')
        clean = CrashAnalyzer.sanitize_log(raw)
        for secret in ("Eymen", "eymen", "bob", "abc.def", "M.R3_x", "0123456789abcdef"):
            self.assertNotIn(secret, clean)
        self.assertIn(r"C:\Users\<user>\AppData", clean)
        self.assertIn("C:/Users/<user>/.minecraft", clean)


class _Resp:
    def __init__(self, status):
        self.status_code = status


class AuthTests(unittest.TestCase):
    login = {"type": "msa", "name": "Steve", "access_token": "tok", "refresh_token": "ref"}

    def _validate(self, login, status=None, error=None, refresh=None):
        http = mock.Mock()
        if error:
            http.get.side_effect = error
        else:
            http.get.return_value = _Resp(status)
        with mock.patch.object(AuthenticationVault, "unprotect_account_for_runtime", side_effect=lambda d: d):
            return AuthenticationVault.validate_or_refresh_session(login, transport=http, refresh_fn=refresh)

    def test_valid_token(self):
        self.assertEqual(self._validate(self.login, 200)["status"], "ok")

    def test_expired_token_refreshes(self):
        fresh = {"access_token": "new"}
        res = self._validate(self.login, 401, refresh=lambda *a: fresh)
        self.assertEqual((res["status"], res["new_data"]), ("ok", fresh))

    def test_rejected_refresh_needs_login(self):
        def refresh(*a):
            raise ValueError("invalid_grant")
        self.assertEqual(self._validate(self.login, 401, refresh=refresh)["status"], "need_login")

    def test_offline_and_network_errors(self):
        self.assertEqual(self._validate(create_offline_account("Alex"), 500)["status"], "ok")
        self.assertEqual(self._validate(self.login, error=OSError("unreachable"))["status"], "network_error")

    def test_offline_account_and_auth_code(self):
        acct = create_offline_account(" Alex ")
        self.assertEqual((acct["name"], acct["type"], len(acct["id"])), ("Alex", "offline", 32))
        self.assertEqual(acct, create_offline_account("Alex"))  # same name, same UUID (keeps world data)
        self.assertEqual(extract_auth_code("https://login.live.com/oauth20_desktop.srf?code=M.C5_BAY.2.U.ab-c&lc=1"),
                         "M.C5_BAY.2.U.ab-c")
        self.assertIsNone(extract_auth_code("hello world"))


class UpdaterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        i18n.set_language("en")

    def test_versions(self):
        self.assertEqual(app_updater.parse_version("v2.0.7"), (2, 0, 7))
        self.assertTrue(app_updater.is_newer("v2.1", "2.0.7"))
        self.assertFalse(app_updater.is_newer("v2.0.7", "2.0.7"))
        self.assertFalse(app_updater.is_newer("garbage", "2.0.7"))

    @unittest.skipUnless(os.name == "nt", "ShellExecuteW")
    def test_declined_uac_is_not_asked_twice(self):
        with mock.patch("ctypes.windll.shell32.ShellExecuteW", return_value=5) as shell:
            self.assertFalse(app_updater.launch_installer("setup.exe"))
        self.assertEqual(shell.call_count, 1)

    def test_cancelled_download_never_installs(self):
        up = app_updater.AppUpdater(None, "2.0.7")
        dlg = mock.Mock()
        dlg.wasCanceled.return_value = True
        up._progress_dialog = dlg
        with mock.patch.object(app_updater, "launch_installer") as launch, \
             mock.patch.object(app_updater.QMessageBox, "warning") as warn:
            up._on_download_finished(True, "setup.exe")  # Cancel raced the last chunk
        launch.assert_not_called()
        warn.assert_not_called()


class _Blocking(QThread):
    preview_loaded = Signal(str, bytes)
    finished_login = Signal(bool, object, str)

    def __init__(self, release):
        super().__init__()
        self.release = release

    def run(self):
        self.release.wait(5)


class AuthDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_closing_during_login_keeps_worker_alive(self):
        import ui_components
        from auth_window import AccountLoginDialog
        d = AccountLoginDialog()
        release = threading.Event()
        worker = _Blocking(release)
        worker.setParent(d)
        worker.start()
        d._login_worker = worker
        d.reject()
        self.assertIsNone(worker.parent())
        self.assertIn(worker, ui_components._PARKED_THREADS)
        d.deleteLater()
        QApplication.processEvents()
        release.set()
        self.assertTrue(worker.wait(5000))


if __name__ == "__main__":
    unittest.main()
