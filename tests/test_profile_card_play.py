import unittest
from unittest.mock import MagicMock

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

import i18n
import theme_manager
from launch_flow import LaunchFlowMixin
from ui_components import ActionBar, CardPlayButton


class _HostWithActionBar(LaunchFlowMixin):
    def __init__(self, action_bar):
        self.action_bar = action_bar
        self.particle_overlay = None
        self.sound_mgr = None
        self._status = MagicMock()

    def statusBar(self):
        return self._status

    def isVisible(self):
        return True

    def isMinimized(self):
        return False


class TestCardPlayMirror(unittest.TestCase):
    def setUp(self):
        self.bar = ActionBar()
        self.card = CardPlayButton()
        self.bar.attach_card_button(self.card)

    def tearDown(self):
        i18n.set_language("tr")
        # Unparented widgets left for interpreter shutdown crash PySide on exit; delete them while Qt is alive.
        import shiboken6
        for w in (self.card, self.bar):
            if shiboken6.isValid(w):
                shiboken6.delete(w)

    def test_text_and_enabled_mirror(self):
        self.bar.play_btn.setText("İndiriliyor...")
        self.bar.play_btn.setEnabled(False)
        self.assertEqual(self.card.text(), "İndiriliyor...")
        self.assertFalse(self.card.isEnabled())

    def test_progress_mirror_and_reset_on_hide(self):
        self.bar.progress.setVisible(True)
        self.bar.progress.setRange(0, 100)
        self.bar.progress.setValue(40)
        self.assertEqual(self.card.progress_value(), 40)
        self.card.set_subtext("Java")
        self.bar.progress.setVisible(False)
        self.assertIsNone(self.card.progress_value())
        self.assertEqual(self.card.subtext(), "")

    def test_late_progress_value_after_hide_leaves_card_idle(self):
        self.bar.progress.setVisible(True)
        self.bar.progress.setValue(30)
        self.bar.progress.setVisible(False)
        self.bar.progress.setValue(70)  # queued progress_val arriving after the download finished
        self.assertIsNone(self.card.progress_value())

    def test_language_switch_mirrors(self):
        self.bar.play_btn.setText("İndiriliyor...")
        self.bar.set_language("en")
        self.assertEqual(self.card.text(), "Downloading...")

    def test_launch_error_resets_both(self):
        host = _HostWithActionBar(self.bar)
        self.bar.play_btn.setEnabled(False)
        self.bar.progress.setVisible(True)
        self.bar.progress.setValue(55)
        host.on_launch_error("x")
        self.assertEqual(self.card.text(), "OYNA")
        self.assertTrue(self.card.isEnabled())
        self.assertIsNone(self.card.progress_value())

    def test_card_theme_uses_theme_primary(self):
        self.card.set_theme("nether_crimson")
        self.assertEqual(
            self.card._fill_color.name().lower(),
            theme_manager.get_theme("nether_crimson")["primary"].lower(),
        )

    def test_attach_copies_current_state(self):
        bar = ActionBar()
        bar.play_btn.setText("OYUNDA")
        bar.play_btn.setEnabled(False)
        card = CardPlayButton()
        bar.attach_card_button(card)
        self.assertEqual(card.text(), "OYUNDA")
        self.assertFalse(card.isEnabled())


class TestSlimBarFits(unittest.TestCase):
    def test_long_profile_name_elides_and_rows_fit_height(self):
        from PySide6.QtWidgets import QLabel
        bar = ActionBar()
        name = "Create Ultimate Selection 2  Create Aeronautics (Sky Edition)"
        bar.pack_name.setText(name)
        bar.set_profile_badges("1.21.1", "neoforge", 4096)
        bar.resize(700, 52)
        bar.show(); app.processEvents()
        try:
            shown = QLabel.text(bar.pack_name)
            self.assertTrue(shown.endswith("…"))
            self.assertLessEqual(bar.pack_name.fontMetrics().horizontalAdvance(shown), bar.pack_name.width())
            self.assertEqual(bar.pack_name.toolTip(), name)
            # Ad + rozet satırı 52px çubuğa (4px üst/alt boşlukla) sığmalı; üst üste binmemeli.
            m = bar.layout().contentsMargins()
            self.assertLessEqual(bar.info_layout.sizeHint().height(), 52 - m.top() - m.bottom())
            self.assertLessEqual(bar.pack_name.geometry().bottom(), bar.badge_ver.geometry().top())
        finally:
            bar.hide()


class TestNavIcons(unittest.TestCase):
    def test_nav_buttons_have_icons_and_original_labels(self):
        from ui_components import NavBar
        nav = NavBar()
        try:
            for key in ("home", "packs", "mods", "shaders", "server"):
                self.assertFalse(nav.btns[key].icon().pixmap(18, 18).isNull(), key)  # file actually loaded
            self.assertEqual(nav.btns["home"].text(), "Profiller")
            self.assertEqual(nav.btns["server"].text(), "Sunucum")
        finally:
            import shiboken6
            shiboken6.delete(nav)


class TestSlimBarInLauncher(unittest.TestCase):
    def setUp(self):
        import tempfile
        from main import VegaLauncher
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.launcher = VegaLauncher(data_dir=self.tmp_dir.name)
        self.launcher.settings["sound_enabled"] = False
        if getattr(self.launcher, "sound_mgr", None):
            self.launcher.sound_mgr.set_enabled(False)

    def tearDown(self):
        self.launcher.close()
        i18n.set_language("tr")
        self.tmp_dir.cleanup()

    def test_slim_bar_hidden_only_on_home(self):
        L = self.launcher
        L.switch_tab("packs")
        L.switch_tab("home")
        self.assertTrue(L.action_bar.isHidden())
        L.switch_tab("packs")
        self.assertFalse(L.action_bar.isHidden())
        self.assertEqual(L.action_bar.maximumHeight(), 52)

    def test_back_to_java_keeps_bar_hidden_on_profiles(self):
        L = self.launcher
        L.nav_bar.game_selector.setCurrentText("Minecraft for Windows")
        L.nav_bar.game_selector.setCurrentText("Minecraft: Java Edition")
        self.assertEqual(L._current_tab_key, "home")
        self.assertTrue(L.action_bar.isHidden())

    def test_bedrock_mode_never_shows_java_bar(self):
        L = self.launcher
        L.nav_bar.game_selector.setCurrentText("Minecraft for Windows")
        L.switch_tab("settings")
        self.assertTrue(L.action_bar.isHidden())

    def test_status_message_feeds_subtext_only_while_busy(self):
        L = self.launcher
        L.statusBar().showMessage("Aktif Profil: X")
        self.assertEqual(L.card_play_btn.subtext(), "")
        L.action_bar.play_btn.setEnabled(False)
        L.action_bar.progress.setVisible(True)
        L.statusBar().showMessage("İndiriliyor: libraries")
        self.assertEqual(L.card_play_btn.subtext(), "İndiriliyor: libraries")
        self.assertTrue(L.statusBar().isHidden())


if __name__ == "__main__":
    unittest.main()
