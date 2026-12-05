from PySide6.QtWidgets import (QPushButton, QLabel, QProgressBar, QSpacerItem, QSizePolicy, QFrame, QComboBox,
                               QHBoxLayout, QVBoxLayout, QMenu)
from PySide6.QtCore import Qt, Signal, QPoint, QSize
from PySide6.QtGui import QFontDatabase, QColor, QFont, QIcon, QPainter, QPainterPath
import os
import time
from i18n import tx

_LAST_OPEN_TIMES: dict[str, float] = {}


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


def ui_icon(group: str, name: str) -> QIcon:
    """SVG from assets/icons/<group>/<name>.svg, resolved like the particle sprites (dev, PyInstaller, installer)."""
    from particle_overlay import get_particles_dir
    return QIcon(os.path.join(os.path.dirname(get_particles_dir()), "icons", group, f"{name}.svg"))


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
                font-size: 12px;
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
        
        icon_files = {"home": "profiles", "packs": "packs", "mods": "mods", "shaders": "shaders", "server": "server"}
        for key, text in tabs.items():
            btn = NavButton(text)
            if key in icon_files:
                btn.setIcon(ui_icon("nav", icon_files[key]))
                btn.setIconSize(QSize(18, 18))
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
                    font-size: 12px;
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
        self._mirrors = []
        super().__init__(text, parent)
        self.setObjectName("PlayButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(180, 44)

    def add_mirror(self, target):
        """launch_flow talks only to this button; mirrors (the profile card's OYNA) follow its text and state."""
        self._mirrors.append(target)
        target.setText(self.text())
        target.setEnabled(self.isEnabled())

    def setText(self, text):
        super().setText(text)
        for m in getattr(self, "_mirrors", ()):
            m.setText(text)

    def setEnabled(self, enabled):
        super().setEnabled(enabled)
        for m in getattr(self, "_mirrors", ()):
            m.setEnabled(enabled)


class ElidedLabel(QLabel):
    """Single-line label that shortens with '…' to its width and keeps the full text in the tooltip."""
    FALLBACK_WIDTH = 420  # used before the widget is laid out/shown

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self._elide()

    def full_text(self):
        return self._full

    def setText(self, text):
        self.set_full_text(text)

    def _elide(self, width=None):
        self.ensurePolished()  # stylesheet font size must be applied before measuring
        if width is None:
            width = self.width() if self.isVisible() and self.width() > 0 else self.FALLBACK_WIDTH
        super().setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, width))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # İlk gösterimde isVisible() henüz False olabilir; olayın verdiği genişlik doğrudur.
        self._elide(event.size().width())


class MirrorProgressBar(QProgressBar):
    visibility_changed = Signal(bool)

    def setVisible(self, visible):
        super().setVisible(visible)
        self.visibility_changed.emit(bool(visible))


class CardPlayButton(QPushButton):
    """Large OYNA on the profile card: fills left-to-right with progress and shows a status line under the label."""

    def __init__(self, text="OYNA", parent=None):
        super().__init__(text, parent)
        self.setObjectName("CardPlayButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(190, 52)
        self._progress = None
        self._subtext = ""
        self._fill_color = QColor("#8B5CF6")
        self._track_color = QColor("#2A1F4A")
        self.setStyleSheet("QPushButton#CardPlayButton { background: transparent; border: none; }")

    def set_progress(self, value):
        self._progress = None if value is None else max(0, min(100, int(value)))
        self.update()

    def progress_value(self):
        return self._progress

    def set_subtext(self, text):
        self._subtext = text or ""
        self.update()

    def subtext(self):
        return self._subtext

    def set_theme(self, theme_key: str):
        import theme_manager
        t = theme_manager.get_theme(theme_key)
        self._fill_color = QColor(t.get("primary", "#8B5CF6"))
        self._track_color = self._fill_color.darker(260)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        if not self.isEnabled() and self._progress is None:
            p.fillPath(path, QColor("#1A1A24"))
        else:
            p.fillPath(path, self._track_color)
            fill = self._fill_color.lighter(115) if self.underMouse() and self.isEnabled() else self._fill_color
            if self._progress is None:
                p.fillPath(path, fill)
            else:
                p.save()
                p.setClipRect(rect.x(), rect.y(), int(rect.width() * self._progress / 100), rect.height())
                p.fillPath(path, fill)
                p.restore()
        p.setPen(QColor("#FFFFFF") if self.isEnabled() or self._progress is not None else QColor("#64748B"))
        sub = " · ".join(s for s in (f"%{self._progress}" if self._progress is not None else "", self._subtext) if s)
        main_font = QFont("Minecraft Five", 12 if sub else 15)
        main_font.setBold(True)
        p.setFont(main_font)
        if sub:
            top = rect.adjusted(8, 4, -8, -rect.height() // 2 + 2)
            p.drawText(top, Qt.AlignHCenter | Qt.AlignBottom, self.text())
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(QColor("#E9D5FF"))
            bottom = rect.adjusted(8, rect.height() // 2 + 1, -8, -4)
            elided = p.fontMetrics().elidedText(sub, Qt.ElideRight, bottom.width())
            p.drawText(bottom, Qt.AlignHCenter | Qt.AlignTop, elided)
        else:
            p.drawText(rect, Qt.AlignCenter, self.text())
        p.end()


class ActionBar(QFrame):
    play_clicked = Signal()
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ActionBar")
        self.setFixedHeight(52)  # slim bar: shown on screens other than Profiller

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 4, 16, 4)
        layout.setSpacing(14)
        
        # Left Capsule (Profile info & badges)
        self.info_layout = QVBoxLayout()
        self.info_layout.setSpacing(1)
        self.info_layout.setAlignment(Qt.AlignVCenter)
        
        # Uzun profil adları çubuğu taşırmasın: genişliğe göre '…' ile kısalır, tam ad tooltip'te.
        self.pack_name = ElidedLabel()
        self.pack_name.setStyleSheet("font-size: 15px; font-weight: 800; color: #F8FAFC; background: transparent;")
        self.pack_name.setText("Seçili Profil Yok")
        
        self.badge_row = QHBoxLayout()
        self.badge_row.setSpacing(6)
        self.badge_row.setAlignment(Qt.AlignVCenter)
        
        self.badge_ver = QLabel("v --")
        self.badge_ver.setStyleSheet("background: rgba(139, 92, 246, 0.22); color: #D8B4FE; border: 1px solid rgba(168, 85, 247, 0.38); border-radius: 5px; padding: 0px 6px; font-size: 11px; font-weight: 700;")
        
        self.badge_sep1 = QLabel("·")
        self.badge_sep1.setStyleSheet("color: #475569; font-weight: bold; font-size: 12px; background: transparent;")

        self.badge_loader = QLabel("Vanilla")
        self.badge_loader.setStyleSheet("background: rgba(6, 182, 212, 0.15); color: #A5F3FC; border: 1px solid rgba(6, 182, 212, 0.3); border-radius: 5px; padding: 0px 6px; font-size: 11px; font-weight: 600;")
        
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
        self.play_btn.setFixedSize(150, 36)
        self.play_btn.setStyleSheet("#PlayButton { font-size: 13px; padding: 4px 10px; }")
        self.play_btn.clicked.connect(self.play_clicked.emit)
        self.center_layout.addWidget(self.play_btn)
        
        self.progress = MirrorProgressBar()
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

    def attach_card_button(self, card):
        self.play_btn.add_mirror(card)
        # A queued progress value can land after the bar was hidden; it must not refill an idle card.
        self.progress.valueChanged.connect(lambda v: None if self.progress.isHidden() else card.set_progress(v))

        def _on_visibility(visible):
            import shiboken6
            if not shiboken6.isValid(card):  # card may be torn down first on window close
                return
            if visible:
                card.set_progress(self.progress.value())
            else:
                card.set_progress(None)
                card.set_subtext("")

        self.progress.visibility_changed.connect(_on_visibility)
        if not self.progress.isHidden():
            card.set_progress(self.progress.value())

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
            self.badge_ver.setStyleSheet(f"background: rgba({r}, {g}, {b}, 0.22); color: {glow}; border: 1px solid rgba({r}, {g}, {b}, 0.38); border-radius: 5px; padding: 0px 6px; font-size: 11px; font-weight: 700;")
            self.badge_loader.setStyleSheet(f"background: rgba({sec_r}, {sec_g}, {sec_b}, 0.15); color: {sec_light}; border: 1px solid rgba({sec_r}, {sec_g}, {sec_b}, 0.3); border-radius: 5px; padding: 0px 6px; font-size: 11px; font-weight: 600;")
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
