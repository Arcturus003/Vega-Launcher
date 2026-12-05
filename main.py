from version_info import __app_name__, __author__, __version__, __copyright__
import i18n
from i18n import tx, is_en

import sys
import os
import json
import uuid
import ctypes
import shutil
import subprocess
import traceback
import re
import zipfile
import urllib.parse
import concurrent.futures
import threading
import time

# Görev çubuğunda (Taskbar) ve Görev Yöneticisi'nde doğru ikon/isimle çıkması için
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Arcturus.VegaLauncher.1.0")
    ctypes.windll.kernel32.SetConsoleTitleW("Vega Launcher")
except (AttributeError, OSError, Exception): pass

# QtWebEngineWidgets deferred to eliminate 0.8s startup freeze and 150MB RAM overhead
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QSizePolicy, 
                               QHBoxLayout, QPushButton, QLabel, QLineEdit,
                               QStackedWidget, QSplitter, QMessageBox, QDialog, QListWidget, QListWidgetItem, QProgressDialog,
                               QFrame, QFileDialog, QMenu)
from PySide6.QtCore import Qt, QTimer, QSize, QUrl, QPoint
from PySide6.QtGui import QIcon, QPixmap, QPainter, QPainterPath, QPen, QShortcut, QKeySequence

from mod_manager import (
    ModrinthAPI,
    ContentCatalog,
    CompatibilityPolicy,
    DownloadModThread,
    DownloadModpackThread,
    ProjectDetailsThread,
    ModrinthSearchThread,
    DEFAULT_CATALOG,
    DEFAULT_CURSEFORGE_CATALOG,
)
from curseforge_api import CurseForgeAPI
from ui_components import NavBar, ActionBar, CardPlayButton, ElidedLabel, safe_open_path, ui_icon
from profile_switcher import ProfileSwitcherPopup, split_profile_title
from installed_mods import InstalledModsPanel
from card_widget import CardWidget, ImageLoaderThread, format_number, _ICON_CACHE
from settings_page import SettingsPageMixin
from launch_flow import LaunchFlowMixin
from runtime_provisioner import RuntimeProvisioner, RuntimeSpec, RuntimeInstallThread
from profile_store import ProfileAndConfigStore, DEFAULT_SETTINGS, ProfileSessionManager
from server_widget import ServerWidget
from sound_manager import SoundManager
from particle_overlay import ParticleOverlay
from launch_pipeline import GameLaunchPipeline, DEFAULT_LAUNCH_PIPELINE
from auth_vault import DEFAULT_AUTH_VAULT
import theme_manager

from profile_dialogs import (
    TokenValidationThread,
    EditProfileDialog,
    AddProfileDialog,
    ProfileWidget,
    VegaInstallModal,
    EndermanInstallModal,
    CustomProgressOverlay,
    load_custom_fonts,
)

# Content browser decoupled into content_browser.py (capped_urls = urls_to_load[:6])
from content_browser import (
    DetailPanel,
    ModrinthBrowser,
    ContentBrowserPanel,
    _MODRINTH_CACHE,
    _MODRINTH_CACHE_TTL,
)


class VegaLauncher(SettingsPageMixin, LaunchFlowMixin, QMainWindow):
    def __init__(self, data_dir=None):
        super().__init__()
        self.setWindowTitle(f"Vega Launcher — by {__author__}")
        self.resize(1440, 810)
        self.center_on_screen()
        if getattr(sys, 'frozen', False):
            self.base_dir = os.path.dirname(sys.executable)
        else:
            self.base_dir = os.path.dirname(os.path.abspath(__file__))

        load_custom_fonts(self.base_dir)
        self.setWindowIcon(QIcon(os.path.join(self.base_dir, "enderman_icon.ico")))
        self._active_threads = []
        self.active_profile_version = None
        self.active_profile_loader = None
        self._is_closing = False
        self._is_game_running = False
        self._is_launching = False
        self._active_selected_profile_id = None
        self._current_tab_key = None

        try:
            with open(os.path.join(self.base_dir, "style.qss"), "r", encoding="utf-8") as f:
                self._base_qss = f.read()
        except Exception:
            self._base_qss = ""

        self.data_dir = data_dir if data_dir else os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), ".vega_launcher")
        os.makedirs(self.data_dir, exist_ok=True)
        self.profiles_dir = os.path.join(self.data_dir, "profiles")
        self.config_file = os.path.join(self.data_dir, "launcher_config.json")
        self.profiles = {}
        self.ms_login = {}
        self.settings = dict(DEFAULT_SETTINGS)

        self.mc_dir = os.path.join(os.getenv("APPDATA", ""), ".minecraft")
        self.launch_pipeline = GameLaunchPipeline(mc_dir=self.mc_dir)
        self.auth_vault = DEFAULT_AUTH_VAULT
        self.profile_store = ProfileAndConfigStore(
            data_dir=self.data_dir,
            config_file=self.config_file,
            profiles_dir=self.profiles_dir,
            mc_dir=self.mc_dir,
        )

        self.sound_mgr = SoundManager.get_instance()

        self.ensure_directories()
        self.load_config()
        i18n.set_language(self.settings.get("language", "tr"))

        if hasattr(self, "sound_mgr"):
            self.sound_mgr.set_enabled(self.settings.get("sound_enabled", True))
            self.sound_mgr.set_volume(self.settings.get("sound_volume", 70))

        self.init_ui()
        self.apply_theme(self.settings.get("theme", "electric_amethyst"))
        self._fit_stack_to_current(self.stack)
        self.apply_window_size_setting(initial=True)
        self.apply_language(self.settings.get("language", "tr"))

    def _get_slider_qss(self, theme_key):
        t = theme_manager.get_theme(theme_key)
        prim = t["primary"]
        prim_light = t["primary_light"]

        return f"""

            QSlider::groove:horizontal {{

                height: 6px;

                background: rgba(255, 255, 255, 0.15);

                border-radius: 3px;

            }}

            QSlider::sub-page:horizontal {{

                background: {prim};

                border-radius: 3px;

            }}

            QSlider::handle:horizontal {{

                background: #FFFFFF;

                border: 2px solid {prim};

                width: 14px;

                margin-top: -4px;

                margin-bottom: -4px;

                border-radius: 7px;

            }}

        """

    def apply_theme(self, theme_key=None):
        if not theme_key:
            theme_key = (getattr(self, "settings", {}) or {}).get("theme", "electric_amethyst")
        self.settings["theme"] = theme_key

        base_qss = getattr(self, "_base_qss", "")
        themed_qss = theme_manager.generate_theme_qss(base_qss, theme_key)

        custom_bg = (getattr(self, "settings", {}) or {}).get("custom_bg", "")
        if custom_bg in ("none", "solid"):
            bg_path = ""
        elif custom_bg and os.path.exists(custom_bg):
            bg_path = custom_bg
        else:
            default_bg = os.path.join(self.base_dir, "bg.jpg")
            bg_path = default_bg if os.path.exists(default_bg) else ""

        if bg_path and os.path.exists(bg_path):
            bg_path_fwd = bg_path.replace("\\", "/")
            extra_css = f"\nQMainWindow {{ background-image: url('{bg_path_fwd}'); background-position: center; }}"
            themed_qss += extra_css
        else:
            themed_qss += "\nQMainWindow { background-color: #08090F; }"

        self.setStyleSheet(themed_qss)

        t_data = theme_manager.get_theme(theme_key)
        glow = t_data.get("glow", "#C084FC")

        if hasattr(self, "combo_theme"):
            self.combo_theme.blockSignals(True)
            idx = self.combo_theme.findData(theme_key)
            if idx >= 0 and self.combo_theme.currentIndex() != idx:
                self.combo_theme.setCurrentIndex(idx)
            self.combo_theme.blockSignals(False)

        card_base = getattr(self, "_settings_card_base_qss", "")
        if card_base:
            card_themed_qss = theme_manager.generate_theme_qss(card_base, theme_key)
            for card in self.findChildren(QFrame, "SettingsCard"):
                try:
                    card.setStyleSheet(card_themed_qss)
                except Exception:
                    pass

        if hasattr(self, "slider_particle_opacity"):
            self.slider_particle_opacity.setStyleSheet(self._get_slider_qss(theme_key))
        if hasattr(self, "slider_volume"):
            self.slider_volume.setStyleSheet(self._get_slider_qss(theme_key))
        if hasattr(self, "lbl_part_opacity_val"):
            self.lbl_part_opacity_val.setStyleSheet(f"color: {glow}; font-weight: 700; font-size: 12px; min-width: 38px;")
        if hasattr(self, "lbl_vol_val"):
            self.lbl_vol_val.setStyleSheet(f"color: {glow}; font-weight: 700; font-size: 12px; min-width: 38px;")

        if hasattr(self, "particle_overlay") and self.particle_overlay:
            self.particle_overlay.set_palette(t_data.get("particles", []))

        if hasattr(self, "hero_card") and hasattr(self, "get_selected_profile"):
            pid, pdata = self.get_selected_profile()
            self._update_hero_card_banner(pdata)

        if hasattr(self, "nav_bar") and self.nav_bar and hasattr(self.nav_bar, "set_theme"):
            self.nav_bar.set_theme(theme_key)

        if hasattr(self, "action_bar") and self.action_bar and hasattr(self.action_bar, "set_theme"):
            self.action_bar.set_theme(theme_key)

        if hasattr(self, "card_play_btn"):
            self.card_play_btn.set_theme(theme_key)
        if hasattr(self, "profile_switcher"):
            r, g, b = t_data["rgb"]
            self.profile_switcher.setStyleSheet(
                f"QFrame#ProfileSwitcher {{ background: #0E101C; border: 1px solid rgba({r}, {g}, {b}, 0.35); border-radius: 12px; }}"
            )

        if hasattr(self, "server_page") and self.server_page and hasattr(self.server_page, "set_theme"):
            self.server_page.set_theme(theme_key)

        if hasattr(self, "installed_mods_panel") and self.installed_mods_panel and hasattr(self.installed_mods_panel, "set_theme"):
            self.installed_mods_panel.set_theme(theme_key)

        from card_widget import CardWidget
        for card in self.findChildren(CardWidget):
            try:
                card.set_theme(theme_key)
            except Exception:
                pass

        if hasattr(self, "profile_list"):
            for i in range(self.profile_list.count()):
                item = self.profile_list.item(i)
                w = self.profile_list.itemWidget(item)
                if w and hasattr(w, "set_theme"):
                    w.set_theme(theme_key)

        for lbl in self.findChildren(QLabel, "SettingsCardHeader"):
            try:
                lbl.setStyleSheet(f"font-size: 15px; font-weight: 800; color: {glow}; background: transparent; border: none;")
            except Exception:
                pass

    def apply_background(self):
        self.apply_theme(self.settings.get("theme", "electric_amethyst"))

    def apply_window_size_setting(self, mode=None, initial=False):
        if mode is None:
            mode = (getattr(self, "settings", {}) or {}).get("window_size", "auto")
        size_map = {
            "1280x720": (1280, 720),
            "1350x755": (1350, 755),
            "1440x810": (1440, 810),
        }
        if mode == "maximized":
            self.showMaximized()
            return
        if self.isMaximized() and not initial:
            self.showNormal()
        if mode in size_map:
            w, h = size_map[mode]
            self.resize(w, h)
        elif mode == "remember":
            w = int(self.settings.get("last_width", 1350) or 1350)
            h = int(self.settings.get("last_height", 755) or 755)
            self.resize(max(960, w), max(600, h))
        else:
            screen = QApplication.primaryScreen()
            if screen:
                avail = screen.availableGeometry()
                if avail.width() > 1000 and avail.height() > 600:
                    target_h = min(810, max(600, int(avail.height() * 0.9)))
                    target_w = min(1440, int(avail.width() * 0.85), int(target_h * 16 / 9))
                    target_w = max(1024, target_w)
                    self.resize(target_w, target_h)
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            # Seçilen/hatırlanan boyut ekrandan büyük olamaz (görev çubuğu dahil kullanılabilir alan).
            frame_w = self.frameGeometry().width() - self.width()
            frame_h = self.frameGeometry().height() - self.height()
            fit_w = min(self.width(), avail.width() - frame_w)
            fit_h = min(self.height(), avail.height() - frame_h)
            if (fit_w, fit_h) != (self.width(), self.height()):
                self.resize(fit_w, fit_h)
            geo = self.frameGeometry()
            geo.moveCenter(avail.center())
            geo.moveTopLeft(QPoint(max(geo.left(), avail.left()), max(geo.top(), avail.top())))
            self.move(geo.topLeft())

    @staticmethod
    def _fit_stack_to_current(stack):
        cur = stack.currentWidget()
        for i in range(stack.count()):
            page = stack.widget(i)
            pol = page.sizePolicy()
            orig = page.property("_vega_hpolicy")
            if orig is None:
                orig = pol.horizontalPolicy()
                page.setProperty("_vega_hpolicy", orig)
            pol.setHorizontalPolicy(orig if page is cur else QSizePolicy.Ignored)
            page.setSizePolicy(pol)
        stack.updateGeometry()
    def center_on_screen(self):
        self.apply_window_size_setting(initial=True)

    def _get_profile_store(self) -> ProfileAndConfigStore:
        store = getattr(self, "profile_store", None)
        cfg_file = getattr(self, "config_file", None)
        prof_dir = getattr(self, "profiles_dir", None)
        if store is None or (cfg_file and store.config_file != cfg_file) or (prof_dir and store.profiles_dir != prof_dir):
            store = ProfileAndConfigStore(
                data_dir=getattr(self, "data_dir", None),
                config_file=cfg_file,
                profiles_dir=prof_dir,
                mc_dir=getattr(self, "mc_dir", None),
            )
            self.profile_store = store
        return store

    def ensure_directories(self):
        self._get_profile_store().ensure_directories(getattr(self, "settings", {}))

    def load_config(self):
        if __author__ != "Arcturus":
            sys.exit(1)
        self.profiles, self.ms_login, self.settings = self._get_profile_store().load()
        if not hasattr(self, "profile_session"):
            self.profile_session = ProfileSessionManager(self._get_profile_store(), self.profiles, self)
        else:
            self.profile_session.set_profiles(self.profiles)

    def save_config(self):
        if hasattr(self, "profile_session"):
            self.profile_session.save(
                getattr(self, "ms_login", {}),
                getattr(self, "settings", {}),
                sync_standard=False,
            )
        else:
            self._get_profile_store().save(
                getattr(self, "profiles", {}),
                getattr(self, "ms_login", {}),
                getattr(self, "settings", {}),
                sync_standard=False,
            )
        try:
            self.sync_with_standard_launchers()
        except Exception as e:
            print(f"[Config] sync_with_standard_launchers error: {e}")

    def sync_with_standard_launchers(self):
        self._get_profile_store().sync_with_standard_launchers(
            getattr(self, "profiles", {}),
            getattr(self, "mc_dir", None),
        )

    def update_profile_runtime(self, profile_id, version, loader):
        if hasattr(self, "profile_session"):
            self.profile_session.update_runtime(
                profile_id, version, loader, getattr(self, "ms_login", {}), getattr(self, "settings", {})
            )
            self.on_profile_selected(force=True)
        elif profile_id in getattr(self, "profiles", {}):
            self.profiles[profile_id]["version"] = version
            self.profiles[profile_id]["loader"] = str(loader).lower()
            self.save_config()
            self.on_profile_selected(force=True)


    def init_ui(self):
        main_widget = QWidget()
        self.setCentralWidget(main_widget)

        main_layout = QHBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.nav_bar = NavBar()
        self.nav_bar.nav_clicked.connect(self.switch_tab)
        self.nav_bar.game_changed.connect(self.on_game_changed)
        self.nav_bar.login_clicked.connect(self._settings_login_microsoft)
        self.nav_bar.logout_clicked.connect(self._settings_logout_microsoft)
        if hasattr(self, "ms_login") and self.ms_login:
            self.nav_bar.update_user(self.ms_login.get("name"), bool(self.ms_login.get("name")), self.ms_login.get("type", "msa"))
        main_layout.addWidget(self.nav_bar)

        content_layout = QVBoxLayout()
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setStyleSheet("background: transparent;")

        self.stack = QStackedWidget()

        # Profile List Tab
        self.profile_page = QWidget()
        profile_layout = QVBoxLayout(self.profile_page)
        profile_layout.setContentsMargins(24, 20, 24, 16)
        profile_layout.setSpacing(16)

        # --- HERO VITRIN SHOWCASE ---
        self.hero_card = QFrame()
        self.hero_card.setObjectName("HeroCard")
        hero_layout = QHBoxLayout(self.hero_card)
        hero_layout.setContentsMargins(24, 16, 24, 16)
        hero_layout.setSpacing(16)

        self.hero_icon_box = QFrame()
        self.hero_icon_box.setFixedSize(62, 62)
        self.hero_icon_box.setCursor(Qt.PointingHandCursor)
        self.hero_icon_box.setToolTip("Profili Düzenle / Simgeyi Değiştir")
        self.hero_icon_box.setStyleSheet("QFrame { background: rgba(139, 92, 246, 0.18); border: 1px solid rgba(168, 85, 247, 0.45); border-radius: 12px; } QFrame:hover { background: rgba(139, 92, 246, 0.32); border-color: #C084FC; }")
        self.hero_icon_box.mousePressEvent = lambda e: self.edit_profile() if e.button() == Qt.LeftButton else None
        hero_icon_lay = QVBoxLayout(self.hero_icon_box)
        hero_icon_lay.setContentsMargins(0, 0, 0, 0)
        self.hero_icon_lbl = QLabel("")
        self.hero_icon_lbl.setAlignment(Qt.AlignCenter)
        self.hero_icon_lbl.setStyleSheet("font-size: 30px; font-weight: bold; color: #EDE9FE; background: transparent; font-family: 'Segoe UI Emoji', 'Apple Color Emoji', 'Noto Color Emoji', 'Segoe UI', sans-serif;")
        hero_icon_lay.addWidget(self.hero_icon_lbl)
        hero_layout.addWidget(self.hero_icon_box)

        hero_text_lay = QVBoxLayout()
        hero_text_lay.setSpacing(6)

        # Eyebrow doubles as the profile switcher trigger: "SEÇİLİ PROFİL ▾"
        self.hero_switch_btn = QPushButton()
        self.hero_switch_btn.setObjectName("HeroSwitchBtn")
        self.hero_switch_btn.setCursor(Qt.PointingHandCursor)
        self.hero_switch_btn.setFlat(True)
        self.hero_switch_btn.setStyleSheet("QPushButton#HeroSwitchBtn { background: transparent; border: none; padding: 0; text-align: left; }")
        switch_lay = QHBoxLayout(self.hero_switch_btn)
        switch_lay.setContentsMargins(0, 0, 0, 0)
        switch_lay.setSpacing(6)
        self.hero_eyebrow = QLabel("SEÇİLİ PROFİL")
        self.hero_eyebrow.setStyleSheet("font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif; font-size: 11px; font-weight: 700; color: #C084FC; letter-spacing: 1.5px; background: transparent;")
        self.hero_eyebrow.setVisible(True)
        self.hero_eyebrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hero_switch_caret = QLabel("▾")
        self.hero_switch_caret.setStyleSheet("font-size: 13px; color: #C084FC; background: transparent;")
        self.hero_switch_caret.setAttribute(Qt.WA_TransparentForMouseEvents)
        switch_lay.addWidget(self.hero_eyebrow)
        switch_lay.addWidget(self.hero_switch_caret)
        switch_lay.addStretch()
        self.hero_switch_btn.setFixedHeight(18)
        self.hero_switch_btn.clicked.connect(lambda checked=False: self.open_profile_switcher())
        hero_text_lay.addWidget(self.hero_switch_btn)

        self.hero_title = ElidedLabel("Profil Seçilmedi")
        self.hero_title.setStyleSheet("font-size: 22px; font-weight: 800; color: #F8FAFC; background: transparent;")
        self.hero_title.setCursor(Qt.PointingHandCursor)
        self.hero_title.mousePressEvent = lambda e: self.open_profile_switcher() if e.button() == Qt.LeftButton else None
        hero_text_lay.addWidget(self.hero_title)

        self.hero_subtitle = ElidedLabel("")
        self.hero_subtitle.setStyleSheet("font-size: 13px; color: #94A3B8; background: transparent;")
        self.hero_subtitle.setVisible(False)
        hero_text_lay.addWidget(self.hero_subtitle)

        hero_badges_lay = QHBoxLayout()
        hero_badges_lay.setSpacing(6)
        hero_badges_lay.setAlignment(Qt.AlignVCenter)

        self.hero_badge_ver = QLabel("v --")
        self.hero_badge_ver.setStyleSheet("background: rgba(139, 92, 246, 0.16); color: #C084FC; border: 1px solid rgba(139, 92, 246, 0.28); border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 700;")

        self.hero_badge_sep1 = QLabel("·")
        self.hero_badge_sep1.setStyleSheet("color: #475569; font-weight: bold; font-size: 13px; background: transparent;")

        self.hero_badge_loader = QLabel("Vanilla")
        self.hero_badge_loader.setStyleSheet("color: #CBD5E1; font-size: 12px; font-weight: 600; background: transparent;")

        self.hero_badge_sep2 = QLabel("·")
        self.hero_badge_sep2.setStyleSheet("color: #475569; font-weight: bold; font-size: 13px; background: transparent;")

        self.hero_badge_ram = QLabel("4096 MB")
        self.hero_badge_ram.setStyleSheet("color: #94A3B8; font-size: 12px; font-weight: 500; background: transparent;")

        self.hero_badge_sep3 = QLabel("·")
        self.hero_badge_sep3.setStyleSheet("color: #475569; font-weight: bold; font-size: 13px; background: transparent;")

        self.hero_badge_play = QLabel("0s")
        self.hero_badge_play.setStyleSheet("color: #94A3B8; font-size: 12px; font-weight: 500; background: transparent;")

        hero_badges_lay.addWidget(self.hero_badge_ver)
        hero_badges_lay.addWidget(self.hero_badge_sep1)
        hero_badges_lay.addWidget(self.hero_badge_loader)
        hero_badges_lay.addWidget(self.hero_badge_sep2)
        hero_badges_lay.addWidget(self.hero_badge_ram)
        hero_badges_lay.addWidget(self.hero_badge_sep3)
        hero_badges_lay.addWidget(self.hero_badge_play)
        hero_badges_lay.addStretch()

        hero_text_lay.addLayout(hero_badges_lay)
        hero_layout.addLayout(hero_text_lay, 1)

        # Right side: big OYNA, then icon actions (original labels live on as tooltips / menu items)
        hero_actions_lay = QVBoxLayout()
        hero_actions_lay.setSpacing(8)
        hero_actions_lay.setAlignment(Qt.AlignVCenter)

        self.card_play_btn = CardPlayButton("OYNA")
        self.card_play_btn.clicked.connect(lambda checked=False: self.on_play())
        hero_actions_lay.addWidget(self.card_play_btn)

        icons_lay = QHBoxLayout()
        icons_lay.setSpacing(6)
        icons_lay.addStretch()

        self.hero_edit_btn = QPushButton()
        self.hero_edit_btn.setToolTip("Profili Düzenle")
        self.hero_edit_btn.clicked.connect(self.edit_profile)

        self.hero_open_folder = QPushButton()
        self.hero_open_folder.setToolTip("Klasörü Aç")
        self.hero_open_folder.clicked.connect(self.open_profile_folder)

        self.hero_more_btn = QPushButton()
        self.hero_more_btn.setToolTip("Diğer")
        self.hero_more_btn.clicked.connect(lambda checked=False: self._show_hero_more_menu())

        for b, icon_name in ((self.hero_edit_btn, "edit"), (self.hero_open_folder, "folder"), (self.hero_more_btn, "more")):
            b.setObjectName("HeroActionBtn")
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedSize(40, 34)
            b.setIcon(ui_icon("actions", icon_name))
            b.setIconSize(QSize(18, 18))
            b.setStyleSheet("QPushButton#HeroActionBtn { padding: 0; }")
            icons_lay.addWidget(b)
        icons_lay.addStretch()
        hero_actions_lay.addLayout(icons_lay)
        hero_layout.addLayout(hero_actions_lay)

        # Kept as the "⋯" menu action's target and label source; not placed in a layout.
        self.hero_shortcut_btn = QPushButton("Masaüstü Kısayolu", self.hero_card)
        self.hero_shortcut_btn.clicked.connect(self.create_profile_shortcut)
        self.hero_shortcut_btn.hide()

        profile_layout.addWidget(self.hero_card)

        # Profile switcher contents: buttons, search and list move into a popup (texts unchanged)
        self.add_profile_btn = QPushButton("+ YENİ PROFİL")
        self.add_profile_btn.setObjectName("AddProfileBtn")
        self.add_profile_btn.setCursor(Qt.PointingHandCursor)
        self.add_profile_btn.clicked.connect(lambda checked=False: (self.profile_switcher.hide(), self.add_profile()))

        self.install_file_btn = QPushButton("ZİP'TEN KUR")
        self.install_file_btn.setObjectName("InstallFileBtn")
        self.install_file_btn.setCursor(Qt.PointingHandCursor)
        self.install_file_btn.clicked.connect(lambda checked=False: (self.profile_switcher.hide(), self.install_from_file()))

        self.profile_search = QLineEdit()
        self.profile_search.setObjectName("ProfileSearch")
        self.profile_search.setPlaceholderText("Profillerde ara...")
        self.profile_search.textChanged.connect(self.filter_profiles)

        from PySide6.QtGui import QShortcut, QKeySequence

        self.profile_list = QListWidget()
        self.profile_list.setObjectName("ProfileList")
        self.profile_list.itemClicked.connect(self._on_profile_item_clicked)
        self.profile_list.itemDoubleClicked.connect(lambda item=None: self.on_play())
        self.profile_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.profile_list.customContextMenuRequested.connect(self.show_profile_context_menu)
        self.refresh_profile_list()

        self.profile_switcher = ProfileSwitcherPopup(
            self.profile_search, self.profile_list, self.add_profile_btn, self.install_file_btn, self.profile_page
        )

        # Klavye kısayolları (Enter -> Oyna anywhere on the profile screen, Delete -> Sil inside the switcher)
        self.shortcut_play = QShortcut(QKeySequence("Return"), self.profile_page)
        self.shortcut_play.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_play.activated.connect(self._on_return_shortcut)
        self.shortcut_del = QShortcut(QKeySequence("Delete"), self.profile_list)
        self.shortcut_del.activated.connect(self.delete_profile)

        # İlk profili otomatik seç
        if self.profile_list.count() > 0:
            self.profile_list.setCurrentRow(0)

        self.pack_browser = ModrinthBrowser("modpack", parent=self.stack)
        self.pack_browser.item_selected.connect(self.on_browser_item_selected)
        self.pack_browser.update_item_requested.connect(self.on_browser_update_requested)
        self.pack_browser.install_local_requested.connect(self.install_from_file)
        self.pack_browser.selection_cleared.connect(self.on_detail_panel_closed)

        self.mod_browser = ModrinthBrowser("mod", parent=self.stack)
        self.mod_browser.item_selected.connect(self.on_browser_item_selected)
        self.mod_browser.selection_cleared.connect(self.on_detail_panel_closed)

        self.shader_browser = ModrinthBrowser("shader", parent=self.stack)
        self.shader_browser.item_selected.connect(self.on_browser_item_selected)
        self.shader_browser.selection_cleared.connect(self.on_detail_panel_closed)

        self.stack.addWidget(self.profile_page)
        self.stack.addWidget(self.pack_browser)
        self.stack.addWidget(self.mod_browser)
        self.stack.addWidget(self.shader_browser)

        # Bedrock Page (4)
        self.bedrock_page = QWidget()
        bed_layout = QVBoxLayout(self.bedrock_page)
        bed_lbl = QLabel("Minecraft: Bedrock Edition")
        bed_lbl.setStyleSheet("font-size: 42px; font-weight: 900; color: white; margin-bottom: 10px;")
        bed_lbl.setWordWrap(True)

        bed_lbl.setAlignment(Qt.AlignCenter)

        self.bed_desc = QLabel("Windows 10/11 için optimize edilmiş, çapraz platform destekli sürüm.")

        self.bed_desc.setStyleSheet("font-size: 16px; color: #CCCCCC; margin-bottom: 40px;")
        self.bed_desc.setWordWrap(True)
        self.bed_desc.setAlignment(Qt.AlignCenter)
        self.bed_btn = QPushButton("BEDROCK OYNA")
        self.bed_btn.setCursor(Qt.PointingHandCursor)
        self.bed_btn.setStyleSheet("""

            QPushButton {

                background: #10B981;

                color: white; font-size: 24px; font-weight: bold;

                padding: 20px 50px; border-radius: 15px; border: 2px solid #88FFCC;

            }

            QPushButton:hover {

                background: #34D399;

                border: 2px solid #FFFFFF;

            }

            QPushButton:pressed { background: #0E7568; border: 2px solid #11998e; }

        """)
        self.bed_btn.clicked.connect(lambda x=None: safe_open_path("shell:AppsFolder\\Microsoft.MinecraftUWP_8wekyb3d8bbwe!App"))
        bed_layout.addStretch()
        bed_layout.addWidget(bed_lbl)
        bed_layout.addWidget(self.bed_desc)
        bed_layout.addWidget(self.bed_btn, alignment=Qt.AlignCenter)
        bed_layout.addStretch()
        self.stack.addWidget(self.bedrock_page)

        # Dungeons placeholders (compatibility & localization)
        self.dun_desc = QLabel("Zindanları keşfet, efsanevi silahlar kuşan ve Arch-Illager'ı yen!")
        self.dun_btn = QPushButton("ZİNDANA GİR")
        self.dun_mods_btn = QPushButton("Kurulu Modlar")

        self.server_page = ServerWidget(self)
        self.server_widget = self.server_page
        self.stack.addWidget(self.server_page)

        self.settings_page = self._build_settings_page()
        self.stack.addWidget(self.settings_page)

        self.splitter.addWidget(self.stack)
        # QStackedWidget gizli sayfaların minimum genişliğini de sayar; yalnızca aktif sayfa boyut belirlesin.
        for stk in (self.stack,):
            stk.currentChanged.connect(lambda _i, s=stk: self._fit_stack_to_current(s))

        self.right_stack = QStackedWidget(self.splitter)
        self.right_stack.setWindowFlags(Qt.Widget)

        self.detail_panel = DetailPanel(parent=self.right_stack)
        self.detail_panel.download_requested.connect(self.download_project)
        self.detail_panel.drawer_closed.connect(self.on_detail_panel_closed)
        self.right_stack.addWidget(self.detail_panel)

        self.installed_mods_panel = InstalledModsPanel()
        self.installed_mods_panel.setVisible(False)
        # Embedded under the card: align its edges with the card instead of its old drawer padding.
        self.installed_mods_panel.layout().setContentsMargins(0, 0, 0, 0)
        profile_layout.addWidget(self.installed_mods_panel, 1)

        self.splitter.addWidget(self.right_stack)
        self.splitter.setSizes([620, 600])
        self.right_stack.hide()

        content_layout.addWidget(self.splitter)

        self.action_bar = ActionBar()
        self.action_bar.attach_card_button(self.card_play_btn)
        self.action_bar.play_clicked.connect(self.on_play)
        self.action_bar.folder_btn.clicked.connect(lambda x=None: safe_open_path(self.mc_dir))
        content_layout.addWidget(self.action_bar)

        main_layout.addLayout(content_layout)

        self.nav_bar.on_nav_click("home", play_sound=False)
        self.switch_tab("home")
        self.on_profile_selected()
        self.detail_panel.hide()

        # Ambient Particle Canvas Overlay
        self.particle_overlay = ParticleOverlay(self)
        self.particle_overlay.set_enabled(self.settings.get("particles_enabled", True))
        t_key = self.settings.get("theme", "electric_amethyst")
        self.particle_overlay.set_palette(theme_manager.get_theme(t_key).get("particles", []))
        self.particle_overlay.set_preset(self.settings.get("particle_preset", "portal"))
        self.particle_overlay.set_opacity_percent(self.settings.get("particle_opacity", 50))
        self.particle_overlay.resize(self.size())
        self.particle_overlay.raise_()

        # Durum çubuğu: hidden; its messages feed the card OYNA's status line while a launch is busy.
        self.statusBar().setStyleSheet("")
        self.statusBar().messageChanged.connect(self._on_status_message)
        self.statusBar().showMessage("Vega Launcher hazır — Profil seçip OYNA'ya basın!")
        self.statusBar().hide()
        self._sync_action_bar_visibility()
        self.start_update_checker()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'particle_overlay') and self.particle_overlay:
            self.particle_overlay.resize(self.size())
            self.particle_overlay.raise_()

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, 'particle_overlay') and self.particle_overlay:
            if self.isMinimized() or not self.isVisible() or getattr(self, '_is_game_running', False):
                self.particle_overlay.pause()
            else:
                self.particle_overlay.resume()

    def hideEvent(self, event):
        super().hideEvent(event)
        if hasattr(self, 'particle_overlay') and self.particle_overlay:
            self.particle_overlay.pause()

    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, 'particle_overlay') and self.particle_overlay:
            if not self.isMinimized() and not getattr(self, '_is_game_running', False):
                self.particle_overlay.resume()
        if not getattr(self, '_has_played_startup_sound', False):
            self._has_played_startup_sound = True
            if hasattr(self, 'sound_mgr') and self.sound_mgr and self.sound_mgr.is_enabled():
                QTimer.singleShot(150, self.sound_mgr.play_door_open)

    def apply_language(self, lang="tr"):
        i18n.set_language(lang)
        self.lang = lang
        en = is_en()
        if hasattr(self, "nav_bar"):
            self.nav_bar.set_language(lang)
        if hasattr(self, "action_bar"):
            self.action_bar.set_language(lang)
        if hasattr(self, "hero_icon_box"):
            self.hero_icon_box.setToolTip(tx("Edit Profile / Change Icon", "Profili Düzenle / Simgeyi Değiştir"))
        if hasattr(self, "hero_eyebrow"):
            self.hero_eyebrow.setText(tx("SELECTED PROFILE", "SEÇİLİ PROFİL"))
            self.hero_edit_btn.setToolTip(tx("Edit Profile", "Profili Düzenle"))
            self.hero_shortcut_btn.setText(tx("Desktop Shortcut", "Masaüstü Kısayolu"))
            self.hero_open_folder.setToolTip(tx("Open Folder", "Klasörü Aç"))
            self.hero_more_btn.setToolTip(tx("More", "Diğer"))
            self.add_profile_btn.setText(tx("+ New Profile", "+ Yeni Profil"))
            self.install_file_btn.setText(tx("Install Zip", "Zip'ten Kur"))
            self.profile_search.setPlaceholderText(tx("Search profiles...", "Profillerde ara..."))
        if hasattr(self, "bed_desc"):
            self.bed_desc.setText(
                tx("Optimized for Windows 10/11 with cross-platform support.", "Windows 10/11 için optimize edilmiş, çapraz platform destekli sürüm.")
            )
            self.bed_btn.setText(tx("PLAY BEDROCK", "BEDROCK OYNA"))
        if hasattr(self, "dun_desc"):
            self.dun_desc.setText(
                tx("Explore dungeons, equip legendary weapons, and defeat the Arch-Illager!", "Zindanları keşfet, efsanevi silahlar kuşan ve Arch-Illager'ı yen!")
            )
            self.dun_btn.setText(tx("ENTER DUNGEON", "ZİNDANA GİR"))
            self.dun_mods_btn.setText(tx("Installed Mods", "Kurulu Modlar"))
        if hasattr(self, "lbl_settings_title"):
            self.lbl_settings_title.setText(tx("Application Settings", "Uygulama Ayarları"))
            self.lbl_card_gen_hdr.setText(tx("General, Language & Window", "Genel, Dil & Pencere"))
            self.lbl_card_perf_hdr.setText(tx("Game & Performance (Java / RAM)", "Oyun & Performans (Java / RAM)"))
            self.lbl_card_acc_hdr.setText(tx("Microsoft Account & Appearance", "Microsoft Hesabı & Görünüm"))
            self.lbl_card_sys_hdr.setText(tx("Storage & Updates", "Depolama & Güncelleme"))
            self.lbl_lang_field.setText(tx("Interface Language:", "Arayüz Dili / Language:"))
            self.lbl_winsize_field.setText(tx("Startup & Window Size:", "Açılış & Pencere Boyutu:"))
            self.lbl_onlaunch_field.setText(tx("When Game Launches:", "Oyun Başladığında Başlatıcı:"))
            self.lbl_defram_field.setText(tx("Default RAM (MB):", "Varsayılan RAM Miktarı (MB):"))
            self.lbl_java_field.setText(tx("Custom Java Path (Empty = Auto):", "Özel Java Yolu (Boş = Otomatik):"))
            self.lbl_jvm_field.setText(tx("Extra JVM Arguments:", "Ek JVM Argümanları:"))
            self.lbl_bg_field.setText(tx("Custom Background Image:", "Özel Arka Plan Görseli:"))

            self.combo_winsize.blockSignals(True)
            ws_items = (
                ["Auto (Fit to Screen)", "Compact (1280 x 720)", "Medium (1350 x 755)", "Wide (1440 x 810)", "Fullscreen (Maximized)", "Remember Last Size"]
                if en else
                ["Otomatik (Ekrana Göre)", "Kompakt (1280 x 720)", "Yarı Ekran / Orta (1350 x 755)", "Geniş (1440 x 810)", "Tam Ekran (Maksimize)", "Son Boyutu Hatırla"]
            )
            for i, txt in enumerate(ws_items):
                self.combo_winsize.setItemText(i, txt)
            self.combo_winsize.blockSignals(False)

            self.combo_onlaunch.blockSignals(True)
            ol_items = (
                ["Minimize to Taskbar", "Keep Open", "Hide Completely (Reopen on Exit)"]
                if en else
                ["Simge Durumuna Küçült", "Açık Tut", "Tamamen Gizle (Oyun Kapanınca Aç)"]
            )
            for i, txt in enumerate(ol_items):
                self.combo_onlaunch.setItemText(i, txt)
            self.combo_onlaunch.blockSignals(False)

            self.line_java_path.setPlaceholderText(tx("Auto (Default Java)", "Otomatik (Varsayılan Java)"))
            self.btn_browse_java.setText(tx("Browse...", "Gözat..."))
            self.btn_reset_java.setText(tx("Reset", "Sıfırla"))
            if hasattr(self, "lbl_temurin_field"):
                self.lbl_temurin_field.setText(tx("Adoptium Temurin Java Runtimes:", "Dahili Java Runtimes (Adoptium Temurin):"))
                self._refresh_temurin_ui()
            self.line_jvm_args.setPlaceholderText(
                tx("E.g.: -XX:+UseG1GC -Dsun.rmi.dgc.server.gcInterval=2147483646", "Örn: -XX:+UseG1GC -Dsun.rmi.dgc.server.gcInterval=2147483646")
            )

            self.btn_apply_ram_all.setText(tx("Apply to All Profiles", "Tüm Profillere Uygula"))
            self.btn_acc_login.setText(tx("Sign In / Switch Account", "Giriş Yap / Hesap Değiştir"))
            self.btn_acc_logout.setText(tx("Sign Out", "Oturumu Kapat"))
            self.btn_choose_bg.setText(tx("Choose Image...", "Arka Plan Seç..."))
            self.btn_reset_bg.setText(tx("Default Background", "Varsayılan Arka Plan"))
            self.btn_f_mc.setText(tx(".minecraft Folder", ".minecraft Klasörü"))
            self.btn_f_prof.setText(tx("Profiles Folder", "Profiller Klasörü"))
            self.btn_f_srv.setText(tx("Servers Folder", "Sunucular Klasörü"))
            self.btn_clear_cache.setText(tx("Clear Logs & Cache", "Log & Önbellek Temizle"))
            self.btn_check_updates.setText(tx("Check for Updates", "Güncellemeleri Kontrol Et"))

            if hasattr(self, "lbl_theme_field"):
                self.lbl_card_acc_hdr.setText(tx("Account, Appearance & Sounds", "Hesap, Görünüm & Sesler"))
                self.lbl_theme_field.setText(tx("Interface Theme / Accent:", "Arayüz Teması / Vurgu:"))
                if hasattr(self, "check_particles"):
                    self.check_particles.blockSignals(True)
                    self.check_particles.setText(tx("Ambient Particles (Smart Performance Mode)", "Ortam Parçacıkları (Akıllı Performans Modu)"))
                    self.check_particles.blockSignals(False)
                if hasattr(self, "lbl_particle_preset"):
                    self.lbl_particle_preset.setText(tx("Particle Style:", "Parçacık Efekti:"))
                if hasattr(self, "combo_particle_preset"):
                    self.combo_particle_preset.blockSignals(True)
                    cur_p = self.settings.get("particle_preset", "portal")
                    presets_map = [
                        ("portal", tx("Nether & Ender Portal (Default)", "Nether & Ender Portal (Varsayılan)")),
                        ("runes", tx("Enchanting Runes (SGA)", "Büyü Masası Rünleri (SGA)")),
                        ("stars", tx("End Rod Stars", "End Çubuğu Yıldızları")),
                        ("souls", tx("Souls & Sculk", "Ruhlar & Sculk")),
                        ("sparkles", tx("Sparkles & Flames", "Kıvılcımlar & Alevler")),
                        ("all", tx("Mixed (All)", "Karışık (Tümü)")),
                    ]
                    self.combo_particle_preset.clear()
                    for k, label in presets_map:
                        self.combo_particle_preset.addItem(label, k)
                    idx = self.combo_particle_preset.findData(cur_p)
                    if idx >= 0:
                        self.combo_particle_preset.setCurrentIndex(idx)
                    self.combo_particle_preset.blockSignals(False)
                if hasattr(self, "lbl_particle_opacity"):
                    self.lbl_particle_opacity.setText(tx("Opacity Level:", "Saydamlık Düzeyi:"))
                if hasattr(self, "check_sounds"):
                    self.check_sounds.blockSignals(True)
                    self.check_sounds.setText(tx("UI & Alert Sound Effects", "UI & Bildirim Ses Efektleri"))
                    self.check_sounds.blockSignals(False)
                self.lbl_volume_field.setText(tx("Volume:", "Ses Düzeyi:"))
                self.btn_test_sound.setText("Test")

                # Update theme combo names
                cur_data = self.settings.get("theme", "electric_amethyst")
                self.combo_theme.blockSignals(True)
                self.combo_theme.clear()
                for k, name in theme_manager.get_theme_names(lang):
                    self.combo_theme.addItem(name, k)
                idx = self.combo_theme.findData(cur_data)
                if idx >= 0:
                    self.combo_theme.setCurrentIndex(idx)
                self.combo_theme.blockSignals(False)

        if hasattr(self, "nav_bar"):
            self.nav_bar.set_language(lang)
        if hasattr(self, "installed_mods_panel"):
            self.installed_mods_panel.set_language(lang)
        if hasattr(self, "detail_panel"):
            self.detail_panel.set_language(lang)
        for b_attr in ("pack_browser", "mod_browser", "shader_browser"):
            if hasattr(self, b_attr):
                getattr(self, b_attr).set_language(lang)
        if hasattr(self, "server_page") and hasattr(self.server_page, "set_language"):
            self.server_page.set_language(lang)
        if hasattr(self, "profile_list"):
            for i in range(self.profile_list.count()):
                item = self.profile_list.item(i)
                w = self.profile_list.itemWidget(item)
                if w and hasattr(w, "set_language"):
                    w.set_language(lang)
            right_vis = self.right_stack.isVisible() if hasattr(self, "right_stack") else False
            self.on_profile_selected(force=True)
            if hasattr(self, "right_stack") and hasattr(self, "stack") and self.stack.currentIndex() != 0:
                self.right_stack.setVisible(right_vis)
        self._refresh_account_status_label()

    def filter_profiles(self, text):
        search_text = text.lower()
        for i in range(self.profile_list.count()):
            item = self.profile_list.item(i)
            pid = item.data(Qt.UserRole)
            pdata = self.profiles.get(pid, {})
            name = pdata.get("name", "").lower()
            item.setHidden(search_text not in name)

    def open_profile_folder(self):
        pid, pdata = self.get_selected_profile()
        if pdata and os.path.exists(pdata["path"]):
            safe_open_path(pdata["path"])
        else:
            safe_open_path(self.profiles_dir)

    def create_profile_shortcut(self):
        pid, pdata = self.get_selected_profile()
        if not pid or not pdata:
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("Please select a profile first.", "Lütfen önce bir profil seçin.")
            )
            return

        pname = pdata.get("name", tx("Profile", "Profil")).strip()
        desktop_dir = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Desktop")
        if not os.path.exists(desktop_dir):
            try:
                os.makedirs(desktop_dir, exist_ok=True)
            except Exception:
                pass

        safe_name = re.sub(r'[\\/*?:"<>|]', "_", pname).strip() or "Minecraft Profile"
        shortcut_path = os.path.join(desktop_dir, f"{safe_name}.lnk")

        is_frozen = getattr(sys, "frozen", False)
        base_dir = os.path.dirname(sys.executable if is_frozen else os.path.abspath(__file__))

        icon_candidates = [
            os.path.join(base_dir, "assets", "ender_pearl.ico"),
            os.path.join(base_dir, "ender_pearl.ico"),
            os.path.join(base_dir, "enderman_icon.ico"),
        ]
        icon_path = next((ic for ic in icon_candidates if os.path.exists(ic)), sys.executable)

        if is_frozen:
            target_path = sys.executable
            arguments = f'--launch "{pid}"'
            work_dir = base_dir
        else:
            target_script = os.path.join(base_dir, "main.py")
            pythonw = sys.executable.replace("python.exe", "pythonw.exe")
            target_path = pythonw if os.path.exists(pythonw) else sys.executable
            arguments = f'"{target_script}" --launch "{pid}"'
            work_dir = base_dir

        try:
            created = False
            # Method 1: Direct Windows COM dispatch (fastest, in-process, zero temp files)
            try:
                import win32com.client
                shell = win32com.client.Dispatch("WScript.Shell")
                shortcut = shell.CreateShortcut(shortcut_path)
                shortcut.TargetPath = target_path
                shortcut.Arguments = arguments
                shortcut.Description = f"{safe_name} - Vega Launcher"
                shortcut.IconLocation = f"{icon_path}, 0"
                shortcut.WorkingDirectory = work_dir
                shortcut.Save()
                created = True
            except Exception:
                created = False

            # Method 2: Native PowerShell COM call (no temp file on disk, fully handles unicode)
            if not created:
                try:
                    import base64
                    _ps = lambda s: str(s).replace("'", "''")
                    ps_script = (
                        "$ws = New-Object -ComObject WScript.Shell\n"
                        f"$s = $ws.CreateShortcut('{_ps(shortcut_path)}')\n"
                        f"$s.TargetPath = '{_ps(target_path)}'\n"
                        f"$s.Arguments = '{_ps(arguments)}'\n"
                        f"$s.Description = '{_ps(safe_name)} - Vega Launcher'\n"
                        f"$s.IconLocation = '{_ps(icon_path)}, 0'\n"
                        f"$s.WorkingDirectory = '{_ps(work_dir)}'\n"
                        "$s.Save()\n"
                    )
                    enc = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
                    subprocess.run(
                        ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                        check=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    )
                    created = True
                except Exception:
                    created = False

            # Method 3: UTF-16LE VBScript fallback (standard Windows Script Host unicode encoding)
            if not created:
                vbs_args = arguments.replace('"', '""')
                vbs_safe_name = safe_name.replace('"', '""')
                vbs_shortcut_path = shortcut_path.replace('"', '""')
                vbs_target_path = target_path.replace('"', '""')
                vbs_icon_path = icon_path.replace('"', '""')
                vbs_work_dir = work_dir.replace('"', '""')
                vbs_script = f"""Set oWS = WScript.CreateObject("WScript.Shell")

sLinkFile = "{vbs_shortcut_path}"

Set oLink = oWS.CreateShortcut(sLinkFile)

oLink.TargetPath = "{vbs_target_path}"

oLink.Arguments = "{vbs_args}"

oLink.Description = "{vbs_safe_name} - Vega Launcher"

oLink.IconLocation = "{vbs_icon_path}, 0"

oLink.WorkingDirectory = "{vbs_work_dir}"

oLink.Save

"""
                vbs_path = os.path.join(os.environ.get("TEMP", "."), f"create_shortcut_{uuid.uuid4().hex[:8]}.vbs")
                try:
                    with open(vbs_path, "w", encoding="utf-16le") as f:
                        f.write(vbs_script)
                    subprocess.run(["wscript", vbs_path], check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    created = True
                finally:
                    if os.path.exists(vbs_path):
                        try:
                            os.remove(vbs_path)
                        except Exception:
                            pass

            if not os.path.exists(shortcut_path):
                raise RuntimeError("Shortcut file was not generated.")

            try:
                import ctypes
                ctypes.windll.shell32.SHChangeNotify(0x00002000, 0x0005, shortcut_path, None)
                ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
            except Exception:
                pass

            msg = (
                tx(f"Desktop shortcut created for '{pname}'!\n\nLocation: {shortcut_path}", f"'{pname}' için masaüstü kısayolu oluşturuldu!\n\nKonum: {shortcut_path}")
            )
            self.statusBar().showMessage(
                tx(f"Shortcut created for {pname}.", f"{pname} kısayolu oluşturuldu."),
                4000
            )
            QMessageBox.information(self, tx("Success", "Başarılı"), msg)
        except Exception as e:
            QMessageBox.critical(
                self,
                tx("Error", "Hata"),
                tx(f"Shortcut could not be created: {e}", f"Kısayol oluşturulamadı: {e}")
            )

    def switch_tab(self, key):
        key = "home" if key == "profiles" else key
        if getattr(self, "_current_tab_key", None) == key:
            return
        self._current_tab_key = key
        if hasattr(self, "nav_bar") and hasattr(self.nav_bar, "set_active_tab"):
            self.nav_bar.set_active_tab(key)
        mapping = {"home": 0, "packs": 1, "mods": 2, "shaders": 3, "bedrock_home": 4, "server": 5, "settings": 6}
        idx = mapping.get(key, 0)
        self.stack.setCurrentIndex(idx)
        if hasattr(self, 'particle_overlay') and self.particle_overlay:
            if not self.isMinimized() and not getattr(self, '_is_game_running', False):
                self.particle_overlay.resume()
                self.particle_overlay.raise_()

        if hasattr(self, "action_bar"):
            self._sync_action_bar_visibility()

        if key == "home":
            # The mods panel lives under the profile card now; the side drawer stays closed here.
            self.right_stack.hide()
        elif key == "packs":
            # Modpack tab: drawer is closed unless a card is actively selected for the open detail_panel
            sel_card = getattr(self.pack_browser, 'selected_card', None)
            cur_proj = getattr(self.detail_panel, 'current_project', None)
            sel_data = getattr(sel_card, 'data', None) if sel_card is not None else None
            same_proj = (
                sel_card is not None
                and (
                    not isinstance(cur_proj, dict)
                    or not isinstance(sel_data, dict)
                    or (cur_proj.get("project_id") or cur_proj.get("id") or cur_proj.get("slug"))
                    == (sel_data.get("project_id") or sel_data.get("id") or sel_data.get("slug"))
                )
            )
            if sel_card and same_proj and self.right_stack.isVisible() and self.right_stack.currentWidget() == self.detail_panel:
                self.pack_browser.set_columns(3)
                self.right_stack.show()
            else:
                self.right_stack.hide()
                self.pack_browser.set_columns(4)
                if hasattr(self.pack_browser, 'clear_selection'):
                    self.pack_browser.clear_selection()
            self.pack_browser.refresh_if_needed()
        elif key in ["bedrock_home", "server", "settings"]:
            self.right_stack.hide()
            if key == "settings":
                self._refresh_account_status_label()
        else:
            # Store/search tabs (mods / shaders)
            browser = self.mod_browser if key == "mods" else self.shader_browser
            sel_card = getattr(browser, 'selected_card', None)
            cur_proj = getattr(self.detail_panel, 'current_project', None)
            sel_data = getattr(sel_card, 'data', None) if sel_card is not None else None
            same_proj = (
                sel_card is not None
                and (
                    not isinstance(cur_proj, dict)
                    or not isinstance(sel_data, dict)
                    or (cur_proj.get("project_id") or cur_proj.get("id") or cur_proj.get("slug"))
                    == (sel_data.get("project_id") or sel_data.get("id") or sel_data.get("slug"))
                )
            )
            if sel_card and same_proj and self.right_stack.isVisible() and self.right_stack.currentWidget() == self.detail_panel:
                browser.set_columns(3)
                self.right_stack.show()
            else:
                self.right_stack.hide()
                browser.set_columns(4)
                if hasattr(browser, 'clear_selection'):
                    browser.clear_selection()
            if key == "mods": self.mod_browser.refresh_if_needed()
            elif key == "shaders": self.shader_browser.refresh_if_needed()

    def on_game_changed(self, game_name):
        self.detail_panel.hide()
        if game_name == "Minecraft: Java Edition":
            self.switch_tab("home")
        elif game_name == "Minecraft for Windows":
            self.switch_tab("bedrock_home")
        self._sync_action_bar_visibility()  # switch_tab may early-return when the tab is unchanged

    def _sync_action_bar_visibility(self):
        # Slim Java bar: every Java screen except Profiller (OYNA lives on the card there); never in Bedrock mode.
        java = self.nav_bar.game_selector.currentText() == "Minecraft: Java Edition"
        self.action_bar.setVisible(java and getattr(self, "_current_tab_key", "home") not in ("home", "bedrock_home"))

    def on_browser_item_selected(self, data):
        prev = getattr(self.detail_panel, "current_project", None)
        if (
            not self.right_stack.isHidden()
            and self.right_stack.currentWidget() == self.detail_panel
            and not self.detail_panel.isHidden()
            and isinstance(prev, dict)
            and isinstance(data, dict)
        ):
            prev_id = prev.get("project_id") or prev.get("id") or prev.get("slug")
            new_id = data.get("project_id") or data.get("id") or data.get("slug")
            if (
                prev_id
                and new_id
                and prev_id == new_id
                and prev.get("filter_version") == data.get("filter_version")
                and prev.get("filter_loader") == data.get("filter_loader")
            ):
                return
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            self.sound_mgr.play_enderchest_open()
        self.right_stack.setCurrentWidget(self.detail_panel)
        self.detail_panel.update_info(data)
        self.detail_panel.show()
        self.right_stack.show()
        total_w = self.splitter.width() or self.width() or 1440
        self.splitter.setSizes([max(total_w - 360, 600), 360])
        current_w = self.stack.currentWidget()
        if hasattr(current_w, 'set_columns'):
            current_w.set_columns(3)

    def on_detail_panel_closed(self):
        self.detail_panel.hide()
        self.detail_panel.current_project = None
        self.detail_panel.current_data = None
        self.right_stack.hide()
        current_w = self.stack.currentWidget()
        if hasattr(current_w, 'set_columns'):
            current_w.set_columns(4)
        if hasattr(current_w, 'clear_selection'):
            current_w.clear_selection()

    def refresh_profile_list(self):
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        unknown_txt = tx("Unknown", "Bilinmiyor")
        self._active_selected_profile_id = None
        self._last_selected_profile_row = -1
        self.profile_list.clear()
        from profile_store import sort_profiles_by_recent
        for pid in sort_profiles_by_recent(self.profiles):
            pdata = self.profiles[pid]
            item = QListWidgetItem()
            item.setData(Qt.UserRole, pid)

            widget = ProfileWidget(
                pdata.get('name', unknown_txt),
                pdata.get('version', unknown_txt),
                pdata.get('ram', 4096),
                pid,
                icon=pdata.get('icon', ''),
                lang=lang,
            )
            widget.update_clicked.connect(self.on_profile_update_clicked)

            if hasattr(self, 'available_updates') and pid in self.available_updates:
                ver_id, url = self.available_updates[pid]
                widget.update_btn.setVisible(True)
                widget.new_version_id = ver_id
                widget.new_url = url

            from PySide6.QtCore import QSize
            item.setSizeHint(QSize(100, 74))

            self.profile_list.addItem(item)
            self.profile_list.setItemWidget(item, widget)

    def _get_profile_item(self, profile_id):
        for i in range(self.profile_list.count()):
            item = self.profile_list.item(i)
            if item and item.data(Qt.UserRole) == profile_id:
                return item
        return None

    def _get_profile_widget(self, profile_id):
        for i in range(self.profile_list.count()):
            item = self.profile_list.item(i)
            if item and item.data(Qt.UserRole) == profile_id:
                return self.profile_list.itemWidget(item)
        return None

    def _generate_unique_profile_name(self, base_name):
        return self._get_profile_store().generate_unique_profile_name(
            base_name, getattr(self, "profiles", {})
        )

    def get_active_profile_loader(self, pdata=None):
        if pdata is None:
            _, pdata = self.get_selected_profile()
        from mod_manager import detect_profile_loader
        return detect_profile_loader(pdata)

    def _update_hero_card_banner(self, pdata=None):
        if not hasattr(self, 'hero_card'):
            return
        if not pdata:
            self.hero_card.setStyleSheet("")
            return

        banner = pdata.get("banner", "")
        if banner and banner in theme_manager.BANNER_PRESETS:
            preset = theme_manager.BANNER_PRESETS[banner]
            self.hero_card.setStyleSheet(f"""

                QFrame#HeroCard {{

                    background: {preset['gradient']};

                    border: 1.5px solid {preset['accent']};

                    border-radius: 10px;

                }}

            """)
        elif banner and os.path.exists(banner):
            fwd = banner.replace("\\", "/")
            self.hero_card.setStyleSheet(f"""

                QFrame#HeroCard {{

                    background-image: url('{fwd}');

                    background-position: center;

                    border: 1.5px solid rgba(139, 92, 246, 0.35);

                    border-radius: 10px;

                }}

            """)
        else:
            self.hero_card.setStyleSheet("")

    def _on_status_message(self, text):
        busy = not self.action_bar.progress.isHidden() or not self.action_bar.play_btn.isEnabled()
        self.card_play_btn.set_subtext(text if busy else "")

    def open_profile_switcher(self):
        self.profile_switcher.open_below(self.hero_switch_btn)

    def _on_return_shortcut(self):
        # Typing in a search box (mods panel or switcher) must not launch the game.
        if isinstance(QApplication.focusWidget(), QLineEdit):
            return
        self.profile_switcher.hide()
        self.on_play()

    def _show_hero_more_menu(self):
        menu = QMenu(self)
        shortcut_action = menu.addAction(self.hero_shortcut_btn.text())
        mc_action = menu.addAction(".MİNECRAFT")
        shortcut_action.setEnabled(self.hero_shortcut_btn.isEnabled())
        action = menu.exec(self.hero_more_btn.mapToGlobal(QPoint(0, self.hero_more_btn.height())))
        if action == shortcut_action:
            self.hero_shortcut_btn.click()
        elif action == mc_action:
            safe_open_path(self.mc_dir)

    def _on_profile_item_clicked(self, item=None):
        clicked_pid = item.data(Qt.UserRole) if item is not None else self.get_selected_profile()[0]
        if clicked_pid is not None and clicked_pid == getattr(self, "_active_selected_profile_id", None):
            return
        if hasattr(self, 'sound_mgr') and self.sound_mgr:
            self.sound_mgr.play_click()
        self.on_profile_selected()

    def on_profile_selected(self, force=False):
        pid, pdata = self.get_selected_profile()
        if not force and pid is not None and pid == getattr(self, "_active_selected_profile_id", None) and pdata:
            return
        self._active_selected_profile_id = pid if pdata else None
        if pdata:
            from runtime_provisioner import RuntimeProvisioner
            self.active_profile_version = (
                pdata.get('game_version')
                or RuntimeProvisioner.extract_base_version(pdata.get('version'), default=None)
                or pdata.get('version')
            )
            self.active_profile_loader = self.get_active_profile_loader(pdata)
            self.action_bar.pack_name.setText(pdata['name'])
            playtime = pdata.get("playtime", 0)
            hours = playtime // 3600
            mins = (playtime % 3600) // 60
            if playtime > 0:
                pt_str = tx(f" • Playtime: {hours}h {mins}m", f" • Oynama: {hours}s {mins}dk")
            else:
                pt_str = ""
            self.action_bar.pack_size.setText(f"{pdata['version']} | {pdata['ram']} MB{pt_str}")
            if hasattr(self.action_bar, 'set_profile_badges'):
                self.action_bar.set_profile_badges(pdata['version'], self.active_profile_loader, pdata.get('ram', 4096))

            # Update Hero Showcase Card
            if hasattr(self, 'hero_title'):
                title, subtitle = split_profile_title(pdata['name'])
                self.hero_title.set_full_text(title)
                self.hero_title.setToolTip(pdata['name'])
                self.hero_subtitle.set_full_text(subtitle)
                self.hero_subtitle.setVisible(bool(subtitle))
                if hasattr(self, 'hero_icon_lbl'):
                    disp_icon = pdata.get('icon') or '🎮'
                    self.hero_icon_lbl.setText(disp_icon)
                disp_v = str(pdata['version']).replace("fabric-loader-", "fabric-")
                self.hero_badge_ver.setText(f"v {disp_v}")
                self.hero_badge_loader.setText(self.active_profile_loader.capitalize() if self.active_profile_loader else "Vanilla")
                self.hero_badge_ram.setText(f"{pdata.get('ram', 4096)} MB")
                if playtime > 0:
                    self.hero_badge_play.setText(tx(f"{hours}h {mins}m", f"{hours}s {mins}dk"))
                else:
                    self.hero_badge_play.setText(tx("0h", "0s"))

            self._update_hero_card_banner(pdata)

            if hasattr(self, 'hero_edit_btn'):
                self.hero_edit_btn.setEnabled(True)
                self.hero_shortcut_btn.setEnabled(True)
                self.hero_open_folder.setEnabled(True)

            self.statusBar().showMessage(
                tx(f"Active Profile: {pdata['name']} ({pdata['version']})", f"Aktif Profil: {pdata['name']} ({pdata['version']})")
            )

            # Mod yöneticisini yükle ve göster
            mods_dir = os.path.join(pdata["path"], "mods")
            self.installed_mods_panel.load_mods(mods_dir, pdata, pid, self)
            self.installed_mods_panel.setVisible(True)

            if hasattr(self, "profile_list"):
                curr_row = self.profile_list.currentRow()
                last_row = getattr(self, "_last_selected_profile_row", -1)
                if last_row != curr_row:
                    if 0 <= last_row < self.profile_list.count():
                        old_w = self.profile_list.itemWidget(self.profile_list.item(last_row))
                        if old_w and hasattr(old_w, "set_selected"):
                            old_w.set_selected(False)
                    if 0 <= curr_row < self.profile_list.count():
                        new_w = self.profile_list.itemWidget(self.profile_list.item(curr_row))
                        if new_w and hasattr(new_w, "set_selected"):
                            new_w.set_selected(True)
                    self._last_selected_profile_row = curr_row
        else:
            no_prof_txt = tx("No Profile Selected", "Profil Seçilmedi")
            self.active_profile_version = None
            self.active_profile_loader = None
            self.action_bar.pack_name.setText(no_prof_txt)
            self.action_bar.pack_size.setText("")
            if hasattr(self.action_bar, 'set_profile_badges'):
                self.action_bar.set_profile_badges("", "", "")
            if hasattr(self, 'hero_title'):
                self.hero_title.set_full_text(no_prof_txt)
                self.hero_subtitle.setVisible(False)
                if hasattr(self, 'hero_icon_lbl'):
                    self.hero_icon_lbl.setText("")
                self.hero_badge_ver.setText("v --")
                self.hero_badge_loader.setText("Vanilla")
                self.hero_badge_ram.setText("-- MB")
                self.hero_badge_play.setText(tx("0h", "0s"))

            self._update_hero_card_banner(None)

            if hasattr(self, 'hero_edit_btn'):
                self.hero_edit_btn.setEnabled(False)
                self.hero_shortcut_btn.setEnabled(False)
                self.hero_open_folder.setEnabled(False)
            self.statusBar().showMessage(tx("No profile selected", "Profil seçilmedi"))
            self.installed_mods_panel.setVisible(False)

    @staticmethod
    def resolve_dungeons_mods_dir(custom_path=None) -> str:
        """Dynamically resolve Minecraft Dungeons ~mods directory across drive letters and standard install trees."""
        if custom_path and os.path.exists(custom_path):
            return custom_path

        import string
        drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
        candidates = []
        for d in drives:
            candidates.append(os.path.join(d, "XboxGames", "Minecraft Dungeons", "Content", "Dungeons", "Content", "Paks", "~mods"))
            candidates.append(os.path.join(d, "SteamLibrary", "steamapps", "common", "Minecraft Dungeons", "dungeons", "dungeons", "Content", "Paks", "~mods"))
            candidates.append(os.path.join(d, "Program Files (x86)", "Steam", "steamapps", "common", "Minecraft Dungeons", "dungeons", "dungeons", "Content", "Paks", "~mods"))
            candidates.append(os.path.join(d, "Program Files", "Steam", "steamapps", "common", "Minecraft Dungeons", "dungeons", "dungeons", "Content", "Paks", "~mods"))

        for c in candidates:
            if os.path.exists(os.path.dirname(c)):
                return c

        fallback_drive = drives[0] if drives else "C:\\"
        return os.path.join(fallback_drive, "XboxGames", "Minecraft Dungeons", "Content", "Dungeons", "Content", "Paks", "~mods")

    def show_dungeons_mods(self):
        dun_mods_dir = self.resolve_dungeons_mods_dir(getattr(self, "settings", {}).get("dungeons_mods_dir"))
        paks_dir = os.path.dirname(dun_mods_dir) if dun_mods_dir else ""
        if not os.path.exists(paks_dir) and not os.path.exists(dun_mods_dir):
            try:
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            QMessageBox.warning(
                self,
                tx("Error", "Hata"),
                tx("Minecraft Dungeons installation was not found on your system.", "Minecraft Dungeons kurulumu sisteminizde bulunamadı.")
            )
            return

        os.makedirs(dun_mods_dir, exist_ok=True)
        self.switch_tab("home")
        self.installed_mods_panel.load_mods(dun_mods_dir, main_window=self)
        self.installed_mods_panel.setVisible(True)

    def show_profile_context_menu(self, pos):
        item = self.profile_list.itemAt(pos)
        if not item: return
        if self.profile_list.currentItem() != item:
            self.profile_list.setCurrentItem(item)
            self.on_profile_selected()


        menu = QMenu(self)
        menu.setStyleSheet("""

            QMenu {

                background-color: #12121A;

                color: #F8FAFC;

                border: 1px solid rgba(139, 92, 246, 0.45);

                border-radius: 8px;

                padding: 4px;

            }

            QMenu::item {

                padding: 6px 20px;

                border-radius: 4px;

                font-weight: 500;

            }

            QMenu::item:selected {

                background-color: #8B5CF6;

                color: #FFFFFF;

            }

            QMenu::separator {

                height: 1px;

                background: rgba(255, 255, 255, 0.1);

                margin: 4px 8px;

            }

        """)

        play_action = menu.addAction(tx("Play", "Oyna"))
        if getattr(self, "_is_game_running", False) or getattr(self, "_is_launching", False):
            play_action.setEnabled(False)
        folder_action = menu.addAction(tx("Open Profile Folder", "Profil Klasörünü Aç"))
        shortcut_action = menu.addAction(tx("Create Desktop Shortcut", "Masaüstü Kısayolu Oluştur"))
        menu.addSeparator()
        edit_action = menu.addAction(tx("Edit Profile", "Profili Düzenle"))
        del_action = menu.addAction(tx("Delete Profile", "Sil"))

        action = menu.exec(self.profile_list.mapToGlobal(pos))
        if action is not None:
            self.profile_switcher.hide()  # dialogs from these actions would otherwise close with the popup

        if action == play_action:
            self.on_play()
        elif action == folder_action:
            self.open_profile_folder()
        elif action == shortcut_action:
            self.create_profile_shortcut()
        elif action == edit_action:
            self.edit_profile()
        elif action == del_action:
            self.delete_profile()

    def get_selected_profile(self):
        current_item = self.profile_list.currentItem()
        if not current_item: return None, None
        pid = current_item.data(Qt.UserRole)
        return pid, self.profiles.get(pid)

    def _find_installed_engine_version(self, mc_version, loader):
        from runtime_provisioner import DEFAULT_PROVISIONER
        return DEFAULT_PROVISIONER.find_installed_loader_version(mc_version, loader, mc_dir=self.mc_dir)

    def install_engine_for_profile(self, profile_id, mc_version, loader="fabric"):
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        loader = (loader or "fabric").lower().strip()
        mc_version = RuntimeProvisioner.extract_base_version(mc_version, default=mc_version)
        if not RuntimeProvisioner.is_loader_supported_for_version(loader, mc_version):
            loader_disp = "NeoForge" if loader == "neoforge" else loader.capitalize()
            QMessageBox.warning(
                self,
                tx("Incompatible Engine", "Uyumsuz Motor"),
                tx(f"{loader_disp} does not support Minecraft {mc_version}.", f"{loader_disp} motoru Minecraft {mc_version} sürümünü desteklemez. Lütfen uyumlu bir motor seçin.")
            )
            return

        existing = self._find_installed_engine_version(mc_version, loader)
        if existing:
            if profile_id in self.profiles:
                self.profiles[profile_id]["version"] = existing
                self.profiles[profile_id]["loader"] = loader
                self.save_config()
                self.refresh_profile_list()
                item = self._get_profile_item(profile_id)
                if item:
                    self.profile_list.setCurrentItem(item)
                    self.on_profile_selected()
            if hasattr(self, "sound_mgr") and self.sound_mgr:
                self.sound_mgr.play_levelup()
            self.statusBar().showMessage(
                tx(f"{loader.capitalize()} engine ready ({existing})", f"{loader.capitalize()} motoru hazır ({existing})"),
                4000
            )
            return

        loader_title = loader.capitalize() if loader != "neoforge" else "NeoForge"

        progress_dlg = QProgressDialog(
            tx(f"Downloading and installing {loader_title} {mc_version} engine...", f"{loader_title} {mc_version} oyun motoru indiriliyor ve kuruluyor..."),
            tx("Cancel", "İptal"),
            0,
            100,
            self
        )
        progress_dlg.setWindowTitle(tx("Game Engine Installer", "Oyun Motoru Kurulumu"))
        progress_dlg.setWindowModality(Qt.WindowModal)
        progress_dlg.setMinimumDuration(0)
        progress_dlg.setValue(0)

        spec = RuntimeSpec(mc_version=mc_version, loader=loader)
        thread = RuntimeInstallThread(spec, mc_dir=self.mc_dir, lang=lang)
        self._active_threads = [t for t in getattr(self, "_active_threads", []) if t.isRunning()]
        self._active_threads.append(thread)

        thread.progress_val.connect(progress_dlg.setValue)
        thread.progress_update.connect(progress_dlg.setLabelText)
        thread.progress_update.connect(lambda s: self.statusBar().showMessage(s, 3000))
        progress_dlg.canceled.connect(thread.cancel)

        def _on_install_done(success, result):
            progress_dlg.close()
            if getattr(thread, "_is_cancelled", False):
                self.statusBar().showMessage(tx("Cancelled", "Motor indirme işlemi iptal edildi."), 3000)
                return
            if success:
                if hasattr(self, "sound_mgr") and self.sound_mgr:
                    self.sound_mgr.play_levelup()
                if profile_id in self.profiles:
                    self.profiles[profile_id]["version"] = result
                    self.profiles[profile_id]["loader"] = loader
                    self.save_config()
                    self.refresh_profile_list()
                    item = self._get_profile_item(profile_id)
                    if item:
                        self.profile_list.setCurrentItem(item)
                        self.on_profile_selected()
                self.statusBar().showMessage(
                    tx(f"{loader_title} {result} ready!", f"{loader_title} {result} hazır!"),
                    5000
                )
                QMessageBox.information(
                    self,
                    tx("Success", "Başarılı"),
                    f"{tx('Game engine successfully installed and bound to profile!', 'Oyun motoru başarıyla kuruldu ve profile bağlandı!')}\n\n"
                    f"{tx('Version:', 'Sürüm:')} {result}"
                )
            else:
                if hasattr(self, "sound_mgr") and self.sound_mgr:
                    self.sound_mgr.play_error()
                self.statusBar().showMessage(tx("Error", "Motor kurulum hatası"), 4000)
                QMessageBox.warning(
                    self,
                    tx("Installation Warning", "Motor Kurulum Uyarısı"),
                    f"{tx('Failed to install game engine:', 'Oyun motoru kurulurken bir sorun oluştu:')}\n{result}\n\n"
                    f"{tx('Profile has been created. You can retry installing the engine anytime via the \"Install Engine\" button.', 'Profil oluşturuldu. İnternet bağlantınızı kontrol edip sağ paneldeki \"Motor Kur\" butonundan tekrar deneyebilirsiniz.')}"
                )

        thread.task_finished.connect(_on_install_done)
        thread.start()
        progress_dlg.exec()

    def add_profile(self):
        dialog = AddProfileDialog(self)
        if dialog.exec() == QDialog.Accepted:
            data = dialog.get_data()
            if not data['name'] or not data['version']:
                if hasattr(self, 'sound_mgr') and self.sound_mgr:
                    self.sound_mgr.play_error()
                QMessageBox.warning(
                    self,
                    tx("Error", "Hata"),
                    tx("Please fill in all fields.", "Lütfen tüm alanları doldurun.")
                )
                return

            raw_version = data['version']
            loader_type = (data.get('loader') or 'fabric').lower()
            base_mc_version = RuntimeProvisioner.extract_base_version(raw_version, default=raw_version)

            if data.get("imported_path"):
                profile_path = data["imported_path"]
                pack_name = data.get("name") or os.path.basename(profile_path)
            else:
                pack_name, profile_path = self._generate_unique_profile_name(data['name'])
                os.makedirs(profile_path, exist_ok=True)
            profile_id = str(uuid.uuid4())

            new_pdata = {
                "name": pack_name,
                "version": raw_version,
                "loader": loader_type,
                "ram": data['ram'],
                "path": profile_path,
                "icon": "",
                "last_played": int(time.time()),
            }
            if hasattr(self, "profile_session"):
                self.profile_session.create_profile(
                    profile_id,
                    new_pdata,
                    getattr(self, "ms_login", {}),
                    getattr(self, "settings", {}),
                )
            else:
                self.profiles[profile_id] = new_pdata
                self.save_config()
            self.refresh_profile_list()
            item = self._get_profile_item(profile_id)
            if item:
                self.profile_list.setCurrentItem(item)
                self.on_profile_selected()
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_pop()

            # Otomatik motor indirme ve profil ile eşleştirme
            self.install_engine_for_profile(profile_id, base_mc_version, loader_type)

    def delete_profile(self, confirmed=False):
        if hasattr(self, "profile_switcher"):
            self.profile_switcher.hide()
        pid, pdata = self.get_selected_profile()
        if not pid or not pdata: return
        if not confirmed:
            reply = QMessageBox.question(
                self,
                tx('Confirm Delete', 'Emin misiniz?'), 
                tx(f"Are you sure you want to permanently delete profile '{pdata.get('name', 'Profile')}' (including all mods and settings)?", f"'{pdata.get('name', 'Profil')}' profilini tamamen silmek (tüm modlar ve ayarlar dahil) istediğinize emin misiniz?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                return

        profile_path = pdata.get("path", "")
        if profile_path and os.path.exists(profile_path):
            ok, reason = self._get_profile_store().delete_profile_directory(profile_path)
            if not ok:
                if reason == "outside_containment":
                    QMessageBox.warning(self, tx("Security Warning", "Güvenlik Uyarısı"), 
                        tx(f"Profile folder could not be deleted because it is outside the profiles directory:\n{profile_path}", f"Profil klasörü izin verilen profiller dizini dışında olduğu için silinemedi:\n{profile_path}"))
                else:
                    real_target = os.path.realpath(profile_path)
                    QMessageBox.warning(self, tx("Failed to Delete", "Silinemedi"), 
                        tx(f"Profile folder could not be deleted (it may be in use by another program):\n{real_target}\n\n"
                        "Please delete the folder manually and try again.", f"Profil klasörü silinemedi (başka bir program tarafından kullanılıyor olabilir):\n{real_target}\n\n"
                        "Lütfen klasörü manuel olarak silin, ardından tekrar deneyin."))
                return

        # Klasör başarıyla silindi (veya zaten yoktu) -> config'den de kaldır
        if hasattr(self, "profile_session"):
            self.profile_session.delete_profile(
                pid,
                getattr(self, "ms_login", {}),
                getattr(self, "settings", {}),
            )
        else:
            del self.profiles[pid]
            self.save_config()
        if hasattr(self, 'sound_mgr') and self.sound_mgr:
            self.sound_mgr.play_break()
        self.refresh_profile_list()
        if self.profile_list.count() > 0:
            self.profile_list.setCurrentRow(0)
            self.on_profile_selected()
        else:
            self.on_profile_selected()

    def edit_profile(self):
        pid, pdata = self.get_selected_profile()
        if not pid or not pdata:
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_error()
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("Please select a profile to edit.", "Lütfen düzenlemek için bir profil seçin.")
            )
            return

        dialog = EditProfileDialog(
            pdata.get("name", tx("Profile", "Profil")),
            pdata.get("ram", 4096),
            pdata.get("icon", ""),
            pdata.get("banner", ""),
            self
        )
        result = dialog.exec()
        if getattr(dialog, "delete_requested", False):
            self.delete_profile(confirmed=True)
            return

        if result == QDialog.Accepted:
            new_name, new_ram, new_icon, new_banner = dialog.get_data()
            if not new_name:
                if hasattr(self, 'sound_mgr') and self.sound_mgr:
                    self.sound_mgr.play_error()
                QMessageBox.warning(
                    self,
                    tx("Error", "Hata"),
                    tx("Profile name cannot be empty.", "Profil adı boş olamaz.")
                )
                return

            if any(p.get("name") == new_name and p_id != pid for p_id, p in self.profiles.items()):
                if hasattr(self, 'sound_mgr') and self.sound_mgr:
                    self.sound_mgr.play_error()
                QMessageBox.warning(
                    self,
                    tx("Error", "Hata"),
                    tx("Another profile with this name already exists.", "Bu isimde başka bir profil zaten var.")
                )
                return

            if hasattr(self, "profile_session"):
                self.profile_session.update_profile(
                    pid,
                    {"name": new_name, "ram": new_ram, "icon": new_icon, "banner": new_banner},
                    getattr(self, "ms_login", {}),
                    getattr(self, "settings", {}),
                )
            else:
                self.profiles[pid]["name"] = new_name
                self.profiles[pid]["ram"] = new_ram
                self.profiles[pid]["icon"] = new_icon
                self.profiles[pid]["banner"] = new_banner
                self.save_config()
            self.refresh_profile_list()
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_levelup()

            item = self._get_profile_item(pid)
            if item:
                self.profile_list.setCurrentItem(item)
                self.on_profile_selected()

    def install_from_file(self):
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        try:
            from PySide6.QtWidgets import QFileDialog
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                tx("Select Modpack Archive", "Modpack Arşivi Seç"),
                "",
                tx("Modpack Files (*.mrpack *.zip)", "Modpack Dosyaları (*.mrpack *.zip)")
            )
            if not file_path: return

            base_name = os.path.splitext(os.path.basename(file_path))[0]
            pack_name, profile_path = self._generate_unique_profile_name(base_name)
            os.makedirs(profile_path, exist_ok=True)

            self.pending_modpack = (pack_name, profile_path, None, None, None, 4096)

            self.install_modal = VegaInstallModal(pack_name, self)
            self.install_modal.show()

            self.dl_thread = DownloadModpackThread(profile_path, file_path, is_local=True, lang=lang)
            self._active_threads = [t for t in self._active_threads if t.isRunning()]
            self._active_threads.append(self.dl_thread)
            self.install_modal.canceled.connect(self.dl_thread.cancel)
            self.dl_thread.progress_update.connect(self.install_modal.set_status)
            self.dl_thread.progress_val.connect(self.update_progress)
            self.dl_thread.task_finished.connect(self.on_modpack_finished)
            self.dl_thread.start()
        except Exception as e:
            QMessageBox.critical(
                self,
                tx("Error", "Hata"),
                tx(f"install_from_file crashed:\n{str(e)}\n\n{traceback.format_exc()}", f"install_from_file çöktü:\n{str(e)}\n\n{traceback.format_exc()}")
            )

    def update_progress(self, current, total):
        if hasattr(self, "install_modal") and self.install_modal.isVisible():
            self.install_modal.set_progress(current, total)
        elif hasattr(self, "progress_dialog") and self.progress_dialog.isVisible():
            if total == 0:
                self.progress_dialog.setMaximum(0)
                self.progress_dialog.setValue(0)
            else:
                self.progress_dialog.setMaximum(total)
                self.progress_dialog.setValue(current)

    def download_project(self, project):
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        if hasattr(self, 'sound_mgr') and self.sound_mgr:
            self.sound_mgr.play_click()
        ptype = project.get("project_type", "mod")

        if ptype == "modpack":
            selected_ver = project.get("selected_version_obj")
            selected_ram = project.get("selected_ram", 6144)
            proj_id = project.get("project_id")
            version = self.pack_browser.get_active_version()
            loader = self.pack_browser.get_active_loader()
            policy = CompatibilityPolicy(content_type="modpack", game_version=version, loader=loader)

            self.detail_panel.download_btn.setText(tx("Preparing modpack...", "Modpack hazırlanıyor..."))
            self.detail_panel.download_btn.setEnabled(False)

            safe_name = re.sub(r'[^a-zA-Z0-9_\- ]', '', project.get("title", "Modpack")).strip()
            if not safe_name:
                safe_name = "Modpack"

            pack_name, new_path = self._generate_unique_profile_name(safe_name)
            os.makedirs(new_path, exist_ok=True)
            ver_id = selected_ver.get("id") if isinstance(selected_ver, dict) else None
            self.pending_modpack = (pack_name, new_path, proj_id, ver_id, None, selected_ram)

            self.install_modal = VegaInstallModal(pack_name, self)
            self.install_modal.show()

            source = project.get("source", "modrinth")
            cat = DEFAULT_CURSEFORGE_CATALOG if source == "curseforge" else DEFAULT_CATALOG
            self.dl_thread = DownloadModpackThread(
                new_path,
                is_local=False,
                project_id=proj_id,
                policy=policy,
                selected_version_obj=selected_ver,
                catalog=cat,
                lang=lang,
            )
            self._active_threads = [t for t in self._active_threads if t.isRunning()]
            self._active_threads.append(self.dl_thread)
            self.install_modal.canceled.connect(self.dl_thread.cancel)
            self.dl_thread.progress_update.connect(self.install_modal.set_status)
            self.dl_thread.progress_val.connect(self.update_progress)
            self.dl_thread.task_finished.connect(self.on_modpack_finished)
            self.dl_thread.start()
            return

        # MODS & SHADERS (requires active profile)
        pid, pdata = self.get_selected_profile()
        if not pid:
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_error()
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("Please select a profile from the Profiles tab.", "Lütfen Profiller sekmesinden bir profil seçin.")
            )
            return

        source = project.get("source", "modrinth")
        cat = DEFAULT_CURSEFORGE_CATALOG if source == "curseforge" else DEFAULT_CATALOG
        policy = CompatibilityPolicy.for_profile(pdata, ptype)
        dest_dir = os.path.join(pdata["path"], policy.target_subdir)

        # Smart Conflict Detection & Replacement
        from mod_manager import find_existing_mod_files
        title = project.get("title") or ""
        slug = project.get("slug") or ""
        existing_matches = find_existing_mod_files(dest_dir, title)
        if not existing_matches and slug:
            existing_matches = find_existing_mod_files(dest_dir, slug)

        overwrite = False
        if existing_matches:
            old_file = existing_matches[0]
            src_name = "CurseForge" if source == "curseforge" else "Modrinth"
            reply = QMessageBox.question(
                self,
                tx("Conflict Detected", "Çakışma Tespit Edildi"),
                tx(f"'{old_file}' is already installed.\n\nWould you like to replace it with the {src_name} version?", f"'{old_file}' zaten kurulu.\n\n{src_name} sürümüyle değiştirilip güncellensin mi?"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes
            )
            if reply != QMessageBox.Yes:
                return
            overwrite = True
            try:
                os.remove(os.path.join(dest_dir, old_file))
            except Exception:
                pass

        self.detail_panel.download_btn.setText(tx("Downloading...", "İndiriliyor..."))
        self.detail_panel.download_btn.setEnabled(False)
        self.statusBar().showMessage(
            tx(f"Downloading: {project.get('title', '')}...", f"İndiriliyor: {project.get('title', '')}...")
        )

        self.dl_thread = DownloadModThread(
            project_id=project.get("project_id"),
            target_root=pdata["path"],
            policy=policy,
            catalog=cat,
            overwrite=overwrite,
            lang=lang,
        )
        self._active_threads = [t for t in self._active_threads if t.isRunning()]
        self._active_threads.append(self.dl_thread)
        self.dl_thread.task_finished.connect(self.on_download_finished)
        self.dl_thread.start()

    def on_download_finished(self, success, msg):
        self.detail_panel.download_btn.setText(tx("Download to Active Profile", "Aktif Profile İndir"))
        self.detail_panel.download_btn.setEnabled(True)
        last_res = getattr(getattr(self, "dl_thread", None), "last_result", None)
        if last_res and getattr(last_res, "already_exists", False):
            QMessageBox.information(self, tx("Already Installed", "Zaten Mevcut"), msg)
            return
        if success:
            self._active_selected_profile_id = None
            pid, pdata = self.get_selected_profile()
            if pid and pdata and isinstance(pdata, dict) and pdata.get("path") and hasattr(self, "installed_mods_panel"):
                mods_dir = os.path.join(pdata["path"], "mods")
                self.installed_mods_panel._last_dir_mtime = -1
                self.installed_mods_panel.load_mods(mods_dir, pdata, pid, self)
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_levelup()
            self.statusBar().showMessage(tx("Download complete!", "İndirme işlemi tamamlandı!"))
            QMessageBox.information(
                self,
                tx("Success", "Başarılı"),
                tx("Download complete!", "İndirme işlemi tamamlandı!")
            )
        else:
            cur_proj = getattr(self.detail_panel, "current_project", {}) or {}
            web_url = cur_proj.get("website_url")
            if web_url and cur_proj.get("source") == "curseforge":
                reply = QMessageBox.question(
                    self,
                    tx("Manual Download Required", "Manuel İndirme Gerekli"),
                    (
                        tx(f"{msg}\n\nThis mod author has disabled third-party downloads.\n"
                        "Would you like to open CurseForge in your browser to download it?", f"{msg}\n\nBu modun yazarı üçüncü parti indirmeleri devre dışı bırakmış.\n"
                        "Modu tarayıcıda açıp manuel indirmek ister misiniz?")
                    ),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes
                )
                if reply == QMessageBox.Yes:
                    from PySide6.QtGui import QDesktopServices
                    QDesktopServices.openUrl(QUrl(web_url))
                return

            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_error()
            self.statusBar().showMessage(tx(f"Download error: {msg}", f"İndirme hatası: {msg}"))
            QMessageBox.critical(self, tx("Error", "Hata"), msg)

    def on_modpack_finished(self, success, msg, new_version_id):
        try:
            if hasattr(self, "install_modal") and self.install_modal:
                self.install_modal.close()
            if hasattr(self, "progress_dialog") and self.progress_dialog:
                self.progress_dialog.close()

            self.detail_panel.download_btn.setText(tx("Install Modpack as New Profile", "Modpack'i Kur ve Profil Oluştur"))
            self.detail_panel.download_btn.setEnabled(True)
            pending = getattr(self, "pending_modpack", ("Modpack", ""))
            existing_pid = None
            selected_ram = 6144
            if len(pending) >= 6:
                pack_name, pack_path, proj_id, ver_id, existing_pid, selected_ram = pending[:6]
            elif len(pending) == 5:
                pack_name, pack_path, proj_id, ver_id, existing_pid = pending
            elif len(pending) == 4:
                pack_name, pack_path, proj_id, ver_id = pending
            else:
                pack_name, pack_path = pending[:2]
                proj_id, ver_id = None, None

            resolved_vid = getattr(getattr(self, "dl_thread", None), "resolved_version_id", None)
            if resolved_vid:
                ver_id = resolved_vid

            if success:
                if hasattr(self, 'sound_mgr') and self.sound_mgr:
                    self.sound_mgr.play_challenge_complete()

                if existing_pid and existing_pid in self.profiles:
                    profile_id = existing_pid
                    if new_version_id:
                        self.profiles[profile_id]["version"] = new_version_id
                    if proj_id:
                        self.profiles[profile_id]["project_id"] = proj_id
                    if ver_id:
                        self.profiles[profile_id]["version_id"] = ver_id
                    det_loader = self.get_active_profile_loader(self.profiles[profile_id])
                    if det_loader:
                        self.profiles[profile_id]["loader"] = det_loader

                    if hasattr(self, 'available_updates') and profile_id in self.available_updates:
                        del self.available_updates[profile_id]

                    widget = self._get_profile_widget(profile_id)
                    if widget and hasattr(widget, "update_btn"):
                        widget.update_btn.setVisible(False)
                else:
                    profile_id = str(uuid.uuid4())
                    new_prof = {
                        "name": pack_name,
                        "version": new_version_id if new_version_id else "1.20.1",
                        "ram": selected_ram if selected_ram else 4096,
                        "path": pack_path,
                        "icon": "",
                        "last_played": int(time.time()),
                    }
                    if proj_id and ver_id:
                        new_prof["project_id"] = proj_id
                        new_prof["version_id"] = ver_id
                        new_prof["source"] = "modrinth"
                    det_loader = self.get_active_profile_loader(new_prof)
                    if det_loader:
                        new_prof["loader"] = det_loader

                    # Add new profile to the top of profiles dict
                    self.profiles = {profile_id: new_prof, **self.profiles}
                    self.profile_session.set_profiles(self.profiles)  # session saves its own dict reference

                self.save_config()
                self.refresh_profile_list()

                # Select newly created profile
                item = self._get_profile_item(profile_id)
                if item:
                    self.profile_list.setCurrentItem(item)
                    self.on_profile_selected()

                # Switch to home tab so user can play immediately
                if hasattr(self, "nav_bar"):
                    self.nav_bar.on_nav_click("home", play_sound=False)
                else:
                    self.switch_tab("home")

                QMessageBox.information(self, tx("Success", "Başarılı"), msg)
            else:
                if hasattr(self, 'sound_mgr') and self.sound_mgr:
                    self.sound_mgr.play_error()
                if not existing_pid and pack_path and os.path.isdir(pack_path) and not os.listdir(pack_path):
                    shutil.rmtree(pack_path, ignore_errors=True)
                if "iptal" in msg.lower() or "cancel" in msg.lower():
                    self.statusBar().showMessage(msg, 5000)
                else:
                    QMessageBox.critical(self, tx("Installation Error", "Kurulum Hatası"), msg)
        except Exception as e:
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_error()
            QMessageBox.critical(
                self,
                tx("Critical Error", "Kritik Hata"),
                tx(f"on_modpack_finished crashed:\n{str(e)}\n\n{traceback.format_exc()}", f"on_modpack_finished çöktü:\n{str(e)}\n\n{traceback.format_exc()}")
            )

    def update_modpack(self, profile_id, project_id, new_version_id, new_url):
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        pdata = self.profiles.get(profile_id)
        if not pdata:
            return
        policy = CompatibilityPolicy.for_profile(pdata, "modpack_update")
        if not policy.effective_loaders:
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_error()
            QMessageBox.warning(
                self,
                tx("Update Warning", "Güncelleme Uyarısı"),
                tx("Could not detect mod loader engine for this profile.", "Bu profilin mod yükleyici motoru tespit edilemedi.")
            )
            return

        reply = QMessageBox.question(
            self,
            tx('Update', 'Güncelleme'),
            tx("The modpack will be updated. Old mods and config folders will be replaced. Do you want to proceed?", "Modpaketi güncellenecek. Eski mods ve config klasörleri silinecek. Onaylıyor musunuz?"),
            QMessageBox.Yes | QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        if hasattr(self, 'sound_mgr') and self.sound_mgr:
            self.sound_mgr.play_click()

        self.pending_modpack = (pdata["name"], pdata["path"], project_id, new_version_id, profile_id)

        self.install_modal = VegaInstallModal(
            f"{pdata['name']} ({tx('Update', 'Güncelleme')})",
            self
        )
        self.install_modal.show()

        self.dl_thread = DownloadModpackThread(
            pdata["path"],
            new_url,
            is_local=False,
            is_update=True,
            project_id=project_id,
            policy=policy,
            lang=lang,
        )
        self._active_threads = [t for t in self._active_threads if t.isRunning()]
        self._active_threads.append(self.dl_thread)
        self.install_modal.canceled.connect(self.dl_thread.cancel)
        self.dl_thread.progress_update.connect(self.install_modal.set_status)
        self.dl_thread.progress_val.connect(self.update_progress)
        self.dl_thread.task_finished.connect(self.on_modpack_finished)
        self.dl_thread.start()

    def on_update_available(self, profile_id, latest_version_id, url):
        if not hasattr(self, 'available_updates'):
            self.available_updates = {}
        self.available_updates[profile_id] = (latest_version_id, url)

        # Update ProfileWidget
        widget = self._get_profile_widget(profile_id)
        if widget and hasattr(widget, "update_btn"):
            widget.update_btn.setVisible(True)
            widget.new_version_id = latest_version_id
            widget.new_url = url

        # Also try to show it on CardWidget in browsers if visible
        pdata = self.profiles.get(profile_id, {})
        project_id = pdata.get("project_id")
        if project_id:
            for browser in [self.pack_browser, self.mod_browser, self.shader_browser]:
                for card in getattr(browser, 'cards', []):
                    if hasattr(card, "data") and card.data.get("project_id") == project_id:
                        if hasattr(card, "update_btn"):
                            card.update_btn.setVisible(True)
                        card.update_info = (profile_id, latest_version_id, url)

    def on_profile_update_clicked(self, profile_id):
        widget = self._get_profile_widget(profile_id)
        if widget and hasattr(widget, "new_version_id") and hasattr(widget, "new_url"):
            pdata = self.profiles.get(profile_id)
            if pdata:
                self.update_modpack(profile_id, pdata.get("project_id"), widget.new_version_id, widget.new_url)

    def on_browser_update_requested(self, data):
        # We need to find which card emitted it. Since we don't have the widget directly here,
        # we can just use the project_id to find the matching profile and its new version info.
        project_id = data.get("project_id")
        if not project_id: return
        for pid, pdata in self.profiles.items():
            if pdata.get("project_id") == project_id:
                # Find profile widget to get the url and version_id
                widget = self._get_profile_widget(pid)
                if widget and hasattr(widget, "new_version_id") and hasattr(widget, "new_url"):
                    self.update_modpack(pid, project_id, widget.new_version_id, widget.new_url)
                    return
                break

    def start_update_checker(self):
        from mod_manager import UpdateCheckerThread
        self.update_checker = UpdateCheckerThread(self.profiles)
        self.update_checker.update_available.connect(self.on_update_available)
        self._active_threads = [t for t in self._active_threads if t.isRunning()]
        self._active_threads.append(self.update_checker)
        self.update_checker.start()

    def handle_dungeons_download(self, download):
        try:
            from PySide6.QtWebEngineCore import QWebEngineDownloadRequest
        except ImportError:
            class QWebEngineDownloadRequest:  # type: ignore
                DownloadCompleted = 2
                DownloadCancelled = 3
                DownloadInterrupted = 4


        raw_name = (download.suggestedFileName() or "").strip()
        filename = os.path.basename(raw_name)

        if not filename or not filename.lower().endswith((".pak", ".zip")):
            try:
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            QMessageBox.warning(
                self,
                tx("Invalid File", "Geçersiz Dosya"),
                tx("This file is not a Dungeons mod (.pak or .zip)!", "Bu dosya bir Dungeons modu (.pak veya .zip) değil!")
            )
            download.cancel()
            return

        resolver = getattr(type(self), "resolve_dungeons_mods_dir", VegaLauncher.resolve_dungeons_mods_dir)
        custom_dir = getattr(self, "settings", {}).get("dungeons_mods_dir")
        target_dir = resolver(custom_dir)
        if not target_dir or not isinstance(target_dir, str):
            target_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""), "DungeonsMods")

        paks_dir = os.path.dirname(target_dir)
        if not os.path.exists(paks_dir) and not os.path.exists(target_dir):
            try:
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            QMessageBox.warning(
                self,
                tx("Error", "Hata"),
                tx("Minecraft Dungeons installation was not found on your system.", "Minecraft Dungeons kurulumu sisteminizde bulunamadı.")
            )
            download.cancel()
            return

        os.makedirs(target_dir, exist_ok=True)

        dest_path = os.path.join(target_dir, filename)
        download.setDownloadDirectory(target_dir)
        download.setDownloadFileName(filename)

        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass

        # Setup sleek progress overlay
        self.dun_overlay = CustomProgressOverlay(filename, self)
        self.dun_overlay.show()

        def update_dl(received, total):
            if total > 0:
                pct = int((received/total)*100)
                msg = tx(f"Downloading {filename}... %{pct}", f"{filename} indiriliyor... %{pct}")
                self.dun_overlay.update_progress(pct, msg)

        download.downloadProgress.connect(update_dl)

        def on_finished():
            if download.isFinished():
                self.dun_overlay.title_lbl.setText(tx("Processing...", "İşleniyor..."))
                self.dun_overlay.update_progress(100, tx("Extracting and installing...", "Ayıklanıyor ve kuruluyor..."))
                QApplication.processEvents()

                if filename.lower().endswith(".zip"):
                    try:
                        extracted_paks = ContentCatalog.extract_zip_safely(
                            dest_path,
                            target_dir,
                            pattern=lambda fn: fn.lower().endswith('.pak'),
                            flatten=True,
                        )
                        os.remove(dest_path)

                        self.dun_overlay.close()
                        if extracted_paks:
                            try:
                                SoundManager.get_instance().play_levelup()
                            except Exception:
                                pass
                            pak_names = "\n".join(extracted_paks)
                            QMessageBox.information(
                                self,
                                tx("Installation Successful!", "Kurulum Başarılı!"),
                                tx(f"PAK files extracted from ZIP and installed to game!\n\nInstalled Mods:\n{pak_names}", f"ZIP içinden PAK dosyaları başarıyla çıkarıldı ve oyuna kuruldu!\n\nKurulan Modlar:\n{pak_names}")
                            )
                        else:
                            try:
                                SoundManager.get_instance().play_error()
                            except Exception:
                                pass
                            QMessageBox.warning(
                                self,
                                tx("Warning", "Uyarı"),
                                tx(f"No '.pak' mods found inside downloaded ZIP {filename}!", f"İndirilen {filename} ZIP dosyasının içinden hiçbir '.pak' uzantılı mod çıkmadı! Bu dosya Dungeons modu olmayabilir.")
                            )
                    except Exception as e:
                        self.dun_overlay.close()
                        try:
                            SoundManager.get_instance().play_error()
                        except Exception:
                            pass
                        QMessageBox.critical(
                            self,
                            tx("Extraction Error", "Çıkarma Hatası"),
                            tx(f"Error extracting ZIP archive:\n{e}", f"ZIP dosyası çıkartılırken hata oluştu:\n{e}")
                        )
                else:
                    self.dun_overlay.close()
                    try:
                        SoundManager.get_instance().play_levelup()
                    except Exception:
                        pass
                    QMessageBox.information(
                        self,
                        tx("Installation Successful!", "Kurulum Başarılı!"),
                        tx(f"Mod successfully installed!\n\nFile: {filename}", f"Mod başarıyla kuruldu ve aktif edildi!\n\nDosya: {filename}")
                    )
            else:
                self.dun_overlay.close()

        def _on_download_state(state):
            if state == QWebEngineDownloadRequest.DownloadCompleted:
                on_finished()
            elif state in (QWebEngineDownloadRequest.DownloadCancelled, QWebEngineDownloadRequest.DownloadInterrupted):
                if hasattr(self, 'dun_overlay') and self.dun_overlay:
                    self.dun_overlay.close()
                if state == QWebEngineDownloadRequest.DownloadInterrupted:
                    try:
                        SoundManager.get_instance().play_error()
                    except Exception:
                        pass
                    QMessageBox.warning(
                        self,
                        tx("Download Interrupted", "İndirme Kesintiye Uğradı"),
                        tx(f"Download of {filename} failed or was interrupted.", f"{filename} indirmesi kesintiye uğradı veya başarısız oldu.")
                    )

        download.stateChanged.connect(_on_download_state)
        download.accept()

    def closeEvent(self, event):
        proc = getattr(getattr(self, 'tracker_thread', None), 'process', None)
        if getattr(self, "_is_game_running", False) and proc and hasattr(proc, 'poll') and proc.poll() is None:
            ans = QMessageBox.question(
                self,
                tx("Game Running", "Oyun Çalışıyor"),
                tx("Minecraft is currently running. Closing the launcher will forcefully terminate the game and unsaved progress will be lost.\n\n"
                    "Are you sure you want to exit?", "Minecraft şu anda çalışıyor. Başlatıcıyı kapatmak oyunu aniden sonlandıracak ve kaydedilmemiş ilerleme kaybolacaktır.\n\n"
                    "Yine de çıkmak istiyor musunuz?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if ans != QMessageBox.Yes:
                if event is not None and hasattr(event, 'ignore'):
                    event.ignore()
                return

        server_w = getattr(self, 'server_widget', None) or getattr(self, 'server_page', None)
        server_running = bool(server_w and hasattr(server_w, 'is_running') and server_w.is_running())
        if server_running:
            ans = QMessageBox.question(
                self,
                tx("Server Running", "Sunucu Çalışıyor"),
                tx("A Minecraft server is currently running. Closing the launcher will stop the server.\n\n"
                    "Are you sure you want to save and exit?", "Şu anda bir Minecraft sunucusu çalışıyor. Başlatıcıyı kapatmak sunucuyu durduracaktır.\n\n"
                    "Kaydedip çıkmak istediğinize emin misiniz?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if ans != QMessageBox.Yes:
                if event is not None and hasattr(event, 'ignore'):
                    event.ignore()
                return

        self._is_closing = True
        self.hide()
        close_timer = None
        close_effect = None
        if hasattr(self, "sound_mgr") and self.sound_mgr and self.sound_mgr.is_enabled():
            try:
                self.sound_mgr.play_door_close()
                close_effect = getattr(self.sound_mgr, "_effects", {}).get("door_close")
                from PySide6.QtCore import QElapsedTimer
                close_timer = QElapsedTimer()
                close_timer.start()
            except Exception:
                pass
        if hasattr(self, "settings") and isinstance(self.settings, dict):
            try:
                server_w = getattr(self, 'server_widget', None) or getattr(self, 'server_page', None)
                if server_w and hasattr(server_w, 'server_selector'):
                    curr = server_w.server_selector.currentText()
                    if curr:
                        self.settings["last_server"] = curr
                if not self.isMaximized():
                    self.settings["last_width"] = self.width()
                    self.settings["last_height"] = self.height()
                self.save_config()
            except Exception:
                pass
        # 1. Cleanup server widget / page
        server_w = getattr(self, 'server_widget', None) or getattr(self, 'server_page', None)
        if server_w:
            if hasattr(server_w, 'cleanup'):
                try:
                    server_w.cleanup()
                except Exception:
                    pass
            elif hasattr(server_w, 'force_kill_server'):
                try:
                    server_w.force_kill_server()
                except Exception:
                    pass

        # 2. Stop card widget background threads
        try:
            CardWidget.cleanup_all_threads()
        except Exception:
            pass

        # 3. Stop background threads in _active_threads and known attributes
        threads_to_stop = []
        if hasattr(self, '_active_threads') and isinstance(self._active_threads, (list, set)):
            threads_to_stop.extend(list(self._active_threads))
        if hasattr(self, '_api_threads') and isinstance(self._api_threads, (list, set)):
            threads_to_stop.extend(list(self._api_threads))

        dp = getattr(self, 'detail_panel', None)
        if dp:
            threads_to_stop.extend(getattr(dp, 'img_threads', []) + getattr(dp, '_api_threads', []))
        imp = getattr(self, 'installed_mods_panel', None)
        if imp and getattr(imp, '_world_backup_thread', None):
            threads_to_stop.append(imp._world_backup_thread)
        for browser_attr in ['pack_browser', 'mod_browser', 'shader_browser']:
            b = getattr(self, browser_attr, None)
            if b:
                threads_to_stop.extend(getattr(b, '_search_threads', []))

        for attr in ['update_checker', 'tracker_thread', 'vanilla_thread', 'dl_thread']:
            th = getattr(self, attr, None)
            if th and th not in threads_to_stop:
                threads_to_stop.append(th)

        for th in threads_to_stop:
            try:
                if th.isRunning():
                    if hasattr(th, 'cancel'):
                        try:
                            th.cancel()
                        except Exception:
                            pass
                    elif hasattr(th, 'stop'):
                        try:
                            th.stop()
                        except Exception:
                            pass
                    elif hasattr(th, 'terminate_process'):
                        try:
                            th.terminate_process(timeout=4)
                        except Exception:
                            pass
                    elif hasattr(th, 'stop_server'):
                        try:
                            th.stop_server()
                        except Exception:
                            pass
                    th.quit()
                    th.wait(1000)
            except Exception:
                pass

        # 4. Terminate any running tracker subprocess
        if hasattr(self, 'tracker_thread') and self.tracker_thread:
            try:
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    self.tracker_thread.tracking_finished.disconnect(self.on_game_closed)
            except Exception:
                pass
            proc = getattr(self.tracker_thread, 'process', None)
            if proc and hasattr(proc, 'poll') and proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=1)
                except Exception:
                    pass

        if close_effect is not None:
            # Drain audio buffer cleanly so the door closing slam is never cut off
            from PySide6.QtCore import QElapsedTimer
            wait_timer = QElapsedTimer()
            wait_timer.start()
            while wait_timer.elapsed() < 500:
                QApplication.processEvents()
                if not close_effect.isPlaying() and wait_timer.elapsed() > 100:
                    break
                time.sleep(0.01)
        elif close_timer is not None:
            while close_timer.elapsed() < 420:
                QApplication.processEvents()
                time.sleep(0.01)

        if hasattr(self, '_single_instance_server') and self._single_instance_server:
            try:
                self._single_instance_server.close()
                from PySide6.QtNetwork import QLocalServer
                QLocalServer.removeServer("vega_launcher_single_instance_ipc")
            except Exception:
                pass

        # 5. Accept event and call super
        if event is not None:
            if hasattr(event, 'accept'):
                try:
                    event.accept()
                except Exception:
                    pass
            try:
                super().closeEvent(event)
            except Exception:
                pass


def handle_cli_args(window, args):
    """Parses and executes command line arguments (e.g. --launch or --profile)."""
    if not args or not isinstance(args, list):
        return
    for i, arg in enumerate(args):
        if arg in ("--launch", "-l") and i + 1 < len(args):
            if (
                getattr(window, "_is_launching", False) is True
                or getattr(window, "_is_game_running", False) is True
                or getattr(window, "_cli_launch_pending", False) is True
            ):
                return
            target_pid = args[i + 1]
            item = window._get_profile_item(target_pid)
            if item:
                window._cli_launch_pending = True
                window.profile_list.setCurrentItem(item)
                window.on_profile_selected()

                def _trigger_cli_play():
                    window._cli_launch_pending = False
                    window.on_play()

                QTimer.singleShot(600, _trigger_cli_play)
            break
        elif arg in ("--profile", "-p") and i + 1 < len(args):
            target_pid = args[i + 1]
            item = window._get_profile_item(target_pid)
            if item:
                window.profile_list.setCurrentItem(item)
                window.on_profile_selected()
            break


def activate_window(window):
    """Restores from minimized state if needed and brings window to foreground."""
    try:
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = int(window.winId())
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    except Exception:
        pass


def cleanup_single_instance(server_name="vega_launcher_single_instance_ipc"):
    """Removes the local server socket/named pipe."""
    try:
        from PySide6.QtNetwork import QLocalServer
        QLocalServer.removeServer(server_name)
    except Exception:
        pass


def setup_single_instance(window, server_name="vega_launcher_single_instance_ipc"):
    """

    Sets up a QLocalServer to listen for subsequent launcher launches.

    When a second instance starts, it connects, sends arguments, and this server

    activates the existing window and handles forwarded arguments.

    """
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtCore import QObject
    parent = window if isinstance(window, QObject) else None
    server = QLocalServer(parent)
    QLocalServer.removeServer(server_name)
    if not server.listen(server_name):
        return None

    def on_new_connection():
        conn = server.nextPendingConnection()
        if not conn:
            return

        def on_ready():
            try:
                raw_data = conn.readAll().data()
                if raw_data:
                    args = json.loads(raw_data.decode("utf-8"))
                    handle_cli_args(window, args)
            except Exception as e:
                print(f"[SingleInstance] Argument forwarding error: {e}")
            activate_window(window)
            conn.disconnectFromServer()
            conn.deleteLater()

        conn.readyRead.connect(on_ready)
        if conn.bytesAvailable() > 0:
            on_ready()

    server.newConnection.connect(on_new_connection)
    return server


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName('Vega Launcher')
    app.setOrganizationName('Arcturus')

    SINGLE_INSTANCE_MUTEX = "Global\\VegaLauncher_SingleInstance_Mutex"
    SINGLE_INSTANCE_SERVER = "vega_launcher_single_instance_ipc"
    mutex_handle = None

    if os.environ.get("VEGA_ALLOW_MULTIPLE") != "1":
        already_running = False
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            mutex_handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
            if kernel32.GetLastError() in (183, 5):  # ERROR_ALREADY_EXISTS or ERROR_ACCESS_DENIED
                already_running = True
        except Exception:
            already_running = False

        if already_running:
            from PySide6.QtNetwork import QLocalSocket
            import time
            sock = QLocalSocket()
            connected = False
            for _ in range(30):  # Retry for up to 3.0s if primary instance is still initializing
                sock.connectToServer(SINGLE_INSTANCE_SERVER)
                if sock.waitForConnected(100):
                    connected = True
                    break
                time.sleep(0.1)

            if connected:
                payload = json.dumps(sys.argv[1:]).encode("utf-8")
                sock.write(payload)
                sock.waitForBytesWritten(1000)
                sock.disconnectFromServer()
            else:
                try:
                    import ctypes
                    user32 = ctypes.windll.user32
                    hwnd = user32.FindWindowW(None, "Vega Launcher")
                    if hwnd:
                        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                        user32.SetForegroundWindow(hwnd)
                except Exception:
                    pass

            sys.exit(0)

    if getattr(sys, 'frozen', False):
        app_base_dir = os.path.dirname(sys.executable)
    else:
        app_base_dir = os.path.dirname(os.path.abspath(__file__))
    load_custom_fonts(app_base_dir)
    from PySide6.QtGui import QFont
    app.setFont(QFont("Monocraft", 10))
    app.setWindowIcon(QIcon(os.path.join(app_base_dir, 'enderman_icon.ico')))



    window = VegaLauncher()
    window.show()
    window.center_on_screen()

    # CLI arguman kontrolu: Masaustu kisayolundan profile hizli baslatma
    if len(sys.argv) > 1:
        handle_cli_args(window, sys.argv[1:])

    # Tek ornek (Single instance) IPC dinleyicisini baslat
    if os.environ.get("VEGA_ALLOW_MULTIPLE") != "1":
        window._single_instance_server = setup_single_instance(window, SINGLE_INSTANCE_SERVER)
        window._single_instance_mutex = mutex_handle
        app.aboutToQuit.connect(lambda: cleanup_single_instance(SINGLE_INSTANCE_SERVER))

    # GitHub Releases uzerinden guncelleme kontrolu (arka planda, hata olursa sessiz)
    # Gelistirme ortaminda (python main.py) varsayilan olarak kapali; test icin VEGA_UPDATE_DEV=1
    try:
        if getattr(sys, 'frozen', False) or os.environ.get('VEGA_UPDATE_DEV') == '1':
            from app_updater import AppUpdater
            window._app_updater = AppUpdater(window, __version__)
            QTimer.singleShot(3000, window._app_updater.check)
    except Exception as _upd_err:
        print(f"[Updater] Baslatilamadi: {_upd_err}")

    sys.exit(app.exec())
