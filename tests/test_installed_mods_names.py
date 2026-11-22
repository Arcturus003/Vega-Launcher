import os
import tempfile
import unittest
import zipfile

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

import i18n
from installed_mods import InstalledModsPanel


def make_jar(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for arc, text in files.items():
            z.writestr(arc, text)


class PanelCase(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        i18n.set_language("tr")
        # Never reach Modrinth from tests.
        self._net = mock.patch("mod_manager.ModrinthAPI.check_version_updates", return_value={})
        self._net.start()
        self.addCleanup(self._net.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.mods_dir = os.path.join(self.tmp.name, "mods")
        os.makedirs(self.mods_dir)
        make_jar(os.path.join(self.mods_dir, "1277995-9103929.jar"),
                 {"META-INF/neoforge.mods.toml": '[[mods]]\ndisplayName="Create"\nversion="6.0.4"\n'})
        make_jar(os.path.join(self.mods_dir, "322506-7588844.jar"), {"x.txt": "no metadata"})
        self.panel = InstalledModsPanel()
        self.panel.load_mods(self.mods_dir, {"version": "1.21.1", "loader": "neoforge"}, "p", None)
        self.drain()

    def tearDown(self):
        for t in (getattr(self.panel, "_meta_thread", None), getattr(self.panel, "_update_thread", None)):
            if t is not None:
                t.wait(5000)
        import shiboken6
        shiboken6.delete(self.panel)
        self.tmp.cleanup()

    def drain(self):
        while getattr(self.panel, "_is_batch_loading", False):
            self.panel._load_mod_batch(self.panel._mod_load_gen)
        t = getattr(self.panel, "_meta_thread", None)
        if t is not None:
            t.wait(5000)
        app.processEvents()

    def row(self, prefix):
        for i in range(self.panel.mod_list.count()):
            w = self.panel.mod_list.itemWidget(self.panel.mod_list.item(i))
            if w and os.path.basename(w.filepath).startswith(prefix):
                return i, w
        raise AssertionError(prefix)


class TestModNames(PanelCase):
    def test_rows_get_jar_names_after_thread(self):
        i, w = self.row("1277995")
        self.assertEqual(w.name_lbl.text(), "Create")
        self.assertIn("create", self.panel.mod_list.item(i).data(Qt.UserRole))

    def test_unreadable_numeric_jar_is_unknown(self):
        _, w = self.row("322506")
        self.assertEqual(w.name_lbl.text(), "Bilinmeyen mod")
        self.assertEqual(w.sub_lbl.text(), "322506-7588844.jar")

    def test_stale_generation_ignored(self):
        self.panel._on_names_ready(self.panel._mod_load_gen - 1, {"1277995-9103929.jar": ("Wrong", "", False)})
        self.assertNotEqual(self.row("1277995")[1].name_lbl.text(), "Wrong")


class TestTogglesAndFilters(PanelCase):
    def visible_rows(self):
        return sum(1 for i in range(self.panel.mod_list.count()) if not self.panel.mod_list.item(i).isHidden())

    def test_toggle_styles_are_outlined_not_filled(self):
        import theme_manager
        on, off = self.panel._get_toggle_styles()
        base = on.split("QPushButton:hover")[0]
        self.assertIn("background-color: transparent", base)
        self.assertNotIn(theme_manager.get_theme("electric_amethyst")["gradient_start"], base)

    def test_toggle_keeps_original_text(self):
        _, w = self.row("1277995")
        self.assertEqual(w.toggle_btn.text(), "AÇIK")
        w.toggle_mod()
        self.assertEqual(w.toggle_btn.text(), "KAPALI")

    def test_filter_disabled_and_counts_update_on_toggle(self):
        _, w = self.row("1277995")
        w.toggle_mod()
        self.panel.filter_chips["disabled"].click()
        self.assertEqual(self.visible_rows(), 1)
        self.assertTrue(self.panel.filter_chips["disabled"].text().endswith("1"))
        self.assertEqual(self.row("1277995")[1].name_lbl.text(), "Create")
        self.panel.filter_chips["all"].click()
        self.assertEqual(self.visible_rows(), 2)
        self.assertTrue(self.panel.filter_chips["all"].text().endswith("2"))

    def test_updates_chip_hidden_until_results(self):
        self.assertTrue(self.panel.filter_chips["updates"].isHidden())

    def test_delete_button_is_icon(self):
        _, w = self.row("1277995")
        self.assertEqual(w.del_btn.text(), "")
        self.assertFalse(w.del_btn.icon().pixmap(16, 16).isNull())


class TestUpdateBadges(PanelCase):
    def test_update_results_show_badge_and_chip(self):
        self.panel._on_updates_ready(self.panel._mod_load_gen, {"1277995-9103929.jar": "6.1.0"})
        self.assertFalse(self.panel.filter_chips["updates"].isHidden())
        self.assertTrue(self.panel.filter_chips["updates"].text().endswith("1"))
        _, w = self.row("1277995")
        self.assertIn("6.1.0", w.update_badge.text())
        self.assertFalse(w.update_badge.isHidden())
        self.assertTrue(self.row("322506")[1].update_badge.isHidden())

    def test_stale_update_results_ignored(self):
        self.panel._on_updates_ready(self.panel._mod_load_gen - 1, {"1277995-9103929.jar": "6.1.0"})
        self.assertTrue(self.panel.filter_chips["updates"].isHidden())

    def test_network_error_keeps_chip_hidden(self):
        from unittest import mock
        from installed_mods import ModUpdateCheckThread
        emitted = []
        t = ModUpdateCheckThread(self.mods_dir, ["1277995-9103929.jar"], "neoforge", "1.21.1", self.panel._mod_load_gen)
        t.updates_ready.connect(lambda g, d: emitted.append(d))
        with mock.patch("mod_manager.ModrinthAPI.check_version_updates", side_effect=OSError("offline")):
            t.run()
        app.processEvents()
        self.assertEqual(emitted, [])
        self.assertTrue(self.panel.filter_chips["updates"].isHidden())

    def test_panel_starts_update_check_with_profile_runtime(self):
        t = getattr(self.panel, "_update_thread", None)
        self.assertIsNotNone(t)
        self.assertEqual((t.loader, t.mc_version), ("neoforge", "1.21.1"))


if __name__ == "__main__":
    unittest.main()
