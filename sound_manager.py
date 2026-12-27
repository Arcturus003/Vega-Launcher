"""
Vega Launcher — UI Sound Effects Manager (sound_manager.py)
Loads bundled 44.1kHz WAV sound effects read-only from assets/sounds/ via QSoundEffect.
"""

import os
import sys
import time
from typing import Dict, List
from PySide6.QtCore import QObject, QUrl
from PySide6.QtMultimedia import QSoundEffect


SOUND_NAMES = (
    "click",
    "launch",
    "levelup",
    "error",
    "door_open",
    "door_close",
    "book_flip",
    "enderchest_open",
    "enderchest_close",
    "break",
    "fizz",
    "beacon_activate",
    "beacon_deactivate",
    "challenge_complete",
    "amethyst_shimmer",
    "enchant",
    "pop",
    "teleport",
    "lever_on",
    "lever_off",
    "bookshelf_insert",
)


def get_sounds_dir() -> str:
    """
    Path resolver for bundled sound assets across dev, PyInstaller, and Inno Setup environments.
    Checks candidate directories in order:
    1. Executable directory (production installed root: <install_dir>/assets/sounds)
    2. PyInstaller _internal directory (<install_dir>/_internal/assets/sounds)
    3. PyInstaller temporary extraction directory (sys._MEIPASS/assets/sounds)
    4. Module directory (development / python main.py: <repo>/assets/sounds)
    """
    candidates = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        candidates.append(os.path.join(exe_dir, "assets", "sounds"))
        candidates.append(os.path.join(exe_dir, "_internal", "assets", "sounds"))
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        candidates.append(os.path.join(meipass, "assets", "sounds"))
    mod_dir = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(mod_dir, "assets", "sounds"))
    parent_dir = os.path.dirname(mod_dir)
    candidates.append(os.path.join(parent_dir, "assets", "sounds"))

    for c in candidates:
        if os.path.isdir(c):
            return c
    return candidates[0]


class SoundManager(QObject):
    """Singleton audio manager for Vega Launcher UI sound effects."""

    _instance = None

    @classmethod
    def get_instance(cls, parent=None, sounds_dir: str = None):
        if cls._instance is None:
            cls._instance = SoundManager(parent=parent, sounds_dir=sounds_dir)
        return cls._instance

    def __init__(self, parent=None, sounds_dir: str = None):
        super().__init__(parent)
        self.sounds_dir = sounds_dir if sounds_dir else get_sounds_dir()
        self._enabled = True
        self._volume = 70  # 0 to 100
        self._effects: Dict[str, QSoundEffect] = {}
        self._click_voices: List[QSoundEffect] = []
        self._click_voice_idx = 0
        self._last_click_time = 0.0
        self._last_sound_times: Dict[str, float] = {}
        self._sound_cooldown = 0.14
        self._init_sounds()

    def _init_sounds(self):
        """Load bundled WAV files read-only; never writes to Program Files or blocks the UI thread."""
        if not self.sounds_dir or not os.path.isdir(self.sounds_dir):
            return

        vol_float = self._volume / 100.0
        for name in SOUND_NAMES:
            file_path = os.path.join(self.sounds_dir, f"{name}.wav")
            if not os.path.isfile(file_path):
                continue
            try:
                effect = QSoundEffect(self)
                effect.setSource(QUrl.fromLocalFile(file_path))
                effect.setVolume(vol_float)
                self._effects[name] = effect
            except Exception as e:
                print(f"[SoundManager] Sound '{name}' load warning: {e}")

        # Dedicated voice pool for UI click feedback (4 round-robin voices prevents clipping)
        click_path = os.path.join(self.sounds_dir, "click.wav")
        self._click_voices = []
        if os.path.isfile(click_path):
            click_url = QUrl.fromLocalFile(click_path)
            for _ in range(4):
                try:
                    voice = QSoundEffect(self)
                    voice.setSource(click_url)
                    voice.setVolume(vol_float)
                    self._click_voices.append(voice)
                except Exception:
                    pass

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)

    def is_enabled(self) -> bool:
        return self._enabled

    def set_volume(self, volume: int):
        self._volume = max(0, min(100, int(volume)))
        vol_float = self._volume / 100.0
        for effect in self._effects.values():
            try:
                effect.setVolume(vol_float)
            except Exception:
                pass
        for voice in self._click_voices:
            try:
                voice.setVolume(vol_float)
            except Exception:
                pass

    def play(self, sound_name: str, force: bool = False):
        if not self._enabled and not force:
            return
        if sound_name == "click":
            self.play_click(force=force)
            return

        now = time.time()
        last_t = self._last_sound_times.get(sound_name, 0.0)
        if now - last_t < getattr(self, "_sound_cooldown", 0.14):
            return
        self._last_sound_times[sound_name] = now

        effect = self._effects.get(sound_name)
        if effect:
            try:
                if effect.isPlaying():
                    effect.stop()
                effect.play()
            except Exception:
                pass

    def play_click(self, force: bool = False):
        if not self._enabled and not force:
            return
        now = time.time()
        # 50ms debounce
        if now - self._last_click_time < 0.05:
            return
        self._last_click_time = now

        if self._click_voices:
            try:
                voice = self._click_voices[self._click_voice_idx % len(self._click_voices)]
                self._click_voice_idx += 1
                if voice.isPlaying():
                    voice.stop()
                voice.play()
                return
            except Exception:
                pass

        eff = self._effects.get("click")
        if eff:
            try:
                if eff.isPlaying():
                    eff.stop()
                eff.play()
            except Exception:
                pass

    def play_launch(self, force: bool = False):
        self.play("launch", force=force)

    def play_levelup(self, force: bool = False):
        self.play("levelup", force=force)

    def play_error(self, force: bool = False):
        self.play("error", force=force)

    def play_door_open(self, force: bool = False):
        self.play("door_open", force=force)

    def play_door_close(self, force: bool = False):
        self.play("door_close", force=force)

    def play_book_flip(self, force: bool = False):
        self.play("book_flip", force=force)

    def play_enderchest_open(self, force: bool = False):
        self.play("enderchest_open", force=force)

    def play_enderchest_close(self, force: bool = False):
        self.play("enderchest_close", force=force)

    def play_break(self, force: bool = False):
        if not self._enabled and not force:
            return
        self.play("break", force=force)
        try:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(1000, lambda: self.play("fizz", force=force))
        except Exception:
            pass

    def play_fizz(self, force: bool = False):
        self.play("fizz", force=force)

    def play_beacon_activate(self, force: bool = False):
        self.play("beacon_activate", force=force)

    def play_beacon_deactivate(self, force: bool = False):
        self.play("beacon_deactivate", force=force)

    def play_challenge_complete(self, force: bool = False):
        self.play("challenge_complete", force=force)

    def play_amethyst_shimmer(self, force: bool = False):
        self.play("amethyst_shimmer", force=force)

    def play_enchant(self, force: bool = False):
        self.play("enchant", force=force)

    def play_pop(self, force: bool = False):
        self.play("pop", force=force)

    def play_teleport(self, force: bool = False):
        self.play("teleport", force=force)

    def play_lever_on(self, force: bool = False):
        self.play("lever_on", force=force)

    def play_lever_off(self, force: bool = False):
        self.play("lever_off", force=force)

    def play_bookshelf_insert(self, force: bool = False):
        self.play("bookshelf_insert", force=force)

    play_subtab = play_bookshelf_insert
