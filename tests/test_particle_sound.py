import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from particle_overlay import ParticleOverlay  # noqa: E402
from sound_manager import SoundManager  # noqa: E402


class ParticleAndSoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_particle_overlay_renders_and_switches_presets_offscreen(self):
        parent = QWidget()
        parent.resize(640, 480)
        overlay = ParticleOverlay(parent)
        overlay.resize(640, 480)
        self.assertEqual(set(overlay._raw_sequences), {"portal"})
        portal = overlay._raw_sequences["portal"]

        for preset in overlay.PRESETS:
            overlay.set_preset(preset)
            self.assertTrue(overlay._active_sprites)
            overlay.set_opacity_percent(60)
            img = QImage(640, 480, QImage.Format_ARGB32)
            img.fill(0)
            overlay.render(img)

        self.assertEqual(set(overlay._raw_sequences), set(overlay.PRESETS) - {"all"})
        self.assertIs(overlay._raw_sequences["portal"], portal)

        overlay.pause()
        self.assertFalse(overlay.timer.isActive())
        overlay.resume()
        overlay.set_enabled(False)
        self.assertFalse(overlay.is_enabled())
        overlay.deleteLater()
        parent.deleteLater()
        self.app.processEvents()

    def test_sound_manager_loads_readonly_without_writing_or_fallback_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Empty dir: no files written, no .sound_version created, safe to call play()
            sm = SoundManager(sounds_dir=tmp)
            self.assertEqual(os.listdir(tmp), [])
            sm.set_volume(50)
            self.assertEqual(sm._volume, 50)
            sm.play_click(force=True)
            sm.play_levelup(force=True)
            sm.deleteLater()

        # Real bundled assets/sounds directory loads cleanly
        real_sounds = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "sounds")
        if os.path.isdir(real_sounds):
            sm2 = SoundManager(sounds_dir=real_sounds)
            self.assertIn("click", sm2._effects)
            self.assertEqual(len(sm2._click_voices), 4)
            sm2.deleteLater()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
