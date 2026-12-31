import os
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread, Signal  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QProgressDialog, QPushButton  # noqa: E402

import content_browser  # noqa: E402
import java_provisioner  # noqa: E402
import settings_page  # noqa: E402
import theme_manager  # noqa: E402
from java_provisioner import JavaProvisioner, console_java, is_java_executable_name, swap_in_dir  # noqa: E402
from launch_pipeline import GameLaunchPipeline  # noqa: E402
from settings_page import compute_ram_safe_range, get_total_ram_gb  # noqa: E402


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


    def test_servers_run_the_console_java(self):
        javaw = os.path.join(self.tmp.name, "javaw.exe")
        open(javaw, "w").close()
        self.assertEqual(console_java(javaw), javaw)  # no java.exe beside it: keep what we have
        java = os.path.join(self.tmp.name, "java.exe")
        open(java, "w").close()
        self.assertEqual(console_java(javaw), java)
        self.assertEqual(console_java("java"), "java")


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
        # .minecraft and servers/ come from APPDATA, not data_dir: keep them off the real profile
        cls.env = mock.patch.dict(os.environ, {"APPDATA": cls.tmp.name, "USERPROFILE": cls.tmp.name})
        cls.env.start()
        import main
        with mock.patch.object(main.QTimer, "singleShot"):
            cls.w = main.VegaLauncher(data_dir=cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.w._is_closing = True
        cls.w.deleteLater()
        QApplication.processEvents()
        cls.env.stop()
        cls.tmp.cleanup()

    def test_java_path_pasted_with_quotes_is_saved_without_them(self):
        w = self.w
        w.line_java_path.setText('"C:\\Program Files\\Java\\bin\\java.exe"')  # Explorer's "Copy as path"
        self.addCleanup(w.line_java_path.clear)
        self.assertEqual(w.settings["java_path"], "C:\\Program Files\\Java\\bin\\java.exe")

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
             mock.patch.object(th, "wait", return_value=False), \
             mock.patch.object(self.w.installed_mods_panel, "finish_backup_for_exit") as world_backup:
            self.w.closeEvent(mock.Mock())
        self.assertIn(th, stopped)
        world_backup.assert_called_once()
        th.release.set()
        self.assertTrue(QThread.wait(th, 5000))

    def test_featured_icon_threads_are_stopped_on_close(self):
        th = _Download()
        th.start()
        content_browser._track_browser_thread(th)
        stopped = []
        with mock.patch("main.park_thread", lambda t, *s: stopped.append(t)), \
             mock.patch.object(th, "wait", return_value=False), \
             mock.patch.object(self.w.installed_mods_panel, "finish_backup_for_exit"):
            self.w.closeEvent(mock.Mock())
        self.assertEqual(stopped.count(th), 1)
        th.release.set()
        self.assertTrue(QThread.wait(th, 5000))

    def test_theme_names_and_keys(self):
        expected_keys = [
            "electric_amethyst", "ender_pearl", "nether_crimson", "emerald_lush", "sculk_dark"
        ]
        self.assertEqual(list(theme_manager.THEMES.keys()), expected_keys)
        self.assertEqual(
            dict(theme_manager.get_theme_names("tr")),
            {
                "electric_amethyst": "End Ametisti",
                "ender_pearl": "Ender Gözü",
                "nether_crimson": "Nether Közü",
                "emerald_lush": "Yemyeşil Mağara",
                "sculk_dark": "Sculk Yankısı",
            },
        )
        self.assertEqual(
            dict(theme_manager.get_theme_names("en")),
            {
                "electric_amethyst": "End Amethyst",
                "ender_pearl": "Eye of Ender",
                "nether_crimson": "Nether Ember",
                "emerald_lush": "Lush Cave",
                "sculk_dark": "Sculk Echo",
            },
        )

    def test_theme_cards_selection_and_language_update(self):
        w = self.w
        self.assertEqual(len(w.theme_cards), 5)
        self.assertTrue(w.theme_button_group.exclusive())
        for key, btn in w.theme_cards.items():
            self.assertIsInstance(btn, QPushButton)
            self.assertTrue(btn.isCheckable())

        # Clicking a card updates settings, saves config, and keeps exclusive selection
        w.theme_cards["nether_crimson"].click()
        self.assertEqual(w.settings["theme"], "nether_crimson")
        self.assertEqual(w.combo_theme.currentData(), "nether_crimson")
        self.assertTrue(w.theme_cards["nether_crimson"].isChecked())
        self.assertEqual(sum(1 for b in w.theme_cards.values() if b.isChecked()), 1)

        # Language change updates every card label without losing active theme
        w.apply_language("en")
        self.assertEqual(w.combo_theme.labels["nether_crimson"].text(), "Nether Ember")
        self.assertEqual(w.combo_theme.labels["sculk_dark"].text(), "Sculk Echo")
        self.assertTrue(w.theme_cards["nether_crimson"].isChecked())

        w.apply_language("tr")
        self.assertEqual(w.combo_theme.labels["nether_crimson"].text(), "Nether Közü")
        self.assertEqual(w.combo_theme.labels["emerald_lush"].text(), "Yemyeşil Mağara")
        self.assertTrue(w.theme_cards["nether_crimson"].isChecked())

        # Restore default theme for subsequent tests
        w.theme_cards["electric_amethyst"].click()
        self.assertEqual(w.settings["theme"], "electric_amethyst")

    def test_category_sidebar_stack_and_field_distribution(self):
        w = self.w
        self.assertEqual(w.settings_cat_nav.width(), 212)
        self.assertEqual(w.settings_content_col.maximumWidth(), 720)
        self.assertEqual(len(w.settings_cat_buttons), 6)
        self.assertEqual(w.settings_stack.count(), 6)
        self.assertTrue(w.settings_cat_group.exclusive())
        for btn in w.settings_cat_buttons:
            self.assertTrue(btn.icon().isNull())

        w.apply_language("tr")
        self.assertEqual(
            [b.text() for b in w.settings_cat_buttons],
            [
                "Genel && Dil",
                "Java && Bellek",
                "Hesaplar",
                "Görünüm && Tema",
                "Ses && Performans",
                "Depolama && Güncelleme",
            ],
        )

        # Clicking each category button switches the QStackedWidget
        for idx, btn in enumerate(w.settings_cat_buttons):
            btn.click()
            self.assertEqual(w.settings_stack.currentIndex(), idx)
            self.assertTrue(btn.isChecked())

        # Verify every existing setting control lives in its expected category page
        expected_parents = [
            (0, [w.combo_lang, w.combo_winsize, w.combo_onlaunch]),
            (1, [w.temurin_container, w.line_java_path, w.spin_default_ram, w.btn_apply_ram_all, w.line_jvm_args]),
            (2, [w.lbl_acc_status, w.btn_acc_login, w.btn_acc_skin, w.btn_acc_logout]),
            (3, [w.combo_theme, w.check_particles, w.combo_particle_preset, w.slider_particle_opacity, w.btn_choose_bg, w.btn_reset_bg]),
            (4, [w.check_sounds, w.slider_volume, w.btn_test_sound]),
            (5, [w.btn_f_mc, w.btn_f_prof, w.btn_f_srv, w.btn_clear_cache, w.btn_playit, w.btn_check_updates]),
        ]
        for idx, widgets in expected_parents:
            page = w.settings_stack.widget(idx)
            for widget in widgets:
                self.assertTrue(page.isAncestorOf(widget), f"{widget} not in category {idx}")

        # Language switch translates category buttons without changing active index
        w.settings_cat_buttons[1].click()
        w.apply_language("en")
        self.assertEqual(w.settings_cat_buttons[1].text(), "Java && Memory")
        self.assertEqual(w.settings_stack.currentIndex(), 1)
        w.apply_language("tr")
        self.assertEqual(w.settings_cat_buttons[1].text(), "Java && Bellek")

        # Theme switch syncs category nav left accent bar
        w.theme_cards["emerald_lush"].click()
        self.assertIn("#34D399", w.settings_cat_nav.styleSheet())
        w.theme_cards["electric_amethyst"].click()
        self.assertIn("#A855F7", w.settings_cat_nav.styleSheet())

    def test_change_skin(self):
        w = self.w
        old_login = w.ms_login
        self.addCleanup(lambda: (setattr(w, "ms_login", old_login), w._refresh_account_status_label()))
        path = os.path.join(self.tmp.name, "skin.png")
        renewed = {"id": "1", "name": "Steve", "type": "ms", "access_token": "new", "refresh_token": "r2"}
        ok = {"status": "ok", "refreshed_login": renewed, "error_msg": ""}
        gui_thread, uploads, done_in = threading.get_ident(), [], []

        def change(size, session=ok, press=lambda box: box.defaultButton().click()):
            skin = QImage(size, 64 if size == 64 else 10, QImage.Format_ARGB32)
            skin.fill(0)
            skin.fill(QColor("red")) if size != 64 else skin.setPixelColor(8, 8, QColor("red"))
            skin.save(path)
            w.ms_login = {"id": "1", "name": "Steve", "type": "ms", "access_token": "old", "refresh_token": "r1"}
            with mock.patch("ui_components.SkinPreviewThread.start"), \
                 mock.patch.object(settings_page.QFileDialog, "getOpenFileName", return_value=(path, "")), \
                 mock.patch.object(settings_page.QMessageBox, "exec", press), \
                 mock.patch.object(settings_page.QMessageBox, "warning") as warning, \
                 mock.patch.object(settings_page.QMessageBox, "information",
                                   side_effect=lambda *a: done_in.append(threading.get_ident())), \
                 mock.patch("auth_vault.AuthenticationVault.validate_or_refresh_session", return_value=session), \
                 mock.patch("auth_vault.upload_skin", side_effect=lambda *a: uploads.append(a)):
                w._refresh_account_status_label()
                self.assertFalse(w.btn_acc_skin.isHidden())
                w._change_skin()
                for t in [t for t in w._active_threads if isinstance(t, settings_page.SkinUploadThread)]:
                    self.assertTrue(t.wait(5000))
                QApplication.processEvents()
            self.assertTrue(w.btn_acc_skin.isEnabled())
            return warning.call_count

        self.assertEqual(change(10), 1)  # not a skin
        self.assertEqual(change(64, press=lambda box: box.escapeButton().click()), 0)  # cancelled
        self.assertEqual(uploads, [])
        self.assertEqual(change(64), 0)
        self.assertEqual([(u[0], u[2]) for u in uploads], [("new", "slim")])  # empty arm column: slim is preselected
        self.assertEqual(done_in, [gui_thread])
        self.assertEqual(w.ms_login["refresh_token"], "r2")
        self.assertEqual(w.nav_bar.user_card._face.toImage().pixelColor(2, 2), QColor("red"))
        self.assertEqual(change(64, {"status": "need_login", "refreshed_login": None, "error_msg": ""}), 1)
        self.assertEqual(len(uploads), 1)

        w.ms_login = {"id": "2", "name": "Alex", "type": "offline"}
        with mock.patch("ui_components.SkinPreviewThread.start"):
            w._refresh_account_status_label()
        self.assertTrue(w.btn_acc_skin.isHidden())

    def test_java_runtime_status_chips(self):
        w = self.w
        self.assertEqual(sorted(w._temurin_rows.keys()), [8, 17, 21, 25])
        w.apply_language("tr")
        w._apply_temurin_statuses({
            8: {"installed": True, "is_portable": True, "version_str": "1.8.0_402"},
            17: {"installed": True, "is_portable": False, "version_str": "17.0.10"},
            21: {"installed": False, "is_portable": False, "version_str": ""},
            25: {"installed": False, "is_portable": False, "version_str": ""},
        })
        self.assertEqual(w._temurin_rows[8]["status"].text(), "Kurulu")
        self.assertIn("#34D399", w._temurin_rows[8]["status"].styleSheet())
        self.assertEqual(w._temurin_rows[8]["btn"].text(), "Yeniden kur")

        self.assertIn("#34D399", w._temurin_rows[17]["status"].styleSheet())
        self.assertEqual(w._temurin_rows[17]["btn"].text(), "Dahili kur")

        self.assertEqual(w._temurin_rows[21]["status"].text(), "Eksik")
        self.assertIn("#FBBF24", w._temurin_rows[21]["status"].styleSheet())
        self.assertEqual(w._temurin_rows[21]["btn"].text(), "İndir")

    def test_ram_safe_range_indicator_ui(self):
        w = self.w
        prev_total = w._total_ram_gb
        prev_ram = w.spin_default_ram.value()
        try:
            # Hidden when total physical RAM is unavailable
            w._total_ram_gb = None
            w._update_ram_safe_indicator(4096, "tr")
            self.assertTrue(w.ram_safe_container.isHidden())

            # Visible and updates live with spin_default_ram on a 16 GB system
            w._total_ram_gb = 16
            w.apply_language("tr")
            w.spin_default_ram.setValue(6144)
            self.assertFalse(w.ram_safe_container.isHidden())
            self.assertEqual(w.ram_safe_bar.height(), 6)
            self.assertEqual(w.lbl_ram_safe_range.text(), "Sistemde 16 GB var · güvenli aralık 2–12 GB")
            self.assertIn("#94A3B8", w.lbl_ram_safe_range.styleSheet())

            # Out of safe range (too high & too low) -> yellow warning + suffix
            w.spin_default_ram.setValue(14336)
            self.assertEqual(
                w.lbl_ram_safe_range.text(),
                "Sistemde 16 GB var · güvenli aralık 2–12 GB · önerilenin dışında",
            )
            self.assertIn("#FBBF24", w.lbl_ram_safe_range.styleSheet())

            w.spin_default_ram.setValue(1536)
            self.assertIn("önerilenin dışında", w.lbl_ram_safe_range.text())
            self.assertIn("#FBBF24", w.lbl_ram_safe_range.styleSheet())

            # Language switch updates label
            w.apply_language("en")
            self.assertEqual(
                w.lbl_ram_safe_range.text(),
                "System has 16 GB · safe range 2–12 GB · outside recommended",
            )
            w.apply_language("tr")

            # Theme switch updates 2px marker color and paintEvent renders cleanly
            w.theme_cards["emerald_lush"].click()
            self.assertEqual(w.ram_safe_bar._marker_color.name().lower(), "#34d399")
            w.ram_safe_bar.resize(300, 6)
            self.assertFalse(w.ram_safe_bar.grab().isNull())
            w.theme_cards["electric_amethyst"].click()
        finally:
            w._total_ram_gb = prev_total
            w.spin_default_ram.setValue(prev_ram)


class RamSafeRangeCalculationTests(unittest.TestCase):
    def test_unavailable_total_returns_none(self):
        self.assertIsNone(compute_ram_safe_range(None, 4096))
        self.assertIsNone(compute_ram_safe_range(0, 4096))
        self.assertIsNone(compute_ram_safe_range(-8, 4096))

    def test_safe_range_formula_bounds(self):
        self.assertEqual(
            (compute_ram_safe_range(4, 2048)["min_gb"], compute_ram_safe_range(4, 2048)["max_gb"]),
            (2, 2),
        )
        self.assertEqual(
            (compute_ram_safe_range(8, 4096)["min_gb"], compute_ram_safe_range(8, 4096)["max_gb"]),
            (2, 4),
        )
        self.assertEqual(
            (compute_ram_safe_range(16, 6144)["min_gb"], compute_ram_safe_range(16, 6144)["max_gb"]),
            (2, 12),
        )
        # 32 - 4 = 28, capped at 75% of 32 = 24
        self.assertEqual(
            (compute_ram_safe_range(32, 8192)["min_gb"], compute_ram_safe_range(32, 8192)["max_gb"]),
            (2, 24),
        )

    def test_in_safe_range_and_ratios(self):
        low = compute_ram_safe_range(16, 1536)
        self.assertFalse(low["in_safe_range"])
        self.assertAlmostEqual(low["safe_start"], 2 / 16)
        self.assertAlmostEqual(low["safe_end"], 12 / 16)
        self.assertAlmostEqual(low["selected_ratio"], 1.5 / 16)

        edge_lo = compute_ram_safe_range(16, 2048)
        edge_hi = compute_ram_safe_range(16, 12288)
        self.assertTrue(edge_lo["in_safe_range"])
        self.assertTrue(edge_hi["in_safe_range"])

        high = compute_ram_safe_range(16, 12800)
        self.assertFalse(high["in_safe_range"])

        over_total = compute_ram_safe_range(8, 16384)
        self.assertEqual(over_total["selected_ratio"], 1.0)

    def test_get_total_ram_gb_returns_positive_int_or_none_on_error(self):
        val = get_total_ram_gb()
        self.assertIsInstance(val, int)
        self.assertGreater(val, 0)
        with mock.patch.object(settings_page.ctypes, "sizeof", side_effect=OSError("fail")):
            self.assertIsNone(get_total_ram_gb())


if __name__ == "__main__":
    unittest.main()
