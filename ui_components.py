from PySide6.QtWidgets import (QPushButton, QLabel, QProgressBar, QSpacerItem, QSizePolicy, QFrame,
                               QHBoxLayout, QVBoxLayout, QMenu)
from PySide6.QtCore import Qt, Signal, QPoint, QThread
from PySide6.QtGui import QIcon, QPixmap
import os
import re
import time
from asset_paths import asset_path
from i18n import tx
from sound_manager import ui_sound
from mc_versions import loader_title
from net import requests

_LAST_OPEN_TIMES: dict[str, float] = {}

# Workers whose dialog went away while they still ran. Qt aborts the app if a running QThread is
# destroyed, and quit()/wait() cannot stop a run() blocked on HTTP or file I/O, so such a worker
# loses its parent and stays referenced here until it ends.
_PARKED_THREADS = []


def exit_now(code: int) -> None:
    """End this process at once, whatever its threads do. On Windows os._exit still lets every DLL clean up, and that
    waits forever while Qt is opening the sound devices (seen up to 2 s after that began): the process stays in the
    background, and the launcher's keeps a new one from opening."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), code)  # -1 is this process
    os._exit(code)


def park_thread(thread, *signals):
    """Disconnect `signals` from `thread` and keep it alive until it finishes on its own."""
    import warnings
    for sig in signals:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # "nothing to disconnect" is fine
            try:
                sig.disconnect()
            except (RuntimeError, TypeError):
                pass
    if thread.isRunning():
        _PARKED_THREADS[:] = [t for t in _PARKED_THREADS if not t.isFinished()]
        thread.setParent(None)
        _PARKED_THREADS.append(thread)


def wait_for_backup_on_exit(is_running, cancel):
    """App close: let a running backup finish, or let the user give it up."""
    from PySide6.QtWidgets import QApplication, QProgressDialog
    dlg = QProgressDialog(tx("Finishing the backup before closing...", "Kapanmadan önce yedek tamamlanıyor..."),
                          tx("Cancel the backup", "Yedeği iptal et"), 0, 0)
    dlg.setWindowTitle("Vega Launcher")
    dlg.setMinimumWidth(400)
    dlg.show()
    while is_running() and not dlg.wasCanceled():
        QApplication.processEvents()
        time.sleep(0.05)
    if dlg.wasCanceled():
        cancel()
    dlg.close()


def safe_open_path(target_path: str, cooldown: float = 1.0) -> bool:
    if not target_path:
        return False
    now = time.time()
    key = target_path if str(target_path).startswith("shell:") else os.path.normcase(os.path.abspath(str(target_path)))
    if now - _LAST_OPEN_TIMES.get(key, 0.0) < cooldown:
        return False
    _LAST_OPEN_TIMES[key] = now
    if hasattr(os, "startfile"):
        try:
            os.startfile(target_path)
            return True
        except Exception:
            pass
    import subprocess
    try:
        subprocess.Popen(["explorer.exe", str(target_path)], shell=False)
        return True
    except Exception:
        return False


_ICON_CACHE: dict = {}

def ui_icon(group: str, name: str) -> QIcon:
    """SVG from assets/icons/<group>/<name>.svg, resolved like the particle sprites (dev, PyInstaller, installer)."""
    icon = _ICON_CACHE.get((group, name))
    if icon is None:  # cached: mod lists build hundreds of rows with the same icon
        icon = _ICON_CACHE[(group, name)] = QIcon(asset_path("icons", group, f"{name}.svg"))
    return icon


class SkinPreviewThread(QThread):
    """Downloads the face (with the hat layer) of a player's skin."""
    preview_loaded = Signal(str, bytes)

    def __init__(self, username: str, parent=None):
        super().__init__(parent)
        self.username = username

    def run(self):
        if not self.username or len(self.username) < 3:
            return
        url = f"https://minotar.net/helm/{self.username}/64.png"
        try:
            from version_info import __version__
            resp = requests.get(url, timeout=3, headers={"User-Agent": f"VegaLauncher/{__version__}"})
            if resp.status_code == 200 and resp.content:
                self.preview_loaded.emit(self.username, resp.content)
        except Exception:
            pass


class UserCard(QFrame):
    login_requested = Signal()
    logout_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("UserCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QFrame#UserCard {
                background-color: #111322;
                border: 1px solid rgba(58, 120, 207, 0.2);
                border-radius: 8px;
            }
            QFrame#UserCard:hover {
                background-color: #16192C;
                border-color: rgba(92, 157, 235, 0.5);
            }
        """)
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(8)
        
        self.avatar_lbl = QLabel()
        self.avatar_lbl.setFixedSize(32, 32)
        self.avatar_lbl.setStyleSheet("background: transparent; border: none;")
        layout.addWidget(self.avatar_lbl)
        
        info_layout = QVBoxLayout()
        info_layout.setSpacing(1)
        info_layout.setContentsMargins(0, 0, 0, 0)
        
        self.name_lbl = QLabel("Misafir")
        self.name_lbl.setStyleSheet("font-family: 'Segoe UI', -apple-system, sans-serif; font-size: 11.5px; font-weight: 700; color: #F8FAFC; background: transparent; border: none;")
        info_layout.addWidget(self.name_lbl)
        
        self.status_lbl = QLabel("Giriş Yapılmadı ▾")
        self.status_lbl.setStyleSheet("font-size: 10px; color: #94A3B8; background: transparent; border: none;")
        info_layout.addWidget(self.status_lbl)
        
        layout.addLayout(info_layout, 1)
        
        self.is_logged_in = False
        self.user_name = ""
        self._face = QPixmap()
        self.faces_dir = None  # set by the launcher; faces are not saved without it
        self.lang = "tr"
        self._update_display()

    def set_language(self, lang="tr"):
        self.lang = lang
        self._update_display()

    def update_user(self, name: str, is_logged_in: bool, account_type: str = "msa"):
        changed = (name or "") != self.user_name
        self.is_logged_in = is_logged_in
        self.user_name = name or ""
        self.account_type = account_type
        if changed:
            self._face = QPixmap(self._face_file())  # null when nothing is saved yet
        self._update_display()
        if is_logged_in and (changed or self._face.isNull()):  # once per start even with a saved face: skins change
            worker = SkinPreviewThread(self.user_name)
            worker.preview_loaded.connect(self._on_face_loaded)
            worker.start()
            park_thread(worker)  # closing the app must not destroy it while it runs

    def _face_file(self) -> str:
        """Where this account's face is saved, "" when it cannot be. The name comes from a config file, so only a real player name may become a path."""
        if self.faces_dir and re.fullmatch(r"[A-Za-z0-9_]{1,16}", self.user_name):
            return os.path.join(self.faces_dir, f"{self.user_name.lower()}.png")
        return ""

    def _on_face_loaded(self, username: str, image_bytes: bytes):
        face = QPixmap()
        if username != self.user_name or not face.loadFromData(image_bytes):  # a late answer for another account is dropped
            return
        self._face = face
        self._update_display()
        path = self._face_file()
        if path:
            try:
                os.makedirs(self.faces_dir, exist_ok=True)
                with open(path, "wb") as f:
                    f.write(image_bytes)
            except OSError:
                pass  # only a picture: it is downloaded again next time

    def _update_display(self):
        face = self._face
        if self.is_logged_in and self.user_name:
            self.name_lbl.setText(self.user_name)
            offline = getattr(self, "account_type", "msa") == "offline"
            self.status_lbl.setText(tx("Offline ▾", "Çevrimdışı ▾") if offline else "Microsoft ▾")
            self.status_lbl.setStyleSheet("font-size: 10px; color: #34D399; background: transparent; border: none;")
        else:
            face = QPixmap()
            self.name_lbl.setText(tx("Guest", "Misafir"))
            self.status_lbl.setText(tx("Sign In ▾", "Giriş Yapılmadı ▾"))
            self.status_lbl.setStyleSheet("font-size: 10px; color: #94A3B8; background: transparent; border: none;")
        if face.isNull():
            face = QPixmap(asset_path("unknown_face.png"))
        ratio = self.devicePixelRatioF()
        face = face.scaled(self.avatar_lbl.size() * ratio, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        face.setDevicePixelRatio(ratio)
        self.avatar_lbl.setPixmap(face)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._show_menu()
        super().mousePressEvent(event)

    def _show_menu(self):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #1A1A1E;
                color: #F8FAFC;
                border: 1px solid #282830;
                border-radius: 6px;
                padding: 4px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
            }
            QMenu::item {
                padding: 6px 14px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #2E2E38;
                color: #FFFFFF;
            }
        """)
        
        act_login = menu.addAction(tx("Sign In / Switch Account", "Giriş Yap / Hesap Değiştir"))
        act_login.triggered.connect(lambda checked=False: self.login_requested.emit())
        
        if self.is_logged_in:
            act_logout = menu.addAction(tx("Sign Out", "Hesaptan Çık"))
            act_logout.triggered.connect(lambda checked=False: self.logout_requested.emit())
            
        menu.exec(self.mapToGlobal(QPoint(0, self.height() + 4)))


class NavButton(QPushButton):
    def __init__(self, icon_text, parent=None):
        super().__init__(icon_text, parent)
        self.setObjectName("NavButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(38)

class NavBar(QFrame):
    nav_clicked = Signal(str)
    login_clicked = Signal()
    logout_clicked = Signal()
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NavBar")
        self.setFixedWidth(228)
        self._current_key = None
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 14, 10, 14)
        layout.setSpacing(2)
        
        self.user_card = UserCard()
        self.user_card.login_requested.connect(self.login_clicked)
        self.user_card.logout_requested.connect(self.logout_clicked)
        layout.addWidget(self.user_card)
        
        self.btns = {}
        self.group_lbls = {}
        groups = [
            ("play", "OYNA", [("home", "Profiller")]),
            ("explore", "KEŞFET", [("packs", "Modpaketleri"), ("mods", "Modlar"), ("shaders", "Shaderlar")]),
            ("manage", "YÖNET", [("server", "Sunucum")]),
        ]
        for gkey, gtext, items in groups:
            lbl = QLabel(gtext)
            lbl.setObjectName("NavGroup")
            self.group_lbls[gkey] = lbl
            layout.addWidget(lbl)
            for key, text in items:
                btn = NavButton(text)
                btn.clicked.connect(lambda checked=False, k=key: self.on_nav_click(k))
                self.btns[key] = btn
                layout.addWidget(btn)

        layout.addSpacerItem(QSpacerItem(20, 40, QSizePolicy.Minimum, QSizePolicy.Expanding))

        self.settings_btn = NavButton("Ayarlar")
        self.settings_btn.clicked.connect(lambda checked=False: self.on_nav_click("settings"))
        self.btns["settings"] = self.settings_btn
        layout.addWidget(self.settings_btn)

    def update_user(self, name: str, is_logged_in: bool, account_type: str = "msa"):
        self.user_card.update_user(name, is_logged_in, account_type)

    def set_language(self, lang="tr"):
        self.user_card.set_language(lang)
        labels = {
            "home": tx("Profiles", "Profiller", lang),
            "packs": tx("Modpacks", "Modpaketleri", lang),
            "mods": tx("Mods", "Modlar", lang),
            "shaders": tx("Shaders", "Shaderlar", lang),
            "server": tx("My Server", "Sunucum", lang),
            "settings": tx("Settings", "Ayarlar", lang),
        }
        for k, text in (("play", tx("PLAY", "OYNA", lang)), ("explore", tx("EXPLORE", "KEŞFET", lang)), ("manage", tx("MANAGE", "YÖNET", lang))):
            self.group_lbls[k].setText(text)
        for k, text in labels.items():
            if k in self.btns:
                self.btns[k].setText(text)

    def set_active_tab(self, key):
        norm_key = "home" if key == "profiles" else key
        if getattr(self, "_current_key", None) == norm_key:
            return
        self._current_key = norm_key
        for k, b in self.btns.items():
            b.setProperty("active", str(k == norm_key).lower())
            b.style().unpolish(b)
            b.style().polish(b)

    def on_nav_click(self, key, play_sound=True):
        norm_key = "home" if key == "profiles" else key
        if getattr(self, "_current_key", None) == norm_key:
            return
        if play_sound:
            ui_sound("book_flip")
        self.set_active_tab(norm_key)
        self.nav_clicked.emit(norm_key)

class PlayButton(QPushButton):
    """
    3D beveled physical Mojang gaming button with pressed-state translation.
    """
    def __init__(self, text="OYNA", parent=None):
        super().__init__(text, parent)
        self.setObjectName("PlayButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(196, 50)

    def setText(self, text):
        super().setText(text)
        busy = text.endswith("...")  # "Checking mods...": too long for the wide pixel font (see style.qss)
        if busy != bool(self.property("busy")):
            self.setProperty("busy", busy)
            self.style().unpolish(self)
            self.style().polish(self)


class ActionBar(QFrame):
    play_clicked = Signal()
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ActionBar")
        self.setFixedHeight(74)
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 6, 20, 6)
        layout.setSpacing(14)
        
        # Left Capsule (Profile info & badges)
        self.info_layout = QVBoxLayout()
        self.info_layout.setSpacing(2)
        self.info_layout.setAlignment(Qt.AlignVCenter)
        
        self.pack_name = QLabel("Seçili Profil Yok")
        self.pack_name.setStyleSheet("font-size: 15px; font-weight: 800; color: #F8FAFC; background: transparent;")
        self.pack_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        
        self.badge_row = QHBoxLayout()
        self.badge_row.setSpacing(6)
        self.badge_row.setAlignment(Qt.AlignVCenter)
        
        self.badge_ver = QLabel("v --")
        self.badge_ver.setStyleSheet("background: rgba(58, 120, 207, 0.22); color: #B5DAF9; border: 1px solid rgba(92, 157, 235, 0.38); border-radius: 5px; padding: 2px 7px; font-size: 11px; font-weight: 700;")
        
        self.badge_sep1 = QLabel("·")
        self.badge_sep1.setStyleSheet("color: #475569; font-weight: bold; font-size: 12px; background: transparent;")

        self.badge_loader = QLabel("Vanilla")
        self.badge_loader.setStyleSheet("background: rgba(6, 182, 212, 0.15); color: #A5F3FC; border: 1px solid rgba(6, 182, 212, 0.3); border-radius: 5px; padding: 2px 7px; font-size: 11px; font-weight: 600;")
        
        self.badge_sep2 = QLabel("·")
        self.badge_sep2.setStyleSheet("color: #475569; font-weight: bold; font-size: 12px; background: transparent;")

        self.badge_ram = QLabel("4096 MB")
        self.badge_ram.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 500; background: transparent;")
        
        self.badge_row.addWidget(self.badge_ver)
        self.badge_row.addWidget(self.badge_sep1)
        self.badge_row.addWidget(self.badge_loader)
        self.badge_row.addWidget(self.badge_sep2)
        self.badge_row.addWidget(self.badge_ram)
        self.badge_row.addStretch()
        
        self.pack_size = QLabel("")
        self.pack_size.setVisible(False)
        
        self.info_layout.addWidget(self.pack_name)
        self.info_layout.addLayout(self.badge_row)
        layout.addLayout(self.info_layout)
        
        layout.addStretch()
        
        # Center: Command Deck (OYNA Button + Progress bar)
        self.center_layout = QVBoxLayout()
        self.center_layout.setAlignment(Qt.AlignCenter)
        self.center_layout.setSpacing(2)
        
        self.play_btn = PlayButton("OYNA")
        self.play_btn.clicked.connect(self.play_clicked.emit)
        self.center_layout.addWidget(self.play_btn)
        
        self.progress = QProgressBar()
        self.progress.setFixedSize(196, 4)
        self.progress.setVisible(False)
        self.center_layout.addWidget(self.progress)
        
        # Right: Quick utilities
        right_layout = QHBoxLayout()
        self.folder_btn = QPushButton(".MİNECRAFT")
        self.folder_btn.setStyleSheet("""
            QPushButton {
                background-color: #16192C;
                color: #CBD5E1;
                border: 1px solid rgba(58, 120, 207, 0.22);
                border-top: 1.5px solid rgba(58, 120, 207, 0.35);
                border-bottom: 2.5px solid #08090F;
                border-radius: 6px;
                padding: 7px 16px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 700;
                letter-spacing: 0.5px;
            }
            QPushButton:hover {
                background-color: #1A2740;
                border: 1px solid #5C9DEB;
                color: #FFFFFF;
            }
            QPushButton:pressed {
                background-color: #0f1524;
                border-top: 2px solid #08090F;
                border-bottom: 1px solid rgba(58, 120, 207, 0.35);
                padding-top: 8px;
                padding-bottom: 6px;
            }
        """)
        self.folder_btn.setCursor(Qt.PointingHandCursor)
        right_layout.addWidget(self.folder_btn)
        layout.addLayout(right_layout)
        layout.addLayout(self.center_layout)

    def set_profile_badges(self, version_str, loader_str, ram_mb):
        disp_v = str(version_str).replace("fabric-loader-", "fabric-") if version_str else "--"
        self.badge_ver.setText(f"v {disp_v}")
        self.badge_loader.setText(loader_title(str(loader_str)) if loader_str else "Vanilla")
        self.badge_ram.setText(f"{ram_mb} MB" if ram_mb else "-- MB")
        has_v = bool(version_str)
        has_l = bool(loader_str or version_str)
        has_r = bool(ram_mb)
        self.badge_ver.setVisible(has_v)
        if hasattr(self, "badge_sep1"):
            self.badge_sep1.setVisible(has_v and has_l)
        self.badge_loader.setVisible(has_l)
        if hasattr(self, "badge_sep2"):
            self.badge_sep2.setVisible(has_l and has_r)
        self.badge_ram.setVisible(has_r)

    def set_language(self, lang="tr"):
        self.lang = lang
        cur_txt = self.play_btn.text()
        for en_txt, tr_txt in (  # every state text launch_flow puts on the button
            ("PLAY", "OYNA"),
            ("Checking mods...", "Modlar denetleniyor..."),
            ("Downloading...", "İndiriliyor..."),
            ("Updating...", "Güncelleniyor..."),
            ("Starting...", "Başlatılıyor..."),
            ("IN GAME", "OYUNDA"),
            ("Validating login...", "Giriş doğrulanıyor..."),
            ("MOD ERROR", "MOD HATASI"),
        ):
            if cur_txt in (en_txt, tr_txt):
                self.play_btn.setText(tx(en_txt, tr_txt, lang))
                break
        self.folder_btn.setText(tx(".MINECRAFT", ".MİNECRAFT", lang))
        if self.pack_name.text() in ("Seçili Profil Yok", "No Profile Selected", "Profil Seçilmedi"):
            self.pack_name.setText(tx("No Profile Selected", "Seçili Profil Yok", lang))

    def apply_accent(self):
        try:
            import theme_manager
            t = theme_manager.THEME
            r, g, b = t["rgb"]
            glow = t["glow"]
            primary = t.get("primary", "#3A78CF")
            bevel_top = t.get("bevel_top", primary)
            sec_r, sec_g, sec_b = t.get("secondary_rgb", (6, 182, 212))
            sec_light = t.get("secondary_light", "#A5F3FC")
            self.badge_ver.setStyleSheet(f"background: rgba({r}, {g}, {b}, 0.22); color: {glow}; border: 1px solid rgba({r}, {g}, {b}, 0.38); border-radius: 5px; padding: 2px 7px; font-size: 11px; font-weight: 700;")
            self.badge_loader.setStyleSheet(f"background: rgba({sec_r}, {sec_g}, {sec_b}, 0.15); color: {sec_light}; border: 1px solid rgba({sec_r}, {sec_g}, {sec_b}, 0.3); border-radius: 5px; padding: 2px 7px; font-size: 11px; font-weight: 600;")
            self.badge_ram.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 500; background: transparent;")
            self.folder_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: #16192C;
                    color: #CBD5E1;
                    border: 1px solid rgba({r}, {g}, {b}, 0.22);
                    border-top: 1.5px solid rgba({r}, {g}, {b}, 0.35);
                    border-bottom: 2.5px solid #08090F;
                    border-radius: 6px;
                    padding: 7px 16px;
                    font-family: 'Segoe UI', sans-serif;
                    font-size: 12px;
                    font-weight: 700;
                    letter-spacing: 0.5px;
                }}
                QPushButton:hover {{
                    background-color: #1A2740;
                    border: 1px solid {bevel_top};
                    color: #FFFFFF;
                }}
                QPushButton:pressed {{
                    background-color: #0f1524;
                    border-top: 2px solid #08090F;
                    border-bottom: 1px solid rgba({r}, {g}, {b}, 0.35);
                    padding-top: 8px;
                    padding-bottom: 6px;
                }}
            """)
            if hasattr(self, "play_btn"):
                self.play_btn.style().unpolish(self.play_btn)
                self.play_btn.style().polish(self.play_btn)
                self.play_btn.update()
            if hasattr(self, "progress"):
                self.progress.style().unpolish(self.progress)
                self.progress.style().polish(self.progress)
                self.progress.update()
        except Exception:
            pass
