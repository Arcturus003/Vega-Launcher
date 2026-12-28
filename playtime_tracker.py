import os
import time

from PySide6.QtCore import QThread, Signal

# Lines a mod loader writes when it refuses to start. The loader then shows its
# own error window and the process stays alive until the user closes it.
LOADER_FATAL_MARKERS = (
    "Incompatible mods found!",   # Fabric
    "Mod resolution failed",      # older Fabric
    "Incompatible mod set!",      # Quilt
)
_LOG_WATCH_SECONDS = 180  # loader errors happen at startup only


def find_loader_error(text):
    for marker in LOADER_FATAL_MARKERS:
        if marker in text:
            return marker
    return None


class PlaytimeTrackerThread(QThread):
    tracking_finished = Signal(str, int) # pid, elapsed_seconds
    loader_error = Signal(str)  # marker line found in latest.log

    def __init__(self, process, pid, log_path=None):
        super().__init__()
        self.process = process
        self.pid = str(pid)
        self.log_path = log_path
        self.exit_code = 0
        self._log_pos = 0  # what _check_log has already read
        self._log_tail = b""
        self._is_running = True

    def stop(self):
        self._is_running = False

    def _check_log(self, start_time):
        """Return a loader error from this run's latest.log, or None."""
        try:
            if os.path.getmtime(self.log_path) < start_time - 2:
                return None  # still the previous run's log
            with open(self.log_path, "rb") as f:
                if f.seek(0, os.SEEK_END) < self._log_pos:  # the game started a new log
                    self._log_pos, self._log_tail = 0, b""
                f.seek(self._log_pos)
                new = f.read(2_000_000)
            self._log_pos += len(new)
            text = self._log_tail + new
            self._log_tail = text[-100:]  # a marker may be only half written
            return find_loader_error(text.decode("utf-8", "ignore"))
        except OSError:
            return None

    def run(self):
        start_time = time.time()  # wall clock, compared with the log's mtime
        started = time.monotonic()  # elapsed time; a clock change must not alter playtime
        watch_log = bool(self.log_path)
        while self._is_running:
            if self.process is None or not hasattr(self.process, "poll"):
                break
            try:
                rc = self.process.poll()
                if rc is not None:
                    self.exit_code = rc
                    break
            except Exception:
                break
            if watch_log:
                if time.monotonic() - started > _LOG_WATCH_SECONDS:
                    watch_log = False
                else:
                    marker = self._check_log(start_time)
                    if marker:
                        watch_log = False
                        self.loader_error.emit(marker)
            time.sleep(0.5)
        elapsed = max(0, int(time.monotonic() - started))
        self.tracking_finished.emit(self.pid, elapsed)
