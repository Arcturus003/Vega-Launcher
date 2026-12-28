"""GitHub Releases tabanli otomatik guncelleme.

Akis: arka planda (QThread) latest release sorgulanir -> surum yeniyse kullaniciya
sorulur -> .exe asset'i ilerleme ile indirilir -> Inno Setup sessiz modda
calistirilir -> uygulama kapanir. Setup bittikten sonra setup.iss [Run]
bolumu uygulamayi yeniden baslatir.
Cevrimdisi / rate-limit / herhangi bir hata durumunda sessizce hicbir sey yapmaz.
"""
import glob
import os
import re
import shutil
import sys
import json
import tempfile
import time
import urllib.request

from PySide6.QtCore import QObject, QThread, Signal, Qt
from PySide6.QtWidgets import QMessageBox, QProgressDialog, QApplication
from i18n import tx

GITHUB_REPO = "Arcturus003/Vega-Launcher"
LATEST_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
USER_AGENT = "VegaLauncher-Updater"


def parse_version(text):
    """'v1.2.3' / '1.2' / '1.2.3-beta' -> (1, 2, 3). Gecersizse None."""
    if not text:
        return None
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", str(text))
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(remote, local):
    r, l = parse_version(remote), parse_version(local)
    if r is None or l is None:
        return False
    n = max(len(r), len(l))
    r = r + (0,) * (n - len(r))
    l = l + (0,) * (n - len(l))
    return r > l


def pick_installer_asset(release):
    """Release icinden kurulum .exe'sini sec (Setup iceren tercih edilir)."""
    assets = [a for a in (release.get("assets") or [])
              if str(a.get("name", "")).lower().endswith(".exe") and a.get("browser_download_url")]
    if not assets:
        return None
    for a in assets:
        if "setup" in a["name"].lower():
            return a
    return assets[0]


class UpdateCheckThread(QThread):
    update_available = Signal(str, str, str, int)  # tag, url, name, size
    no_update = Signal()
    check_failed = Signal(str)

    def __init__(self, current_version, parent=None):
        super().__init__(parent)
        self.current_version = current_version
        self.asset_digest = ""

    def run(self):
        remove_old_downloads()
        try:
            req = urllib.request.Request(LATEST_URL, headers={
                "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                release = json.loads(resp.read().decode("utf-8"))
            if release.get("draft") or release.get("prerelease"):
                self.no_update.emit()
                return
            tag = release.get("tag_name", "")
            if not is_newer(tag, self.current_version):
                self.no_update.emit()
                return
            asset = pick_installer_asset(release)
            if not asset:
                self.no_update.emit()
                return
            # GitHub computes this for every uploaded asset; without it the installer can't be verified.
            digest = str(asset.get("digest") or "").strip().lower()
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                raise RuntimeError("Release asset has no SHA-256 digest; refusing unverified installer")
            self.asset_digest = digest
            self.update_available.emit(tag, asset["browser_download_url"],
                                       asset["name"], int(asset.get("size") or 0))
        except Exception as e:  # offline, 403 rate limit, JSON hatasi...
            print(f"[Updater] Guncelleme kontrolu atlandi: {e}")
            self.check_failed.emit(str(e))


def remove_old_downloads():
    """Delete installers left by earlier updates. A day old, so one that is still being used is not touched."""
    for path in glob.glob(os.path.join(glob.escape(tempfile.gettempdir()), "vega_update_*")):
        try:
            if time.time() - os.path.getmtime(path) > 86400:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


class UpdateDownloadThread(QThread):
    progress = Signal(int)            # 0-100, bilinmiyorsa -1
    download_finished = Signal(bool, str)  # basari, dosya yolu / hata mesaji

    def __init__(self, url, filename, parent=None, lang="tr", expected_digest=""):
        super().__init__(parent)
        self.url = url
        self.filename = os.path.basename(filename) or "VegaLauncher_Setup.exe"
        self.lang = lang
        self.expected_digest = str(expected_digest or "").strip()
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        import hashlib
        temp_dir = tempfile.mkdtemp(prefix="vega_update_")
        dest = os.path.join(temp_dir, self.filename)
        part = dest + ".part"
        hasher = hashlib.sha256()
        try:
            req = urllib.request.Request(self.url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as resp, open(part, "wb") as f:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    if self._cancel:
                        raise RuntimeError(tx("Cancelled", "İptal edildi", self.lang))
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    hasher.update(chunk)
                    done += len(chunk)
                    self.progress.emit(int(done * 100 / total) if total else -1)
            if total and done != total:
                raise RuntimeError(tx("Incomplete download", "İndirme eksik kaldı", self.lang))
            expected_hex = self.expected_digest.lower().removeprefix("sha256:")
            if not expected_hex or hasher.hexdigest() != expected_hex:
                raise RuntimeError(tx("Installer SHA-256 verification failed", "Kurulum dosyası SHA-256 doğrulaması başarısız", self.lang))
            if os.path.exists(dest):
                os.remove(dest)
            os.replace(part, dest)
            self.download_finished.emit(True, dest)
        except Exception as e:
            try:
                shutil.rmtree(temp_dir, ignore_errors=True)
            except Exception:
                pass
            self.download_finished.emit(False, str(e))


def launch_installer(path):
    """Kurulumu sessiz baslat. ShellExecute UAC yukseltmesini destekler."""
    args = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /SP-"
    if sys.platform == "win32":
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(None, "open", path, args, None, 1)
        if rc <= 32 and rc != 5:  # 5 = the user declined UAC; don't ask a second time
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", path, args, None, 1)
        return rc > 32
    return False


class AppUpdater(QObject):
    """Ana pencereye bagli guncelleyici. Thread referanslarini tutar."""

    def __init__(self, parent_window, current_version):
        super().__init__(parent_window if isinstance(parent_window, QObject) else None)
        self.window = parent_window
        self.current_version = current_version
        self._threads = []
        self._last_check_thread = None
        self._progress_dialog = None

    def _lang(self):
        if self.window and hasattr(self.window, "settings") and isinstance(self.window.settings, dict):
            return self.window.settings.get("language", "tr")
        return getattr(self.window, "lang", "tr")

    def _keep(self, t):
        self._threads.append(t)
        t.finished.connect(lambda t=t: self._threads.remove(t) if t in self._threads else None)

    def check(self, manual=False):
        if getattr(self, "_last_check_thread", None) and self._last_check_thread.isRunning():
            return False
        if self._progress_dialog is not None:
            return False
        lang = self._lang()
        btn = getattr(self.window, "btn_check_updates", None) if self.window else None
        if btn and hasattr(btn, "setEnabled"):
            btn.setEnabled(False)
        t = UpdateCheckThread(self.current_version)
        self._last_check_thread = t
        if btn and hasattr(btn, "setEnabled"):
            t.finished.connect(lambda b=btn: b.setEnabled(True))
        t.update_available.connect(self._on_update_available)
        if manual:
            t.no_update.connect(lambda lang=lang: QMessageBox.information(
                self.window,
                tx("Up to Date", "Güncel", lang),
                tx(f"Vega Launcher is up to date! (Version: v{self.current_version})", f"Vega Launcher güncel! (Sürüm: v{self.current_version})", lang)
            ))
            t.check_failed.connect(lambda err, lang=lang: QMessageBox.warning(
                self.window,
                tx("Update Check", "Güncelleme Kontrolü", lang),
                tx(f"Could not reach update server:\n{err}", f"Güncelleme sunucusuna ulaşılamadı:\n{err}", lang)
            ))
        self._keep(t)
        t.start()
        return True

    def _on_update_available(self, tag, url, name, size):
        lang = self._lang()
        size_txt = f" ({size / 1024 / 1024:.1f} MB)" if size else ""
        ans = QMessageBox.question(
            self.window,
            tx("Update", "Güncelleme", lang),
            tx(f"A new version is available ({tag}){size_txt}. Update now?\n\n"
                f"Current version: v{self.current_version}", f"Yeni sürüm var ({tag}){size_txt}. Şimdi güncellensin mi?\n\n"
                f"Mevcut sürüm: v{self.current_version}", lang),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if ans != QMessageBox.Yes:
            return
        dlg = QProgressDialog(
            tx("Downloading update...", "Güncelleme indiriliyor...", lang),
            tx("Cancel", "İptal", lang),
            0, 100, self.window
        )
        dlg.setWindowTitle(tx("Vega Launcher Update", "Vega Launcher Güncelleme", lang))
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setValue(0)
        self._progress_dialog = dlg

        digest = getattr(getattr(self, "_last_check_thread", None), "asset_digest", "")
        t = UpdateDownloadThread(url, name, lang=lang, expected_digest=digest)
        t.progress.connect(self._on_progress)
        t.download_finished.connect(self._on_download_finished)
        dlg.canceled.connect(t.cancel)
        self._keep(t)
        t.start()
        dlg.show()

    def _on_progress(self, pct):
        dlg = self._progress_dialog
        if not dlg:
            return
        if pct < 0:
            dlg.setRange(0, 0)
        else:
            dlg.setRange(0, 100)
            dlg.setValue(pct)

    def _on_download_finished(self, ok, result):
        lang = self._lang()
        dlg, self._progress_dialog = self._progress_dialog, None
        was_canceled = dlg.wasCanceled() if dlg else False
        if dlg:
            dlg.close()
        if not ok or was_canceled:  # Cancel can race the last chunk; it still means no install
            if not ok and not was_canceled:
                QMessageBox.warning(
                    self.window,
                    tx("Update", "Güncelleme", lang),
                    tx(f"Could not download update:\n{result}", f"Güncelleme indirilemedi:\n{result}", lang)
                )
            return
        # Close first: closeEvent may be refused (game/server running), and a silent installer
        # started before that "No" would still replace files under the running app.
        if self.window is not None and not self.window.close():
            return
        if not launch_installer(result):
            QMessageBox.warning(
                None,
                tx("Update", "Güncelleme", lang),
                tx(f"Could not start installer. You can run it manually:\n{result}", f"Kurulum başlatılamadı. Elle çalıştırabilirsiniz:\n{result}", lang)
            )
        app = QApplication.instance()
        if app is not None:
            app.quit()
