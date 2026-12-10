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


NEW_JAR = b"create 6.1.0 bytes"


def upd(version="6.1.0", filename="create-6.1.0.jar"):
    import hashlib
    return {"1277995-9103929.jar": {"version": version, "url": "https://cdn.modrinth.com/data/x/" + filename,
                                    "filename": filename, "sha1": hashlib.sha1(NEW_JAR).hexdigest()}}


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
        import shiboken6
        self.panel.stop_background_threads()
        shiboken6.delete(self.panel)
        self.tmp.cleanup()

    def drain(self):
        from installed_mods import _thread_alive
        while getattr(self.panel, "_is_batch_loading", False):
            self.panel._load_mod_batch(self.panel._mod_load_gen)
        for t in (getattr(self.panel, "_meta_thread", None), getattr(self.panel, "_update_thread", None)):
            if _thread_alive(t):
                t.wait(5000)
        app.processEvents()

    def row(self, prefix):
        for i in range(self.panel.mod_list.count()):
            w = self.panel._row_widget(self.panel.mod_list.item(i))  # headless panel: build the row on demand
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
        from installed_mods import mod_list_theme_qss
        rules = [l for l in mod_list_theme_qss("electric_amethyst").splitlines()
                 if "ModToggleBtn[state=" in l and "]:" not in l]
        self.assertEqual(len(rules), 2)  # on + off base rules
        for rule in rules:
            self.assertIn("background-color: transparent", rule)
            self.assertNotIn(theme_manager.get_theme("electric_amethyst")["gradient_start"], rule)

    def test_toggle_state_property_follows_mod_state(self):
        _, w = self.row("1277995")
        self.assertEqual(w.toggle_btn.property("state"), "on")
        w.toggle_mod()
        self.assertEqual(w.toggle_btn.property("state"), "off")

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

    def test_new_controls_use_minecraft_font(self):
        p = self.panel
        for w in list(p.filter_chips.values()) + [p.update_all_btn]:
            self.assertIn("Minecraft Five", w.styleSheet())
        # row badges are styled once on the list, not per row
        from installed_mods import MOD_ROW_QSS
        self.assertEqual(self.row("1277995")[1].update_badge.objectName(), "ModUpdateBadge")
        self.assertIn("Minecraft Five", MOD_ROW_QSS[MOD_ROW_QSS.index("#ModUpdateBadge"):])
        self.assertIn("ModUpdateBadge", p.mod_list.styleSheet())

    def test_updates_chip_hidden_until_results(self):
        self.assertTrue(self.panel.filter_chips["updates"].isHidden())

    def test_delete_button_is_icon(self):
        _, w = self.row("1277995")
        self.assertEqual(w.del_btn.text(), "")
        self.assertFalse(w.del_btn.icon().pixmap(16, 16).isNull())


class TestUpdateBadges(PanelCase):
    def test_update_results_show_badge_and_chip(self):
        self.panel._on_updates_ready(self.panel._mod_load_gen, upd("6.1.0"))
        self.assertFalse(self.panel.filter_chips["updates"].isHidden())
        self.assertTrue(self.panel.filter_chips["updates"].text().endswith("1"))
        _, w = self.row("1277995")
        self.assertIn("6.1.0", w.update_badge.text())
        self.assertFalse(w.update_badge.isHidden())
        self.assertTrue(self.row("322506")[1].update_badge.isHidden())

    def test_stale_update_results_ignored(self):
        self.panel._on_updates_ready(self.panel._mod_load_gen - 1, upd("6.1.0"))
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


class TestReviewFixes(PanelCase):
    def test_one_unreadable_jar_does_not_stop_name_loading(self):
        from unittest import mock
        import mod_metadata
        from installed_mods import ModMetadataThread, _META_CACHE
        _META_CACHE.clear()
        real = mod_metadata.display_name_for

        def flaky(path):
            if "322506" in path:
                raise RuntimeError("File is encrypted, password required")
            return real(path)

        got = []
        t = ModMetadataThread(self.mods_dir, sorted(os.listdir(self.mods_dir)), 7)
        t.names_ready.connect(lambda g, d: got.append(d))
        with mock.patch("mod_metadata.display_name_for", side_effect=flaky):
            t.run()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["1277995-9103929.jar"][0], "Create")
        self.assertEqual(got[0]["322506-7588844.jar"][0], "Bilinmeyen mod")

    def test_updates_filter_falls_back_when_updates_disappear(self):
        p = self.panel
        p._on_updates_ready(p._mod_load_gen, upd("6.1.0"))
        p.filter_chips["updates"].click()
        p._on_updates_ready(p._mod_load_gen, {})
        self.assertEqual(p.mod_filter, "all")
        self.assertTrue(p.filter_chips["all"].isChecked())

    def test_reload_resets_filter(self):
        p = self.panel
        p.filter_chips["disabled"].click()
        p.load_mods(self.mods_dir, {"version": "1.21.1", "loader": "neoforge"}, "other", None)
        self.assertEqual(p.mod_filter, "all")

    def test_reload_interrupts_previous_workers(self):
        import time
        from installed_mods import ModMetadataThread, ModUpdateCheckThread

        def busy_until_interrupted(thread):
            deadline = time.time() + 5
            while not thread.isInterruptionRequested() and time.time() < deadline:
                time.sleep(0.01)

        class BusyMeta(ModMetadataThread):
            def run(self):
                busy_until_interrupted(self)

        class BusyUpdate(ModUpdateCheckThread):
            def run(self):
                busy_until_interrupted(self)

        p = self.panel
        # Workers still busy from a previous load.
        old_meta = BusyMeta(self.mods_dir, [], 0)
        old_upd = BusyUpdate(self.mods_dir, [], "neoforge", "1.21.1", 0)
        old_meta.start()
        old_upd.start()
        p._meta_threads.append(old_meta)
        p._update_threads.append(old_upd)
        started = time.time()
        p.refresh_list()
        self.assertTrue(old_meta.wait(2000) and old_upd.wait(2000))
        self.assertLess(time.time() - started, 2)

    def test_empty_version_number_not_counted(self):
        from unittest import mock
        from mod_manager import find_mod_updates
        api = mock.Mock()
        api.check_version_updates.side_effect = lambda hashes, **k: {
            h: {"version_number": "", "files": [{"primary": True, "hashes": {"sha1": "zzz"}}]} for h in hashes}
        self.assertEqual(find_mod_updates(self.mods_dir, ["1277995-9103929.jar"], "neoforge", "1.21.1", api=api), {})

    def test_find_mod_updates_stops_when_cancelled(self):
        from unittest import mock
        from mod_manager import find_mod_updates
        api = mock.Mock()
        self.assertEqual(find_mod_updates(self.mods_dir, sorted(os.listdir(self.mods_dir)), "neoforge", "1.21.1",
                                          api=api, is_cancelled=lambda: True), {})
        api.check_version_updates.assert_not_called()


class TestUpdateAll(PanelCase):
    def run_update_all(self, answer):
        from unittest import mock
        from PySide6.QtWidgets import QMessageBox

        def fake_download(url, dest):
            with open(dest, "wb") as f:
                f.write(NEW_JAR)
            return True

        p = self.panel
        p._on_updates_ready(p._mod_load_gen, upd())
        p.filter_chips["updates"].click()
        with mock.patch("installed_mods.QMessageBox.question", return_value=answer),                 mock.patch("mod_manager.ModrinthAPI.download_file", side_effect=fake_download),                 mock.patch("installed_mods.QMessageBox.warning"):
            p.update_all_btn.click()
            t = getattr(p, "_apply_thread", None)
            if t is not None:
                t.wait(5000)
            app.processEvents()
            self.drain()
        return sorted(os.listdir(self.mods_dir))

    def test_button_only_in_updates_filter(self):
        p = self.panel
        p._on_updates_ready(p._mod_load_gen, upd())
        self.assertTrue(p.update_all_btn.isHidden())
        p.filter_chips["updates"].click()
        self.assertFalse(p.update_all_btn.isHidden())
        self.assertIn("GÜNCELLE", p.update_all_btn.text())
        p.filter_chips["all"].click()
        self.assertTrue(p.update_all_btn.isHidden())

    def test_update_all_replaces_jars_and_clears_badges(self):
        from PySide6.QtWidgets import QMessageBox
        files = self.run_update_all(QMessageBox.Yes)
        self.assertEqual(files, ["322506-7588844.jar", "create-6.1.0.jar"])
        self.assertEqual(self.panel.mod_list.count(), 2)
        self.assertNotIn("create-6.1.0.jar", self.panel._updates)
        self.assertEqual(self.panel.mod_filter, "all")

    def test_declining_confirmation_changes_nothing(self):
        from PySide6.QtWidgets import QMessageBox
        files = self.run_update_all(QMessageBox.No)
        self.assertEqual(files, ["1277995-9103929.jar", "322506-7588844.jar"])



class TestLazyRows(unittest.TestCase):
    """Only on-screen mod rows get a widget; filters and counts work from item data alone."""

    def setUp(self):
        from unittest import mock
        i18n.set_language("tr")
        self._net = mock.patch("mod_manager.ModrinthAPI.check_version_updates", return_value={})
        self._net.start()
        self.addCleanup(self._net.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.mods_dir = os.path.join(self.tmp.name, "mods")
        os.makedirs(self.mods_dir)
        for i in range(60):
            name = f"mod_{i:02d}.jar" + (".disabled" if i % 3 == 0 else "")
            make_jar(os.path.join(self.mods_dir, name), {"x.txt": "x"})
        self.panel = InstalledModsPanel()
        self.panel.resize(500, 700)
        self.panel.show()
        self.panel.load_mods(self.mods_dir, {"version": "1.21.1", "loader": "fabric"}, "p", None)
        for _ in range(5):
            app.processEvents()

    def tearDown(self):
        import shiboken6
        self.panel.stop_background_threads()
        shiboken6.delete(self.panel)
        self.tmp.cleanup()

    def built(self):
        lst = self.panel.mod_list
        return [i for i in range(lst.count()) if lst.itemWidget(lst.item(i)) is not None]

    def test_only_visible_rows_get_widgets(self):
        built = self.built()
        self.assertEqual(self.panel.mod_list.count(), 60)
        self.assertIn(0, built)
        self.assertLess(len(built), 30)
        lst = self.panel.mod_list
        lst.verticalScrollBar().setValue(lst.verticalScrollBar().maximum())
        for _ in range(5):
            app.processEvents()
        self.assertIn(59, self.built())

    def test_disabled_filter_counts_without_widgets(self):
        self.panel.filter_chips["disabled"].click()
        lst = self.panel.mod_list
        visible = [i for i in range(lst.count()) if not lst.item(i).isHidden()]
        self.assertEqual(len(visible), 20)
        self.assertTrue(self.panel.filter_chips["disabled"].text().endswith("20"))

    def test_toggle_updates_item_path(self):
        from installed_mods import MOD_PATH_ROLE
        item = self.panel.mod_list.item(1)
        w = self.panel._row_widget(item)
        w.toggle_mod()
        self.assertTrue(item.data(MOD_PATH_ROLE).endswith(".disabled"))
        self.assertTrue(os.path.exists(item.data(MOD_PATH_ROLE)))

if __name__ == "__main__":
    unittest.main()
