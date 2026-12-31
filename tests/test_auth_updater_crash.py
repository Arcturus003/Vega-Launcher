import os
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402
import app_updater  # noqa: E402
from auth_vault import AuthenticationVault  # noqa: E402
import auth_vault  # noqa: E402
from auth_window import LoginWorkerThread, create_offline_account  # noqa: E402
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
        self.assertEqual(CrashAnalyzer.find_latest_crash_file(self.root, since=time.time() - 60), (crash, True))

    def test_fresh_jvm_crash_wins(self):
        _write(os.path.join(self.root, "logs", "latest.log"), "log", age=60)
        hs = os.path.join(self.root, "hs_err_pid2.log")
        _write(hs, "SIGSEGV")
        self.assertEqual(CrashAnalyzer.find_latest_crash_file(self.root), (hs, True))

    def test_the_needed_java_is_named_for_every_class_version(self):
        for version, java in (("52.0", "Java 8"), ("55.0", "Java 11"), ("66.0", "Java 22"), ("69.0", "Java 25")):
            report = CrashAnalyzer.analyze_text(f"UnsupportedClassVersionError: (class file version {version}), up to 51.0", lang="en")
            self.assertIn(f"{java} ", report.suggested_action)

    def test_crash_report_keeps_the_exception_at_the_top(self):
        body = "java.lang.UnsupportedClassVersionError: class file version 69.0\n" + "\tMod list entry\n" * 2000
        _write(os.path.join(self.root, "crash-reports", "crash-1.txt"), body)
        report = CrashAnalyzer.analyze_profile(self.root, exit_code=1, lang="en")
        self.assertIn("Java 25", report.diagnosis)

    def test_old_report_does_not_blame_a_mod_for_todays_crash(self):
        _write(os.path.join(self.root, "crash-reports", "old.txt"), "MixinApplyError sodium.mixins.json", age=86400)
        _write(os.path.join(self.root, "logs", "latest.log"), "java.lang.OutOfMemoryError: Java heap space")
        report = CrashAnalyzer.analyze_profile(self.root, exit_code=1, lang="en", since=time.time() - 60)
        self.assertEqual(report.title, "Out of Memory (RAM)")

    def test_missing_dependency_needs_the_loaders_wording(self):
        def title(text):
            return CrashAnalyzer.analyze_text(text, lang="en").title
        for text in ("Mod 'Sodium' (sodium) 0.5 requires version 0.90 or later of fabric-api, which is missing!",
                     "Mod 'A' (a) 1 requires any version of b, which is missing!",
                     "Mod create requires flywheel 0.6.9 or above",
                     "Missing or unsupported mandatory dependencies:\n\tMod ID: 'flywheel', Requested by: 'create'"):
            self.assertEqual(title(text), "Missing Mod Dependency", text)
        self.assertEqual(title("This option requires a restart\nEXCEPTION_ACCESS_VIOLATION"), "JVM / Native Crash")

    def test_culprit_is_matched_by_exact_mod_id(self):
        def jar(name, mod_id):
            with zipfile.ZipFile(os.path.join(self.root, "mods", name), "w") as z:
                z.writestr("fabric.mod.json", '{"id": "%s"}' % mod_id)
        os.makedirs(os.path.join(self.root, "mods"))
        jar("createaddition-1.jar", "createaddition")
        text = "MixinApplyError: Mixin [create.mixins.json:X] failed"
        self.assertFalse(CrashAnalyzer.analyze_text(text, profile_root=self.root).can_auto_fix)
        jar("zz-6.jar", "create")
        self.assertEqual(CrashAnalyzer.analyze_text(text, profile_root=self.root).culprit_file, "zz-6.jar")
        _write(os.path.join(self.root, "mods", "iris-fabric-1.7.jar"), "no metadata")
        self.assertEqual(CrashAnalyzer.analyze_text(text.replace("create", "iris"), profile_root=self.root).culprit_file,
                         "iris-fabric-1.7.jar")

    def test_mixin_culprit_comes_from_the_failing_line(self):
        os.makedirs(os.path.join(self.root, "mods"))
        for mod_id in ("innocent", "broken", "oculus"):
            with zipfile.ZipFile(os.path.join(self.root, "mods", mod_id + "-1.jar"), "w") as z:
                z.writestr("fabric.mod.json", '{"id": "%s"}' % mod_id)
        harmless = "[main/WARN]: Reference map 'innocent.refmap.json' for innocent.mixins.json could not be read.\n"
        error = ("MixinTransformerError: An unexpected critical error was encountered\n"
                 "Caused by: MixinApplyError: Mixin [{0}:Foo] from phase [DEFAULT] in config [{0}] FAILED during APPLY\n")
        for config, jar in (("broken.mixins.json", "broken-1.jar"), ("mixins.oculus.json", "oculus-1.jar"),
                            ("broken.mixins.common.json", "broken-1.jar"), ("mixins.oculus.compat.json", "oculus-1.jar")):
            report = CrashAnalyzer.analyze_text(harmless + error.format(config), profile_root=self.root)
            self.assertEqual((report.culprit_file, report.can_auto_fix), (jar, True), config)
        unnamed = CrashAnalyzer.analyze_text(harmless + "MixinTransformerError: error from phase x", profile_root=self.root, lang="en")
        self.assertEqual((unnamed.title, unnamed.can_auto_fix), ("Mixin Conflict: Unknown Mod", False))
        self.assertNotIn("button", unnamed.suggested_action)

    def test_heap_dump_flag_is_not_out_of_memory(self):
        def title(text):
            return CrashAnalyzer.analyze_text(text, lang="en").title
        flags = "\n\tJVM Flags: 1 total; -XX:+HeapDumpOnOutOfMemoryError"
        self.assertEqual(title("java.lang.NullPointerException: x" + flags), "Game Crash Detected")
        self.assertEqual(title("java.lang.OutOfMemoryError: Metaspace" + flags), "Out of Memory (RAM)")

    def test_crash_window_colors_levels_and_opens_reports_at_the_top(self):
        from crash_analyzer import VegaCrashDetectiveModal
        app = QApplication.instance() or QApplication([])
        raw = "[main/INFO]: a\n[Render thread/WARN]: b\n[Render thread/ERROR]: c\n[main/FATAL]: d\n" + "x\n" * 500
        for name, at_top in (("crash-1.txt", True), ("latest.log", False)):
            dlg = VegaCrashDetectiveModal(CrashAnalyzer.analyze_text(raw, log_file_path=name, lang="en"), lang="en")
            dlg.tabs.setCurrentIndex(1)
            dlg.show()
            app.processEvents()
            dlg._populate_highlighted_log(raw)
            colors, block = [], dlg.log_text_edit.document().firstBlock()
            for _ in range(4):
                colors.append(block.begin().fragment().charFormat().foreground().color().name())
                block = block.next()
            self.assertEqual(colors, ["#94a3b8", "#fbbf24", "#ef4444", "#ef4444"])
            bar = dlg.log_text_edit.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            self.assertEqual(bar.value(), 0 if at_top else bar.maximum(), name)
            dlg.close()

    def test_sanitize_log_old_session_line(self):
        clean = CrashAnalyzer.sanitize_log("[Client thread/INFO]: (Session ID is token:eyJ.abc-1:0123abcd)")
        self.assertEqual(clean, "[Client thread/INFO]: (Session ID is <redacted>)")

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
        self.assertEqual((res["status"], res["refreshed_login"]), ("ok", fresh))

    def test_rejected_refresh_needs_login(self):
        def refresh(*a):
            raise ValueError("invalid_grant")
        self.assertEqual(self._validate(self.login, 401, refresh=refresh)["status"], "need_login")

    def test_offline_and_network_errors(self):
        self.assertEqual(self._validate(create_offline_account("Alex"), 500)["status"], "ok")
        self.assertEqual(self._validate(self.login, error=OSError("unreachable"))["status"], "network_error")

    def test_offline_account(self):
        acct = create_offline_account(" Alex ")
        self.assertEqual((acct["name"], acct["type"], len(acct["id"])), ("Alex", "offline", 32))
        self.assertEqual(acct, create_offline_account("Alex"))  # same name, same UUID (keeps world data)
        self.assertEqual(create_offline_account("Steve")["id"], "5627dd98e6be3c21b8a8e92344183641")  # Minecraft's own rule

    def test_offline_account_keeps_the_old_uuid_while_a_world_uses_it(self):
        with tempfile.TemporaryDirectory() as d:
            data = os.path.join(d, "saves", "W [1]", "playerdata")
            _write(os.path.join(data, "0550532a-7bdf-3ae6-902f-d9f724b94386.dat"), "x")
            self.assertEqual(create_offline_account("Steve", [d])["id"], "0550532a7bdf3ae6902fd9f724b94386")
            self.assertNotEqual(create_offline_account("Alex", [d])["id"], create_offline_account("Steve", [d])["id"])


class _Reply:
    def __init__(self, status=200, data=None):
        self.status_code, self.data = status, data

    def json(self):
        if self.data is None:
            raise ValueError("empty body")
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")


class MicrosoftLoginTests(unittest.TestCase):
    """The whole chain against fake Microsoft/Xbox/Minecraft answers."""

    def setUp(self):
        i18n.set_language("en")
        self.ticket_prefix, self.xsts, self.profile = "t=", _Reply(200, {"Token": "xsts"}), _Reply(200, {"id": "1", "name": "Steve"})
        self.token_replies = []
        fake = mock.patch.multiple(auth_vault.requests, post=self._post, get=lambda url, **kw: self.profile, create=True)
        fake.start()
        self.addCleanup(fake.stop)

    def _post(self, url, data=None, json=None, **kw):
        if url.endswith("oauth20_connect.srf"):
            return _Reply(200, {"user_code": "ABCD", "device_code": "dev", "verification_uri": "https://ms/link",
                                "interval": 0.01, "expires_in": 900})
        if url.endswith("oauth20_token.srf"):
            return self.token_replies.pop(0)
        if "user.auth" in url:
            ok = json["Properties"]["RpsTicket"] == self.ticket_prefix + "ms-tok"
            return _Reply(200, {"Token": "xbl", "DisplayClaims": {"xui": [{"uhs": "h"}]}}) if ok else _Reply(401)
        if "xsts" in url:
            return self.xsts
        self.assertEqual(json, {"identityToken": "XBL3.0 x=h;xsts"})
        return _Reply(200, {"access_token": "mc"})

    def _run_worker(self):
        t, seen = LoginWorkerThread("en"), []
        t.code_ready.connect(lambda code, url: seen.append(code))
        t.finished_login.connect(lambda ok, data, err: seen.append((ok, data, err)))
        t.run()
        return seen

    def test_code_login_waits_for_the_user_and_survives_a_dropped_poll(self):
        self.token_replies = [_Reply(400, {"error": "authorization_pending"}), _Reply(503),
                              _Reply(200, {"access_token": "ms-tok", "refresh_token": "r1"})]
        with mock.patch("auth_window.int", side_effect=lambda v: v, create=True):  # keep the 0.01 s interval
            code, (ok, data, err) = self._run_worker()
        self.assertEqual((code, ok, err), ("ABCD", True, ""))
        self.assertEqual((data["name"], data["type"], data["access_token"], data["refresh_token"]), ("Steve", "ms", "mc", "r1"))

    def test_declined_code_is_explained_and_cancel_is_silent(self):
        self.token_replies = [_Reply(400, {"error": "authorization_declined"})]
        with mock.patch("auth_window.int", side_effect=lambda v: v, create=True):
            _, (ok, _data, err) = self._run_worker()
        self.assertFalse(ok)
        self.assertIn("declined", err)
        t, seen = LoginWorkerThread("en"), []
        t.finished_login.connect(lambda *a: seen.append(a))
        t.cancel()
        t.run()
        self.assertEqual(seen, [])

    def test_every_ticket_form_is_tried(self):
        for prefix in ("t=", "d=", ""):
            self.ticket_prefix = prefix
            self.assertEqual(auth_vault.complete_login({"access_token": "ms-tok"})["name"], "Steve")
        self.ticket_prefix = "?"
        with self.assertRaises(auth_vault.LoginError):
            auth_vault.complete_login({"access_token": "ms-tok"})

    def test_account_problems_are_named(self):
        self.xsts = _Reply(401, {"XErr": 2148916233})
        with self.assertRaisesRegex(auth_vault.LoginError, "no Xbox profile"):
            auth_vault.complete_login({"access_token": "ms-tok"})
        self.xsts, self.profile = _Reply(200, {"Token": "xsts"}), _Reply(404, {"error": "NOT_FOUND"})
        with self.assertRaisesRegex(auth_vault.LoginError, "Java Edition"):
            auth_vault.complete_login({"access_token": "ms-tok"})

    def test_skin_upload_request_and_refusal(self):
        with mock.patch.object(auth_vault.requests, "post", return_value=_Reply(200, {}), create=True) as post:
            auth_vault.upload_skin("tok", b"png", "slim")
        self.assertEqual((post.call_args.kwargs["headers"], post.call_args.kwargs["data"], post.call_args.kwargs["files"]),
                         ({"Authorization": "Bearer tok"}, {"variant": "slim"}, {"file": ("skin.png", b"png", "image/png")}))
        for reply, text in ((_Reply(400, {"errorMessage": "bad image"}), "bad image"), (_Reply(403), "HTTP 403")):
            with mock.patch.object(auth_vault.requests, "post", return_value=reply, create=True), \
                 self.assertRaisesRegex(auth_vault.LoginError, text):
                auth_vault.upload_skin("tok", b"png", "slim")

    def _validate(self):
        http = mock.Mock()
        http.get.return_value = _Reply(401)
        login = {"type": "ms", "name": "Steve", "access_token": "old", "refresh_token": "r0"}
        with mock.patch.object(AuthenticationVault, "unprotect_account_for_runtime", side_effect=lambda d: d):
            return AuthenticationVault.validate_or_refresh_session(login, transport=http)

    def test_expired_session_is_renewed_without_a_new_login(self):
        self.token_replies = [_Reply(200, {"access_token": "ms-tok"}), _Reply(400, {"error": "invalid_grant"}), _Reply(503)]
        res = self._validate()
        self.assertEqual((res["status"], res["refreshed_login"]["access_token"], res["refreshed_login"]["refresh_token"]),
                         ("ok", "mc", "r0"))
        self.assertEqual(self._validate()["status"], "need_login")
        self.assertEqual(self._validate()["status"], "network_error_abort")  # Microsoft is down: keep the account


class UpdaterTests(unittest.TestCase):
    def test_only_old_downloads_are_deleted(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("app_updater.tempfile.gettempdir", return_value=d):
            for name in ("vega_update_old", "vega_update_new", "other"):
                os.makedirs(os.path.join(d, name))
            for name in ("vega_update_old", "other"):
                os.utime(os.path.join(d, name), (1, 1))
            app_updater.remove_old_downloads()
            self.assertEqual(sorted(os.listdir(d)), ["other", "vega_update_new"])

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
    code_ready = Signal(str, str)
    finished_login = Signal(bool, object, str)

    def __init__(self, release):
        super().__init__()
        self.release = release
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def run(self):
        self.release.wait(5)


class AuthDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_window_follows_the_login_steps(self):
        from auth_window import AccountLoginDialog
        i18n.set_language("en")
        d = AccountLoginDialog()
        with mock.patch("auth_window.QDesktopServices.openUrl") as opened:
            d._on_code_ready("ABCD", "https://ms/link")
        self.assertEqual(opened.call_args[0][0].toString(), "https://ms/link?otc=ABCD")
        self.assertEqual((d.lbl_code.text(), d.code_row.isHidden()), ("ABCD", False))
        with mock.patch("auth_window.QApplication.clipboard") as clipboard:
            d.btn_other_account.click()
        clipboard().setText.assert_called_once_with("https://ms/link?otc=ABCD")
        d._on_login_finished(False, None, "no Xbox profile")
        self.assertEqual((d.lbl_ms_status.text(), d.code_row.isHidden(), d._user_code), ("no Xbox profile", True, ""))
        self.assertTrue(d.btn_open_browser.isEnabled())

        art = d.lbl_art.pixmap().cacheKey()
        d.tabs.setCurrentRow(1)
        self.assertFalse(d.lbl_art.pixmap().isNull())
        self.assertNotEqual(d.lbl_art.pixmap().cacheKey(), art)  # each tab has its own picture

        d.txt_offline_name.setText("Çağ rı")
        d._on_offline_submit_clicked()
        self.assertTrue(d.lbl_name_error.text())
        d.txt_offline_name.setText("Steve")
        self.assertEqual(d.lbl_name_error.text(), "")
        d._on_offline_submit_clicked()
        self.assertEqual(d.get_account_data()["name"], "Steve")
        d.deleteLater()

    def test_closing_during_login_keeps_worker_alive(self):
        import ui_components
        from auth_window import AccountLoginDialog
        d = AccountLoginDialog()
        release = threading.Event()
        worker = _Blocking(release)
        worker.setParent(d)
        worker.start()
        worker.code_ready.connect(d._on_code_ready)
        d._login_worker = worker
        d.reject()
        with mock.patch("auth_window.QDesktopServices.openUrl") as opened:
            worker.code_ready.emit("ABCD", "https://ms/link")  # the code arrives after the user gave up
        opened.assert_not_called()
        self.assertTrue(worker.cancelled)
        self.assertIsNone(worker.parent())
        self.assertIn(worker, ui_components._PARKED_THREADS)
        d.deleteLater()
        QApplication.processEvents()
        release.set()
        self.assertTrue(worker.wait(5000))


if __name__ == "__main__":
    unittest.main()
