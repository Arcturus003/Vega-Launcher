"""
Vega Launcher — Particle pictures and sounds from the player's own Minecraft (game_assets.py)
They belong to Mojang, so the launcher does not ship them: it copies them on the player's computer
from the installed game into a cache folder. Without an installed game there are simply none.
"""

import glob
import json
import os
import wave
import zipfile

from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat

PARTICLES = (
    [f"effect_{i}" for i in range(8)] + [f"sga_{chr(c)}" for c in range(ord("a"), ord("z") + 1)]
    + [f"glitter_{i}" for i in range(8)] + ["enchanted_hit", "glint", "glow"]
    + [f"{kind}_{i}" for kind in ("sculk_soul", "soul") for i in range(11)]
    + [f"spark_{i}" for i in range(8)] + ["flame", "soul_fire_flame"]
)

# launcher sound -> (the game's sound file, pitch)
SOUNDS = {
    "click": ("random/click_stereo", 1.0),
    "launch": ("portal/trigger", 1.0),
    "levelup": ("random/levelup", 1.0),
    "error": ("random/anvil_land", 1.0),
    "door_open": ("block/wooden_door/open", 1.0),
    "door_close": ("block/wooden_door/close", 1.0),
    "book_flip": ("item/book/open_flip1", 1.0),
    "enderchest_open": ("block/enderchest/open", 1.0),
    "enderchest_close": ("block/enderchest/close", 1.0),
    "break": ("random/break", 1.0),
    "fizz": ("random/fizz", 1.0),
    "beacon_activate": ("block/beacon/activate", 1.0),
    "beacon_deactivate": ("block/beacon/deactivate", 1.0),
    "challenge_complete": ("ui/toast/challenge_complete", 1.0),
    "enchant": ("block/enchantment_table/enchant1", 1.0),
    "pop": ("random/pop", 1.0),
    "teleport": ("mob/endermen/portal", 1.0),
    "lever_on": ("random/click_stereo", 1.1),
    "lever_off": ("random/click_stereo", 0.8),
    "bookshelf_insert": ("block/chiseled_bookshelf/insert1", 1.0),
}
RATE = 44100


def _newest_first(pattern: str) -> list:
    return sorted(glob.glob(pattern), key=os.path.getmtime, reverse=True)


def copy_particles(mc_dir: str, out_dir: str) -> None:
    """Copy the particle pictures not in `out_dir` yet out of the installed game versions."""
    missing = {n for n in PARTICLES if not os.path.isfile(os.path.join(out_dir, f"{n}.png"))}
    for jar in _newest_first(os.path.join(glob.escape(mc_dir), "versions", "*", "*.jar")):
        if not missing:
            return
        try:
            with zipfile.ZipFile(jar) as z:
                for name in missing & {n[len("assets/minecraft/textures/particle/"):-4] for n in z.namelist()
                                       if n.startswith("assets/minecraft/textures/particle/")}:
                    target = os.path.join(out_dir, f"{name}.png")
                    with open(target + ".part", "wb") as f:
                        f.write(z.read(f"assets/minecraft/textures/particle/{name}.png"))
                    os.replace(target + ".part", target)
                    missing.discard(name)
        except (OSError, zipfile.BadZipFile) as e:  # half-downloaded version: another one may have it
            print(f"[GameAssets] {os.path.basename(jar)} skipped: {e}")


def find_sounds(mc_dir: str, out_dir: str) -> list:
    """(launcher sound, the game's .ogg file, pitch) for every sound not in `out_dir` yet that the installed game has."""
    missing = {n for n in SOUNDS if not os.path.isfile(os.path.join(out_dir, f"{n}.wav"))}
    found = []
    for index in _newest_first(os.path.join(glob.escape(mc_dir), "assets", "indexes", "*.json")):
        if not missing:
            break
        try:
            with open(index, encoding="utf-8") as f:
                objects = json.load(f)["objects"]
            for name in sorted(missing):
                source, pitch = SOUNDS[name]
                digest = objects.get(f"minecraft/sounds/{source}.ogg", {}).get("hash", "")
                path = os.path.join(mc_dir, "assets", "objects", digest[:2], digest)
                if digest and os.path.isfile(path):
                    found.append((name, path, pitch))
                    missing.discard(name)
        except (OSError, ValueError, KeyError, AttributeError, TypeError) as e:
            print(f"[GameAssets] {os.path.basename(index)} skipped: {e}")
    return found


class _ScanThread(QThread):
    scanned = Signal(list)

    def __init__(self, mc_dir, particles_dir, sounds_dir, parent=None):
        super().__init__(parent)
        self._dirs = mc_dir, particles_dir, sounds_dir

    def run(self):
        mc_dir, particles_dir, sounds_dir = self._dirs
        sounds = []
        try:
            os.makedirs(particles_dir, exist_ok=True)
            os.makedirs(sounds_dir, exist_ok=True)
            copy_particles(mc_dir, particles_dir)
            sounds = find_sounds(mc_dir, sounds_dir)
        except Exception as e:
            print(f"[GameAssets] scan failed: {e}")
        self.scanned.emit(sounds)


class GameAssets(QObject):
    """Fills the cache in the background; `ready` fires when there may be something new in it."""

    ready = Signal()

    def __init__(self, mc_dir: str, cache_dir: str, parent=None):
        super().__init__(parent)
        self.mc_dir = mc_dir
        self.particles_dir = os.path.join(cache_dir, "particles")
        self.sounds_dir = os.path.join(cache_dir, "sounds")
        self.busy = False
        self._thread = None
        self._queue = []
        self._name = ""
        self._pcm = bytearray()
        self._decoder = None

    def refresh(self):
        """Look for what is still missing. Does nothing when all is there, no game is installed or it is already looking."""
        if self.busy:
            return
        if (all(os.path.isfile(os.path.join(self.particles_dir, f"{n}.png")) for n in PARTICLES)
                and all(os.path.isfile(os.path.join(self.sounds_dir, f"{n}.wav")) for n in SOUNDS)):
            return
        if not os.path.isdir(os.path.join(self.mc_dir, "versions")):
            return
        self.busy = True
        # Kept until the next scan: deleted from its own signal, it made Qt abort
        self._thread = _ScanThread(self.mc_dir, self.particles_dir, self.sounds_dir, self)
        self._thread.scanned.connect(self._on_scanned)
        self._thread.start()

    def stop(self):
        self._queue = []
        if self._decoder is not None:
            self._decoder.stop()
        if self._thread is not None:
            self._thread.wait(5000)

    def _on_scanned(self, sounds):
        self._queue = sounds
        self.ready.emit()  # the pictures
        self._decode_next()

    def _decode_next(self):
        """The launcher's player reads only WAV, the game has OGG. One file at a time, without blocking the window."""
        self._pcm = bytearray()
        had_sounds = self._decoder is not None
        if had_sounds:
            self._decoder.deleteLater()  # one per file: used again, it gives no sound
            self._decoder = None
        if not self._queue:
            self.busy = False
            if had_sounds:
                self.ready.emit()
            return
        self._name, path, pitch = self._queue.pop(0)
        fmt = QAudioFormat()
        fmt.setSampleRate(round(RATE / pitch))  # played back at RATE, this changes the pitch
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.Int16)
        self._decoder = QAudioDecoder(self)
        self._decoder.bufferReady.connect(self._on_buffer)
        self._decoder.finished.connect(self._on_decoded)
        self._decoder.error.connect(self._on_decode_error)
        self._decoder.setAudioFormat(fmt)
        self._decoder.setSource(QUrl.fromLocalFile(path))
        self._decoder.start()

    def _on_buffer(self):
        while self._decoder is not None and self._decoder.bufferAvailable():
            self._pcm.extend(bytes(self._decoder.read().constData()))

    def _on_decoded(self):
        target = os.path.join(self.sounds_dir, f"{self._name}.wav")
        try:
            if self._pcm:
                with wave.open(target + ".part", "wb") as w:
                    w.setnchannels(2)
                    w.setsampwidth(2)
                    w.setframerate(RATE)
                    w.writeframes(bytes(self._pcm))
                os.replace(target + ".part", target)
        except OSError as e:
            print(f"[GameAssets] '{self._name}' not saved: {e}")
        QTimer.singleShot(0, self._decode_next)  # not from inside the decoder's own signal

    def _on_decode_error(self, *_):
        print(f"[GameAssets] '{self._name}' could not be decoded: {self._decoder.errorString()}")
        QTimer.singleShot(0, self._decode_next)
