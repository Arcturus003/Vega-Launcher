import hashlib
import io
import json
import os
import tempfile
import time
import unittest
import wave
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from game_assets import GameAssets  # noqa: E402
from particle_overlay import ParticleOverlay  # noqa: E402
from sound_manager import SoundManager, ui_sound  # noqa: E402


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

    def test_sound_manager_is_silent_without_files_and_never_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            sm = SoundManager(sounds_dir=tmp)
            sm.set_volume(50)
            self.assertEqual(sm._volume, 50)
            sm.play_click(force=True)
            sm.play("levelup", force=True)
            self.assertEqual(os.listdir(tmp), [])
            sm.deleteLater()
        self.app.processEvents()

    def test_ui_sound_plays_by_name_and_break_is_followed_by_fizz(self):
        sm = SoundManager()
        for name in ("pop", "break", "fizz"):
            sm._effects[name] = mock.Mock()
        with mock.patch.object(SoundManager, "get_instance", return_value=sm), \
                mock.patch("sound_manager.QTimer.singleShot") as later:
            ui_sound("pop")
            later.assert_not_called()
            ui_sound("break")
            sm._effects["fizz"].play.assert_not_called()
            later.call_args.args[1]()
        for name in ("pop", "break", "fizz"):
            sm._effects[name].play.assert_called_once()
        sm._effects.clear()
        sm.deleteLater()


class GameAssetsTests(unittest.TestCase):
    """Pictures and sounds come out of the player's own game."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mc, self.cache = os.path.join(tmp.name, "mc"), os.path.join(tmp.name, "cache")

    def _version(self, name, pictures, age):
        folder = os.path.join(self.mc, "versions", name)
        os.makedirs(folder)
        jar = os.path.join(folder, f"{name}.jar")
        with zipfile.ZipFile(jar, "w") as z:
            for picture, data in pictures.items():
                z.writestr(f"assets/minecraft/textures/particle/{picture}.png", data)
        os.utime(jar, (1e9 - age, 1e9 - age))

    def _sound(self, source, data):
        """Any format the decoder knows will do: the real files are OGG."""
        digest = hashlib.sha1(data).hexdigest()
        folder = os.path.join(self.mc, "assets", "objects", digest[:2])
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, digest), "wb") as f:
            f.write(data)
        index = os.path.join(self.mc, "assets", "indexes", "17.json")
        os.makedirs(os.path.dirname(index), exist_ok=True)
        objects = {}
        if os.path.exists(index):
            with open(index, encoding="utf-8") as f:
                objects = json.load(f)["objects"]
        objects[f"minecraft/sounds/{source}.ogg"] = {"hash": digest, "size": len(data)}
        with open(index, "w", encoding="utf-8") as f:
            json.dump({"objects": objects}, f)

    def _run(self, assets):
        assets.refresh()
        deadline = time.monotonic() + 20
        while assets.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertFalse(assets.busy)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)  # the last decoder lets go of its file

    def test_newest_game_first_and_a_broken_jar_is_skipped(self):
        self._version("new", {"flame": b"new"}, age=10)
        self._version("old", {"flame": b"old", "glint": b"old", "not_ours": b"x"}, age=20)
        self._version("broken", {}, age=0)
        with open(os.path.join(self.mc, "versions", "broken", "broken.jar"), "wb") as f:
            f.write(b"PK half a download")
        self._run(GameAssets(self.mc, self.cache))
        folder = os.path.join(self.cache, "particles")
        self.assertEqual(sorted(os.listdir(folder)), ["flame.png", "glint.png"])
        with open(os.path.join(folder, "flame.png"), "rb") as f:
            self.assertEqual(f.read(), b"new")

    def test_sounds_become_wav_and_a_bad_one_does_not_stop_the_rest(self):
        self._version("v", {}, age=0)
        tone = io.BytesIO()
        with wave.open(tone, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(b"\x00\x10\x00\xf0" * 5512)  # half a second
        self._sound("random/click_stereo", tone.getvalue())
        self._sound("random/anvil_land", b"not a sound")
        assets = GameAssets(self.mc, self.cache)
        self._run(assets)
        self.assertEqual(sorted(os.listdir(assets.sounds_dir)), ["click.wav", "lever_off.wav", "lever_on.wav"])
        length = {}
        for name in ("click", "lever_on", "lever_off"):
            with wave.open(os.path.join(assets.sounds_dir, f"{name}.wav")) as w:
                self.assertEqual((w.getframerate(), w.getnchannels()), (44100, 2))
                length[name] = w.getnframes() / 44100
        self.assertAlmostEqual(length["click"], 0.5, delta=0.05)
        self.assertLess(length["lever_on"], length["click"])  # higher pitch
        self.assertGreater(length["lever_off"], length["click"])  # lower pitch

        sm = SoundManager(sounds_dir=None)
        self.assertEqual(sm._effects, {})
        for _ in range(2):  # a second load must not double the voices
            sm.load(assets.sounds_dir)
        self.assertEqual((set(sm._effects), len(sm._click_voices)), ({"click", "lever_on", "lever_off"}, 4))
        sm.deleteLater()

    def test_no_game_means_no_work(self):
        assets = GameAssets(self.mc, self.cache)
        assets.refresh()
        self.assertFalse(assets.busy)
        self.assertFalse(os.path.exists(self.cache))

    def test_overlay_uses_dots_until_pictures_arrive(self):
        pictures = os.path.join(self.cache, "particles")
        os.makedirs(pictures)
        overlay = ParticleOverlay(sprites_dir=pictures)
        self.assertEqual(overlay._active_sequences, [])
        image = QImage(8, 8, QImage.Format_ARGB32)
        image.fill(0xFFFFFFFF)
        image.save(os.path.join(pictures, "effect_0.png"))
        overlay.reload_sprites()
        self.assertTrue(overlay._active_sequences)
        self.assertTrue(all(p.seq_frames for p in overlay.particles))
        overlay.deleteLater()


if __name__ == "__main__":
    unittest.main()
