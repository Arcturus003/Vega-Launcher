"""
Vega Launcher — UI Sound Effects Manager (sound_manager.py)
Plays the WAV files game_assets.py made from the player's own Minecraft, via QSoundEffect.
Without an installed game there are none, and every play call does nothing.
"""

import os
import time
from typing import Dict, List
from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtMultimedia import QSoundEffect

from game_assets import SOUNDS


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
        self.sounds_dir = sounds_dir
        self._enabled = True
        self._volume = 70  # 0 to 100
        self._effects: Dict[str, QSoundEffect] = {}
        self._click_voices: List[QSoundEffect] = []
        self._click_voice_idx = 0
        self._last_click_time = 0.0
        self._last_sound_times: Dict[str, float] = {}
        self._sound_cooldown = 0.14
        self.load(sounds_dir)

    def load(self, sounds_dir: str):
        """Load the WAV files of the folder that are not loaded yet; never writes to it."""
        self.sounds_dir = sounds_dir
        if not self.sounds_dir or not os.path.isdir(self.sounds_dir):
            return

        vol_float = self._volume / 100.0
        for name in SOUNDS:
            if name in self._effects:
                continue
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
        if not self._click_voices and os.path.isfile(click_path):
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
        if sound_name == "break":
            QTimer.singleShot(1000, lambda: self.play("fizz", force=force))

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


def ui_sound(name: str) -> None:
    """Play one of game_assets.SOUNDS; a sound problem never stops the action it belongs to."""
    try:
        SoundManager.get_instance().play(name)
    except Exception as e:
        print(f"[SoundManager] '{name}' could not be played: {e}")
