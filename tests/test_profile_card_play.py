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


if __name__ == "__main__":
    unittest.main()
