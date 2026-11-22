import os
import tempfile
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

app = QApplication.instance() or QApplication([])

import i18n
from profile_store import sort_profiles_by_recent
from profile_switcher import split_profile_title


class TestSortProfilesByRecent(unittest.TestCase):
    def test_sort_profiles_by_recent(self):
        profiles = {"a": {}, "b": {"last_played": 10}, "c": {"last_played": 30}, "d": {}}
        self.assertEqual(sort_profiles_by_recent(profiles), ["c", "b", "a", "d"])

    def test_split_profile_title(self):
        self.assertEqual(split_profile_title("Create Ultimate Selection 2  Create Aeronautics"),
                         ("Create Ultimate Selection 2", "Create Aeronautics"))
        self.assertEqual(split_profile_title("DeceasedCraft - Urban Zombie Apocalypse"),
                         ("DeceasedCraft", "Urban Zombie Apocalypse"))
        self.assertEqual(split_profile_title("Vanilla"), ("Vanilla", ""))
        self.assertEqual(
            split_profile_title("Create Ultimate Selection 2  Create Aeronautics  Create Addons  Aeronautics Addons"),
            ("Create Ultimate Selection 2", "Create Aeronautics · Create Addons · Aeronautics Addons"),
        )


class TestProfileSwitcherInLauncher(unittest.TestCase):
    def setUp(self):
        from main import VegaLauncher
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp = self.tmp_dir.name
        self.launcher = VegaLauncher(data_dir=self.tmp)
        self.launcher.settings["sound_enabled"] = False
        if getattr(self.launcher, "sound_mgr", None):
            self.launcher.sound_mgr.set_enabled(False)

    def tearDown(self):
        self.launcher.profile_switcher.hide()
        self.launcher.close()
        i18n.set_language("tr")
        self.tmp_dir.cleanup()

    def _add_profile(self, name):
        L = self.launcher
        L.profiles["p"] = {"name": name, "version": "1.21.1", "ram": 4096, "path": self.tmp}
        L.refresh_profile_list()
        L.profile_list.setCurrentRow(0)
        L.on_profile_selected(force=True)

    def test_list_lives_in_popup_and_texts_unchanged(self):
        L = self.launcher
        L.apply_language("tr")
        self.assertIs(L.profile_list.window(), L.profile_switcher)
        self.assertEqual(L.add_profile_btn.text(), "+ Yeni Profil")
        self.assertEqual(L.install_file_btn.text(), "Zip'ten Kur")
        self.assertEqual(L.hero_eyebrow.text(), "SEÇİLİ PROFİL")
        self.assertEqual(L.hero_edit_btn.toolTip(), "Profili Düzenle")
        self.assertEqual(L.hero_open_folder.toolTip(), "Klasörü Aç")

    def test_mods_panel_under_card_on_home(self):
        L = self.launcher
        L.switch_tab("packs")
        L.switch_tab("home")
        self.assertTrue(L.right_stack.isHidden())
        self.assertTrue(L.profile_page.isAncestorOf(L.installed_mods_panel))

    def test_no_profiles_switcher_still_opens(self):
        L = self.launcher
        L.profiles.clear()
        L.refresh_profile_list()
        L.on_profile_selected(force=True)
        L.hero_switch_btn.click()
        self.assertTrue(L.profile_switcher.isVisible())
        self.assertEqual(L.hero_title.text(), "Profil Seçilmedi")

    def test_long_title_elided_with_tooltip(self):
        long = "X" * 200
        self._add_profile(long)
        L = self.launcher
        self.assertEqual(L.hero_title.toolTip(), long)
        self.assertNotEqual(L.hero_title.text(), long)

    def test_long_subtitle_elided(self):
        long_sub = "Y" * 300
        self._add_profile("Pack - " + long_sub)
        L = self.launcher
        self.assertNotEqual(L.hero_subtitle.text(), long_sub)
        self.assertLess(L.hero_subtitle.minimumSizeHint().width(), 1000)

    def test_title_and_subtitle_split(self):
        self._add_profile("Create Ultimate Selection 2  Create Aeronautics")
        L = self.launcher
        self.assertEqual(L.hero_title.toolTip(), "Create Ultimate Selection 2  Create Aeronautics")
        self.assertEqual(L.hero_subtitle.text(), "Create Aeronautics")

    def test_delete_closes_popup_first(self):
        self._add_profile("Pack")
        L = self.launcher
        L.hero_switch_btn.click()
        seen = {}

        def fake_question(*a, **k):
            seen["visible"] = L.profile_switcher.isVisible()
            return QMessageBox.No

        with mock.patch.object(QMessageBox, "question", side_effect=fake_question):
            L.delete_profile()
        self.assertEqual(seen, {"visible": False})

    def test_hero_action_buttons_use_icons(self):
        L = self.launcher
        for b in (L.hero_edit_btn, L.hero_open_folder, L.hero_more_btn):
            self.assertEqual(b.text(), "")
            self.assertFalse(b.icon().pixmap(16, 16).isNull())
        self.assertEqual(L.hero_more_btn.toolTip(), "Diğer")

    def test_mods_panel_aligned_with_card(self):
        m = self.launcher.installed_mods_panel.layout().contentsMargins()
        self.assertEqual((m.left(), m.top(), m.right()), (0, 0, 0))

    def test_return_plays_with_switcher_closed(self):
        L = self.launcher
        self.assertIs(L.shortcut_play.parent(), L.profile_page)
        self.assertEqual(L.shortcut_play.context(), Qt.WidgetWithChildrenShortcut)

    def test_card_play_mirrors_action_bar(self):
        L = self.launcher
        L.action_bar.play_btn.setText("OYUNDA")
        self.assertEqual(L.card_play_btn.text(), "OYUNDA")


if __name__ == "__main__":
    unittest.main()
