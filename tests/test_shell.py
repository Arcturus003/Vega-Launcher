import json
import os
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread  # noqa: E402
from PySide6.QtWidgets import QApplication, QProgressDialog  # noqa: E402

import i18n  # noqa: E402
import ui_components  # noqa: E402


class _Blocking(QThread):
    def __init__(self, release):
        super().__init__()
        self.release = release

    def run(self):
        self.release.wait(5)


class ShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("tr")

    def test_play_button_states_follow_language(self):
        bar = ui_components.ActionBar()
        for en_txt, tr_txt in (("Validating login...", "Giriş doğrulanıyor..."), ("MOD ERROR", "MOD HATASI"),
                               ("PLAY", "OYNA")):
            bar.play_btn.setText(en_txt)
            bar.set_language("tr")
            self.assertEqual(bar.play_btn.text(), tr_txt)
            bar.set_language("en")
            self.assertEqual(bar.play_btn.text(), en_txt)
        bar.deleteLater()

    def test_icon_threads_survive_shutdown_cleanup(self):
        from card_widget import CardWidget
        release = threading.Event()
        th = _Blocking(release)
        th.start()
        CardWidget._active_threads.add(th)
        with mock.patch.object(th, "wait", return_value=False):  # still blocked on HTTP after 500 ms
            CardWidget.cleanup_all_threads()
        self.assertEqual(len(CardWidget._active_threads), 0)
        self.assertIn(th, ui_components._PARKED_THREADS)  # still referenced, so not destroyed running
        release.set()
        self.assertTrue(th.wait(5000))


class WindowTests(unittest.TestCase):
    """The real window on a temp data dir; the user's launcher_config.json is never touched."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        # .minecraft and servers/ come from APPDATA, not data_dir: keep them off the real profile
        cls.env = mock.patch.dict(os.environ, {"APPDATA": cls.tmp.name, "USERPROFILE": cls.tmp.name})
        cls.env.start()
        import main
        cls.main = main
        with mock.patch.object(main.QTimer, "singleShot"):  # no background update/prewarm timers
            cls.w = main.VegaLauncher(data_dir=cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.w._is_closing = True
        cls.w.deleteLater()
        QApplication.processEvents()
        cls.env.stop()
        cls.tmp.cleanup()

    def _config(self):
        with open(self.w._get_profile_store().config_file, encoding="utf-8") as f:
            return json.load(f)

    def test_isolated_window_never_uses_the_real_minecraft_dir(self):
        # saves rewrite <mc_dir>/launcher_profiles.json; the real one lost its [Vega] profiles to test runs
        self.assertTrue(os.path.normcase(self.w.mc_dir).startswith(os.path.normcase(self.tmp.name)))
        self.assertEqual(self.w._get_profile_store().mc_dir, self.w.mc_dir)

    def test_profile_changes_are_saved(self):
        w = self.w
        w.profile_session.create_profile("p1", {"name": "Pack", "ram": 2048, "version": "1.21.1",
                                                "path": os.path.join(self.tmp.name, "profiles", "Pack")},
                                         w.ms_login, w.settings)
        w.update_profile_runtime("p1", "fabric-loader-0.16.10-1.21.1", "Fabric")
        saved = self._config()["profiles"]["p1"]
        self.assertEqual((saved["version"], saved["loader"]), ("fabric-loader-0.16.10-1.21.1", "fabric"))
        w.settings["theme"] = "x"
        w.save_config()
        self.assertEqual(self._config()["settings"]["theme"], "x")

    def test_profile_refresh_does_not_open_the_mods_drawer_on_other_pages(self):
        w = self.w
        w.profile_session.create_profile("p2", {"name": "Drawer", "ram": 2048, "version": "1.21.1",
                                                "path": os.path.join(self.tmp.name, "profiles", "Drawer")},
                                         w.ms_login, w.settings)
        w.refresh_profile_list()
        w.profile_list.setCurrentRow(0)
        w.switch_tab("server")
        w.on_profile_selected(force=True)  # what a game start/exit refresh does
        self.assertTrue(w.right_stack.isHidden())
        w.switch_tab("home")
        self.assertFalse(w.right_stack.isHidden())
        w.switch_tab("server")

    def test_engine_install_dialog_stays_until_install_ends(self):
        shown = []
        with mock.patch.object(self.main, "RuntimeInstallThread"), \
             mock.patch.object(self.w, "_find_installed_engine_version", return_value=None), \
             mock.patch.object(QProgressDialog, "exec", lambda dlg: shown.append(dlg)):
            self.w.install_engine_for_profile("p1", "1.21.1", "fabric")
        self.assertEqual(len(shown), 1)
        self.assertFalse(shown[0].autoClose())
        self.assertFalse(shown[0].autoReset())
        shown[0].deleteLater()


if __name__ == "__main__":
    unittest.main()
