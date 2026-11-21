import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from sound_manager import SoundManager, SOUND_VERSION
from PySide6.QtCore import QUrl
from installed_mods import InstalledModsPanel
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])


class TestSoundManager(unittest.TestCase):
    def test_sound_version_file_and_cache_invalidation(self):
        """Verifies that .sound_version is written and stale assets trigger regeneration."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            # Create a stale .sound_version file with version 1
            version_file = os.path.join(tmp_dir, ".sound_version")
            with open(version_file, "w", encoding="utf-8") as f:
                f.write("1")

            # Initialize a new SoundManager with tmp_dir
            mgr = SoundManager(sounds_dir=tmp_dir)
            self.assertTrue(os.path.exists(version_file))
            with open(version_file, "r", encoding="utf-8") as f:
                current_ver = f.read().strip()
            self.assertEqual(current_ver, str(SOUND_VERSION))

            # Verify all expected wav files were generated
            for sname in ["click.wav", "launch.wav", "levelup.wav", "error.wav", "door_open.wav", "door_close.wav"]:
                fpath = os.path.join(tmp_dir, sname)
                self.assertTrue(os.path.exists(fpath))
                self.assertGreater(os.path.getsize(fpath), 0)

            # Release file handles held by QSoundEffect
            for eff in mgr._effects.values():
                eff.setSource(QUrl())
            for v in mgr._click_voices:
                v.setSource(QUrl())
            mgr._effects.clear()
            mgr._click_voices.clear()

    def test_door_sound_mapping_and_sound_version(self):
        """Verify door sounds use modern authentic wooden door audio and SoundManager version is bumped."""
        import sound_manager
        self.assertGreaterEqual(sound_manager.SOUND_VERSION, 10)
        # Check door sound wav files exist and have non-zero size
        sounds_dir = sound_manager.get_sounds_dir()
        open_wav = os.path.join(sounds_dir, "door_open.wav")
        close_wav = os.path.join(sounds_dir, "door_close.wav")
        bookshelf_wav = os.path.join(sounds_dir, "bookshelf_insert.wav")
        self.assertTrue(os.path.exists(open_wav), f"Missing {open_wav}")
        self.assertTrue(os.path.exists(close_wav), f"Missing {close_wav}")
        self.assertTrue(os.path.exists(bookshelf_wav), f"Missing {bookshelf_wav}")
        self.assertGreater(os.path.getsize(open_wav), 1000)
        self.assertGreater(os.path.getsize(close_wav), 1000)
        self.assertGreater(os.path.getsize(bookshelf_wav), 1000)

        sm = sound_manager.SoundManager.get_instance()
        self.assertTrue(hasattr(sm, "play_bookshelf_insert"))
        self.assertTrue(hasattr(sm, "play_subtab"))

    def test_installed_mods_subtab_sound(self):
        """Verify switch_sub_tab plays bookshelf_insert only on tab change."""
        from unittest.mock import patch, MagicMock
        from installed_mods import InstalledModsPanel
        panel = InstalledModsPanel()
        panel.sub_stack.setCurrentIndex(0)

        with patch("sound_manager.SoundManager.play_bookshelf_insert") as mock_play:
            # Clicking the same tab (0) should NOT play sound
            panel.switch_sub_tab(0, play_sound=True)
            mock_play.assert_not_called()

            # Switching to tab 1 should play sound once
            panel.switch_sub_tab(1, play_sound=True)
            mock_play.assert_called_once()
        panel.deleteLater()



class TestSoundManagerSafeHelpers(unittest.TestCase):
    def test_safe_helpers_no_throw(self):
        from sound_manager import SoundManager
        # Must execute cleanly without raising exceptions even in test runner
        SoundManager.safe_click()
        SoundManager.safe_error()
        SoundManager.safe_play("launch")
