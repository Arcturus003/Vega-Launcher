from PySide6.QtWidgets import (QPushButton, QLabel, QProgressBar, QSpacerItem, QSizePolicy, QFrame, QComboBox,
                               QHBoxLayout, QVBoxLayout, QMenu)
from PySide6.QtCore import Qt, Signal, QPoint
from PySide6.QtGui import QFontDatabase, QIcon
import os
import time
from i18n import tx

_LAST_OPEN_TIMES: dict[str, float] = {}

# Workers whose dialog went away while they still ran. Qt aborts the app if a running QThread is
# destroyed, and quit()/wait() cannot stop a run() blocked on HTTP or file I/O, so such a worker
# loses its parent and stays referenced here until it ends.
_PARKED_THREADS = []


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


_FONTS_LOADED = False

_ICON_CACHE: dict = {}

def ui_icon(group: str, name: str) -> QIcon:
    """SVG from assets/icons/<group>/<name>.svg, resolved like the particle sprites (dev, PyInstaller, installer)."""
    icon = _ICON_CACHE.get((group, name))
    if icon is None:  # cached: mod lists build hundreds of rows with the same icon
        from particle_overlay import get_particles_dir
        icon = _ICON_CACHE[(group, name)] = QIcon(os.path.join(os.path.dirname(get_particles_dir()), "icons", group, f"{name}.svg"))
    return icon


def _ensure_minecraft_fonts():
    global _FONTS_LOADED
    if _FONTS_LOADED:
        return
    try:
        from PySide6.QtWidgets import QApplication
        if not QApplication.instance():
            return
        base_dir = os.path.dirname(os.path.abspath(__file__))
        fonts_dir = os.path.join(base_dir, "assets", "fonts")
        if os.path.exists(fonts_dir):
            for fname in os.listdir(fonts_dir):
                if fname.lower().endswith((".ttf", ".otf")):
                    QFontDatabase.addApplicationFont(os.path.join(fonts_dir, fname))
        _FONTS_LOADED = True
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
                border: 1px solid rgba(139, 92, 246, 0.2);
                border-radius: 8px;
            }
            QFrame#UserCard:hover {
                background-color: #16192C;
                border-color: rgba(168, 85, 247, 0.5);
            }
        """)
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(8)
        
        self.avatar_lbl = QLabel("")
        self.avatar_lbl.setStyleSheet("font-size: 16px; background: transparent; border: none;")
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
        self.lang = "tr"

    def set_language(self, lang="tr"):
        self.lang = lang
        self._update_display()

    def update_user(self, name: str, is_logged_in: bool, account_type: str = "msa"):
        self.is_logged_in = is_logged_in
        self.user_name = name or ""
        self.account_type = account_type
        self._update_display()

    def _update_display(self):
        self.avatar_lbl.setFixedSize(30, 30)
        self.avatar_lbl.setAlignment(Qt.AlignCenter)
        if self.is_logged_in and self.user_name:
            self.name_lbl.setText(self.user_name)
            offline = getattr(self, "account_type", "msa") == "offline"
            self.status_lbl.setText(tx("Offline ▾", "Çevrimdışı ▾") if offline else "Microsoft ▾")
            self.status_lbl.setStyleSheet("font-size: 10px; color: #34D399; background: transparent; border: none;")
            initial = self.user_name[0].upper() if self.user_name else "M"
            self.avatar_lbl.setText(initial)
            self.avatar_lbl.setStyleSheet("background-color: #7C3AED; color: #FFFFFF; font-weight: 900; font-size: 13px; border-radius: 15px; border: 1px solid #A78BFA;")
        else:
            self.name_lbl.setText(tx("Guest", "Misafir"))
            self.status_lbl.setText(tx("Sign In ▾", "Giriş Yapılmadı ▾"))
            self.status_lbl.setStyleSheet("font-size: 10px; color: #94A3B8; background: transparent; border: none;")
            self.avatar_lbl.setText("")
            self.avatar_lbl.setStyleSheet("font-size: 14px; background: rgba(255, 255, 255, 0.05); border-radius: 15px; border: 1px solid #282830;")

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
                font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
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
    game_changed = Signal(str)
    login_clicked = Signal()
    logout_clicked = Signal()
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NavBar")
        self.setFixedWidth(210)
        self._current_key = None
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 14, 10, 14)
        layout.setSpacing(8)
        
        self.user_card = UserCard()
        self.user_card.login_requested.connect(self.login_clicked)
        self.user_card.logout_requested.connect(self.logout_clicked)
        layout.addWidget(self.user_card)
        
        self.game_selector = QComboBox()
        self.game_selector.addItems(["Minecraft: Java Edition", "Minecraft for Windows"])
        self.game_selector.setStyleSheet("""
            QComboBox {
                background-color: #111322;
                color: #F8FAFC;
                padding: 8px 12px;
                border: 1px solid rgba(139, 92, 246, 0.22);
                border-radius: 8px;
                font-size: 9px;
                font-weight: 700;
            }
            QComboBox:hover {
                border-color: #A855F7;
            }
        """)
        self.game_selector.currentTextChanged.connect(self.on_game_change)
        layout.addWidget(self.game_selector)
        
        self.btns = {}
        tabs = {
            "home": "Profiller",
            "packs": "Modpaketleri",
            "mods": "Modlar",
            "shaders": "Shaderlar",
            "bedrock_home": "Oyna (Bedrock)",
            "server": "Sunucum"
        }
        
        for key, text in tabs.items():
            btn = NavButton(text)
            btn.clicked.connect(lambda checked=False, k=key: self.on_nav_click(k))
            self.btns[key] = btn
            layout.addWidget(btn)
            
        layout.addSpacerItem(QSpacerItem(20, 40, QSizePolicy.Minimum, QSizePolicy.Expanding))

        self.settings_btn = NavButton("⚙️ Ayarlar")
        self.settings_btn.clicked.connect(lambda checked=False: self.on_nav_click("settings"))
        self.btns["settings"] = self.settings_btn
        layout.addWidget(self.settings_btn)
        
        self.on_game_change("Minecraft: Java Edition")

    def update_user(self, name: str, is_logged_in: bool, account_type: str = "msa"):
        self.user_card.update_user(name, is_logged_in, account_type)

    def set_language(self, lang="tr"):
        self.user_card.set_language(lang)
        if lang == "en":
            labels = {
                "home": "Profiles",
                "packs": "Modpacks",
                "mods": "Mods",
                "shaders": "Shaders",
                "bedrock_home": "Play (Bedrock)",
                "server": "My Server",
                "settings": "⚙️ Settings",
            }
        else:
            labels = {
                "home": "Profiller",
                "packs": "Modpaketleri",
                "mods": "Modlar",
                "shaders": "Shaderlar",
                "bedrock_home": "Oyna (Bedrock)",
                "server": "Sunucum",
                "settings": "⚙️ Ayarlar",
            }
        for k, text in labels.items():
            if k in self.btns:
                self.btns[k].setText(text)

    def on_game_change(self, game_name):
        for k, btn in self.btns.items():
            if k != "settings":
                btn.hide()
        self.btns["settings"].show()
            
        if game_name == "Minecraft: Java Edition":
            self.btns["home"].show()
            self.btns["packs"].show()
            self.btns["mods"].show()
            self.btns["shaders"].show()
            self.btns["server"].show()
            self.on_nav_click("home", play_sound=False)
        elif game_name == "Minecraft for Windows":
            self.btns["bedrock_home"].show()
            self.on_nav_click("bedrock_home", play_sound=False)
            
        self.game_changed.emit(game_name)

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
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_book_flip()
            except Exception:
                pass
        self.set_active_tab(norm_key)
        self.nav_clicked.emit(norm_key)

    def set_theme(self, theme_key: str):
        self._active_theme = theme_key
        try:
            import theme_manager
            t = theme_manager.get_theme(theme_key)
            r, g, b = t["rgb"]
            prim_light = t["primary_light"]
            self.game_selector.setStyleSheet(f"""
                QComboBox {{
                    background-color: #111322;
                    color: #F8FAFC;
                    padding: 8px 12px;
                    border: 1px solid rgba({r}, {g}, {b}, 0.22);
                    border-radius: 8px;
                    font-size: 9px;
                    font-weight: 700;
                }}
                QComboBox:hover {{
                    border-color: {prim_light};
                }}
            """)
            for b in self.btns.values():
                b.style().unpolish(b)
                b.style().polish(b)
                b.update()
        except Exception:
            pass

class PlayButton(QPushButton):
    """
    3D beveled physical Mojang gaming button with pressed-state translation.
    """
    def __init__(self, text="OYNA", parent=None):
        super().__init__(text, parent)
        self.setObjectName("PlayButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(180, 44)


class ActionBar(QFrame):
    play_clicked = Signal()
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ActionBar")
        self.setFixedHeight(68)
        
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
        self.badge_ver.setStyleSheet("background: rgba(139, 92, 246, 0.22); color: #D8B4FE; border: 1px solid rgba(168, 85, 247, 0.38); border-radius: 5px; padding: 2px 7px; font-size: 11px; font-weight: 700;")
        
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
        self.progress.setFixedSize(180, 4)
        self.progress.setVisible(False)
        self.center_layout.addWidget(self.progress)
        layout.addLayout(self.center_layout)
        
        layout.addStretch()
        
        # Right: Quick utilities
        right_layout = QHBoxLayout()
        self.folder_btn = QPushButton(".MİNECRAFT")
        self.folder_btn.setStyleSheet("""
            QPushButton {
                background-color: #16192C;
                color: #CBD5E1;
                border: 1px solid rgba(139, 92, 246, 0.22);
                border-top: 1.5px solid rgba(139, 92, 246, 0.35);
                border-bottom: 2.5px solid #08090F;
                border-radius: 6px;
                padding: 7px 16px;
                font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 0.5px;
            }
            QPushButton:hover {
                background-color: #201D38;
                border: 1px solid #A855F7;
                color: #FFFFFF;
            }
            QPushButton:pressed {
                background-color: #121022;
                border-top: 2px solid #08090F;
                border-bottom: 1px solid rgba(139, 92, 246, 0.35);
                padding-top: 8px;
                padding-bottom: 6px;
            }
        """)
        self.folder_btn.setCursor(Qt.PointingHandCursor)
        right_layout.addWidget(self.folder_btn)
        layout.addLayout(right_layout)

    def set_profile_badges(self, version_str, loader_str, ram_mb):
        disp_v = str(version_str).replace("fabric-loader-", "fabric-") if version_str else "--"
        self.badge_ver.setText(f"v {disp_v}")
        self.badge_loader.setText(str(loader_str).capitalize() if loader_str else "Vanilla")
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
        if cur_txt in ("OYNA", "PLAY"):
            self.play_btn.setText(tx("PLAY", "OYNA", lang))
        elif cur_txt in ("İndiriliyor...", "Downloading..."):
            self.play_btn.setText(tx("Downloading...", "İndiriliyor...", lang))
        elif cur_txt in ("Başlatılıyor...", "Starting..."):
            self.play_btn.setText(tx("Starting...", "Başlatılıyor...", lang))
        elif cur_txt in ("OYUNDA", "IN GAME"):
            self.play_btn.setText(tx("IN GAME", "OYUNDA", lang))
        elif cur_txt in ("Giriş doğrulanıyor...", "Verifying login..."):
            self.play_btn.setText(tx("Verifying login...", "Giriş doğrulanıyor...", lang))
        if self.pack_name.text() in ("Seçili Profil Yok", "No Profile Selected", "Profil Seçilmedi"):
            self.pack_name.setText(tx("No Profile Selected", "Seçili Profil Yok", lang))

    def set_theme(self, theme_key: str):
        self._active_theme = theme_key
        try:
            import theme_manager
            t = theme_manager.get_theme(theme_key)
            r, g, b = t["rgb"]
            glow = t["glow"]
            primary = t.get("primary", "#8B5CF6")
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
                    font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                    font-size: 11px;
                    font-weight: 700;
                    letter-spacing: 0.5px;
                }}
                QPushButton:hover {{
                    background-color: #201D38;
                    border: 1px solid {bevel_top};
                    color: #FFFFFF;
                }}
                QPushButton:pressed {{
                    background-color: #121022;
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
