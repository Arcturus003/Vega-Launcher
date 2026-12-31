import ctypes
import os

from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QProgressDialog, QPushButton, QScrollArea, QSizePolicy, QSlider,
                               QSpinBox, QStackedWidget, QVBoxLayout, QWidget)
from PySide6.QtCore import QBuffer, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

import playit_agent
from auth_window import MicrosoftLoginDialog, SkinUploadThread
from ui_components import safe_open_path
import theme_manager
import i18n
from i18n import tx
from version_info import __version__, __author__


class _AutoHeightStack(QStackedWidget):
    """Sizes to the active page so shorter categories don't leave empty scroll space."""

    def sizeHint(self):
        cur = self.currentWidget()
        return cur.sizeHint() if cur is not None else super().sizeHint()

    def minimumSizeHint(self):
        cur = self.currentWidget()
        return cur.minimumSizeHint() if cur is not None else super().minimumSizeHint()


def _skin_face(skin: QImage) -> QImage:
    """The face with the hat layer, 64x64 like the downloaded faces."""
    face = skin.copy(8, 8, 8, 8).convertToFormat(QImage.Format_ARGB32)
    painter = QPainter(face)
    painter.drawImage(0, 0, skin, 40, 8, 8, 8)
    painter.end()
    return face.scaled(64, 64)


def _format_ram_gb(mb: int) -> str:
    gb = mb / 1024.0
    return f"{int(gb)} GB" if gb.is_integer() else f"{gb:.1f} GB"


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def get_total_ram_gb() -> int | None:
    """Return total physical RAM in integer GB using stdlib only, or None if unavailable."""
    try:
        if os.name == "nt":
            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return None
            total_bytes = int(stat.ullTotalPhys)
        elif hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if pages <= 0 or page_size <= 0:
                return None
            total_bytes = int(pages) * int(page_size)
        else:
            return None
        gb = round(total_bytes / (1024 ** 3))
        return gb if gb > 0 else None
    except Exception:
        return None


def compute_ram_safe_range(total_gb: int | None, selected_mb: int) -> dict | None:
    """Pure calculation of safe RAM range (A=2 GB, B=clamp(total-4, 2, 75% of total)) and bar ratios."""
    if total_gb is None or total_gb <= 0:
        return None
    total = int(total_gb)
    min_gb = 2
    max_gb = max(2, min(total - 4, (total * 3) // 4))
    in_safe = (min_gb * 1024) <= int(selected_mb) <= (max_gb * 1024)
    safe_start = min(1.0, max(0.0, min_gb / total))
    safe_end = min(1.0, max(safe_start, max_gb / total))
    selected_ratio = min(1.0, max(0.0, float(selected_mb) / (total * 1024.0)))
    return {
        "total_gb": total,
        "min_gb": min_gb,
        "max_gb": max_gb,
        "in_safe_range": in_safe,
        "safe_start": safe_start,
        "safe_end": safe_end,
        "selected_ratio": selected_ratio,
    }


class _RamSafeRangeBar(QWidget):
    """6px bar showing 0..total RAM track, green safe zone, and 2px themed marker for selected RAM."""

    def __init__(self, marker_hex: str = "#A855F7", parent=None):
        super().__init__(parent)
        self.setFixedHeight(6)
        self._safe_start = 0.0
        self._safe_end = 0.0
        self._selected_ratio = 0.0
        self._marker_color = QColor(marker_hex)

    def update_state(self, safe_start: float, safe_end: float, selected_ratio: float,
                     marker_hex: str | None = None):
        self._safe_start = safe_start
        self._safe_end = safe_end
        self._selected_ratio = selected_ratio
        if marker_hex:
            self._marker_color = QColor(marker_hex)
        self.update()

    def set_marker_color(self, marker_hex: str):
        self._marker_color = QColor(marker_hex)
        self.update()

    def paintEvent(self, event):
        w = self.width()
        h = self.height()
        if w <= 0 or h <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)

        radius = h / 2.0
        painter.setBrush(QColor("#171A2B"))
        painter.drawRoundedRect(QRectF(0, 0, w, h), radius, radius)

        sx = w * self._safe_start
        sw = w * max(0.0, self._safe_end - self._safe_start)
        if sw <= 0 and self._safe_start > 0:
            sw = 4.0
            sx = max(0.0, min(w - sw, sx - sw / 2.0))
        if sw > 0:
            painter.setBrush(QColor(16, 185, 129, 89))  # rgba(16, 185, 129, 0.35)
            painter.drawRoundedRect(QRectF(sx, 0, sw, h), radius, radius)

        mx = max(0.0, min(float(w - 2), round(w * self._selected_ratio) - 1.0))
        painter.setBrush(self._marker_color)
        painter.drawRect(QRectF(mx, 0, 2.0, h))
        painter.end()


class _ThemeCardPicker(QWidget):
    """5 checkable theme-swatch cards."""

    def __init__(self, on_select, lang="tr", current_key="electric_amethyst", parent=None,
                 on_theme_sync=None, on_lang_refresh=None):
        super().__init__(parent)
        self.setObjectName("ThemeCardPicker")
        self.setStyleSheet("QWidget#ThemeCardPicker { background: transparent; border: none; }")
        self._on_theme_sync = on_theme_sync
        self._on_lang_refresh = on_lang_refresh
        self._keys = []
        self.cards = {}
        self.labels = {}
        self.button_group = QButtonGroup(self)
        self.button_group.setExclusive(True)

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for col in range(3):
            grid.setColumnStretch(col, 1)

        for idx, (key, name) in enumerate(theme_manager.get_theme_names(lang)):
            t_data = theme_manager.get_theme(key)
            primary = t_data["primary"]
            secondary = t_data["secondary"]

            btn = QPushButton(self)
            btn.setObjectName("ThemeCard")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumSize(108, 64)
            btn.setFixedHeight(64)
            btn.setProperty("theme_key", key)
            btn.setToolTip(name)
            btn.setAccessibleName(name)
            btn.setStyleSheet(
                f"QPushButton#ThemeCard {{"
                f" background-color: #111322;"
                f" border: 1px solid rgba(255, 255, 255, 0.08);"
                f" border-radius: 10px;"
                f" padding: 0px;"
                f" font-family: 'Segoe UI', sans-serif;"
                f" font-size: 12px;"
                f" font-weight: 600;"
                f" color: #F1F5F9;"
                f"}}"
                f"QPushButton#ThemeCard:hover, QPushButton#ThemeCard:pressed {{"
                f" background-color: #16192c;"
                f" border: 1px solid rgba(255, 255, 255, 0.08);"
                f" padding: 0px;"
                f"}}"
                f"QPushButton#ThemeCard:checked {{"
                f" background-color: #111322;"
                f" border: 2px solid {primary};"
                f" padding: 0px;"
                f"}}"
                f"QPushButton#ThemeCard:checked:hover, QPushButton#ThemeCard:checked:pressed {{"
                f" background-color: #16192c;"
                f" border: 2px solid {primary};"
                f" padding: 0px;"
                f"}}"
            )

            card_lay = QVBoxLayout(btn)
            card_lay.setContentsMargins(8, 8, 8, 8)
            card_lay.setSpacing(6)
            card_lay.setAlignment(Qt.AlignCenter)

            swatch_row = QHBoxLayout()
            swatch_row.setContentsMargins(0, 0, 0, 0)
            swatch_row.setSpacing(6)
            swatch_row.setAlignment(Qt.AlignCenter)
            for hex_color in (primary, secondary):
                dot = QFrame(btn)
                dot.setObjectName("ThemeSwatch")
                dot.setFixedSize(16, 16)
                dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                dot.setStyleSheet(
                    f"QFrame#ThemeSwatch {{"
                    f" background-color: {hex_color};"
                    f" border: 1px solid rgba(255, 255, 255, 0.20);"
                    f" border-radius: 8px;"
                    f"}}"
                )
                swatch_row.addWidget(dot)

            lbl = QLabel(name, btn)
            lbl.setObjectName("ThemeCardLabel")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            lbl.setStyleSheet(
                "QLabel#ThemeCardLabel {"
                " font-family: 'Segoe UI', sans-serif;"
                " font-size: 12px;"
                " font-weight: 600;"
                " color: #F1F5F9;"
                " background: transparent;"
                " border: none;"
                "}"
            )

            card_lay.addLayout(swatch_row)
            card_lay.addWidget(lbl)

            self.button_group.addButton(btn, idx)
            btn.clicked.connect(lambda checked=False, k=key: on_select(k))

            self._keys.append(key)
            self.cards[key] = btn
            self.labels[key] = lbl
            grid.addWidget(btn, idx // 3, idx % 3)

        self.set_current_key(current_key)

    def set_current_key(self, theme_key):
        btn = self.cards.get(theme_key) or self.cards.get("electric_amethyst")
        if btn is not None and not btn.isChecked():
            prev = self.button_group.blockSignals(True)
            btn.setChecked(True)
            self.button_group.blockSignals(prev)
        if self._on_theme_sync is not None:
            self._on_theme_sync(theme_key)

    def currentData(self):
        btn = self.button_group.checkedButton()
        return btn.property("theme_key") if btn is not None else None

    def refresh_names(self, lang):
        for key, name in theme_manager.get_theme_names(lang):
            self.labels[key].setText(name)
            self.cards[key].setToolTip(name)
            self.cards[key].setAccessibleName(name)
        if self._on_lang_refresh is not None:
            self._on_lang_refresh(lang)


class SettingsPageMixin:
    _SETTINGS_CATEGORIES = [
        ("general", "General & Language", "Genel & Dil"),
        ("java_memory", "Java & Memory", "Java & Bellek"),
        ("accounts", "Accounts", "Hesaplar"),
        ("appearance", "Appearance & Theme", "Görünüm & Tema"),
        ("audio_perf", "Audio & Performance", "Ses & Performans"),
        ("storage_updates", "Storage & Updates", "Depolama & Güncelleme"),
    ]

    _JAVA_CHIP_BASE = (
        "font-family: 'Cascadia Mono', 'Consolas', monospace; "
        "font-size: 11px; font-weight: 600; "
        "padding: 3px 8px; border-radius: 6px; "
        "background-color: #171A2B; "
        "border: 1px solid rgba(255, 255, 255, 0.07);"
    )
    _JAVA_BTN_NEUTRAL = (
        "QPushButton {"
        " background-color: #171A2B;"
        " color: #E2E8F0;"
        " border: 1px solid rgba(255, 255, 255, 0.10);"
        " border-radius: 8px;"
        " padding: 0px 12px;"
        " min-height: 30px; max-height: 30px;"
        " font-family: 'Segoe UI', sans-serif;"
        " font-size: 12px; font-weight: 600;"
        "}"
        "QPushButton:hover {"
        " background-color: #1E2238;"
        " border: 1px solid rgba(255, 255, 255, 0.22);"
        " color: #FFFFFF;"
        "}"
        "QPushButton:pressed { background-color: #121422; }"
    )
    _JAVA_BTN_DOWNLOAD = (
        "QPushButton {"
        " background-color: #171A2B;"
        " color: #22D3EE;"
        " border: 1px solid rgba(6, 182, 212, 0.45);"
        " border-radius: 8px;"
        " padding: 0px 12px;"
        " min-height: 30px; max-height: 30px;"
        " font-family: 'Segoe UI', sans-serif;"
        " font-size: 12px; font-weight: 600;"
        "}"
        "QPushButton:hover {"
        " background-color: #162636;"
        " border: 1px solid #22D3EE;"
        " color: #67E8F9;"
        "}"
        "QPushButton:pressed { background-color: #0F1C28; }"
    )

    def _build_settings_page(self):
        from PySide6.QtWidgets import QLayout
        page = QWidget()
        outer_layout = QHBoxLayout(page)
        outer_layout.setContentsMargins(24, 20, 24, 20)
        outer_layout.setSpacing(28)

        curr_lang = self.settings.get("language", "tr")
        cur_t = self.settings.get("theme", "electric_amethyst")
        t_data_initial = theme_manager.get_theme(cur_t)
        initial_accent = t_data_initial.get("primary_light", "#A855F7")

        # --- Left Category Menu (212px, iconless, text-only, 2px left theme bar on active) ---
        self.settings_cat_nav = QFrame()
        self.settings_cat_nav.setObjectName("SettingsCategoryNav")
        self.settings_cat_nav.setFixedWidth(212)
        nav_layout = QVBoxLayout(self.settings_cat_nav)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(2)

        self.lbl_settings_title = QLabel(tx("Settings", "Ayarlar", curr_lang))
        self.lbl_settings_title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 20px; font-weight: 800; "
            "color: #F1F5F9; background: transparent; border: none; padding: 4px 0px 14px 0px;"
        )
        nav_layout.addWidget(self.lbl_settings_title)

        self._settings_nav_base_qss = """
            QFrame#SettingsCategoryNav {
                background: transparent;
                border: none;
            }
            QPushButton#SettingsCatBtn {
                background: transparent;
                border: none;
                border-left: 2px solid transparent;
                border-radius: 0px;
                padding: 9px 12px;
                text-align: left;
                color: #94A3B8;
                font-family: 'Segoe UI', sans-serif;
                font-size: 14px;
                font-weight: 600;
            }
            QPushButton#SettingsCatBtn:hover {
                background: transparent;
                color: #F1F5F9;
            }
            QPushButton#SettingsCatBtn:checked {
                background: transparent;
                color: #F1F5F9;
                font-weight: 700;
                border-left: 2px solid #A855F7;
            }
        """
        self.settings_cat_nav.setStyleSheet(
            theme_manager.generate_theme_qss(self._settings_nav_base_qss, cur_t)
        )

        self.settings_cat_group = QButtonGroup(page)
        self.settings_cat_group.setExclusive(True)
        self.settings_cat_buttons = []
        for idx, (_key, en_txt, tr_txt) in enumerate(self._SETTINGS_CATEGORIES):
            btn = QPushButton(tx(en_txt, tr_txt, curr_lang).replace("&", "&&"))  # & is a Qt mnemonic marker
            btn.setObjectName("SettingsCatBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            self.settings_cat_group.addButton(btn, idx)
            btn.clicked.connect(lambda checked=False, i=idx: self._select_settings_category(i))
            nav_layout.addWidget(btn)
            self.settings_cat_buttons.append(btn)
        nav_layout.addStretch()
        outer_layout.addWidget(self.settings_cat_nav, 0, Qt.AlignTop)

        # --- Right Scrollable Content Column (max 720px) ---
        self.settings_scroll = QScrollArea()
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setFrameShape(QFrame.NoFrame)
        self.settings_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        right_wrap = QWidget()
        right_wrap.setStyleSheet("background: transparent;")
        right_wrap_lay = QHBoxLayout(right_wrap)
        right_wrap_lay.setContentsMargins(0, 0, 8, 0)
        right_wrap_lay.setSpacing(0)

        self.settings_content_col = QWidget()
        self.settings_content_col.setStyleSheet("background: transparent;")
        self.settings_content_col.setMaximumWidth(720)
        self.settings_content_col.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        content_lay = QVBoxLayout(self.settings_content_col)
        content_lay.setContentsMargins(0, 0, 0, 0)
        content_lay.setSpacing(14)

        self.settings_stack = _AutoHeightStack()
        self.settings_stack.setStyleSheet("background: transparent;")

        card_qss = """
            QFrame#SettingsCard {
                background-color: #111322;
                border: 1px solid rgba(255, 255, 255, 0.07);
                border-radius: 12px;
            }
        """

        input_qss = """
            QComboBox, QSpinBox, QLineEdit {
                background-color: #0D0E18;
                color: #F1F5F9;
                padding: 7px 12px;
                border-radius: 8px;
                border: 1px solid rgba(255, 255, 255, 0.08);
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
            }
            QComboBox:hover, QSpinBox:hover, QLineEdit:focus {
                border: 1px solid #A855F7;
                background-color: #131524;
            }
        """

        btn_qss = """
            QPushButton {
                background-color: #171A2B;
                color: #E2E8F0;
                font-family: 'Segoe UI', sans-serif;
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 10px;
                padding: 7px 14px;
                font-size: 13px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #1E2238;
                border: 1px solid #A855F7;
                color: #FFFFFF;
            }
            QPushButton:pressed {
                background-color: #121422;
            }
            QPushButton#BtnAccLogin, QPushButton#BtnCheckUpdates {
                background-color: #8B5CF6;
                color: #FFFFFF;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 700;
                border-radius: 10px;
                padding: 7px 16px;
                border: 1px solid #A855F7;
            }
            QPushButton#BtnAccLogin:hover, QPushButton#BtnCheckUpdates:hover {
                background-color: #A855F7;
            }
            QPushButton#BtnAccLogin:pressed, QPushButton#BtnCheckUpdates:pressed {
                background-color: #6D28D9;
            }
            QPushButton#BtnAccLogout {
                background-color: #171A2B;
                color: #E2E8F0;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 600;
                border-radius: 10px;
                padding: 7px 16px;
                border: 1px solid rgba(255, 255, 255, 0.10);
            }
            QPushButton#BtnAccLogout:hover {
                background-color: rgba(239, 68, 68, 0.14);
                border: 1px solid #EF4444;
                color: #FCA5A5;
            }
            QPushButton#BtnAccLogout:pressed {
                background-color: #121422;
            }
        """
        chk_icon = os.path.join(self.base_dir, "assets", "check.png").replace("\\", "/")
        chk_qss = f"""
            QCheckBox {{
                color: #F1F5F9;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 600;
                spacing: 8px;
                background: transparent;
            }}
            QCheckBox:hover {{
                color: #FFFFFF;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border-radius: 5px;
                border: 1px solid rgba(255, 255, 255, 0.22);
                background: #0D0E18;
            }}
            QCheckBox::indicator:hover {{
                border: 1px solid #A855F7;
                background: rgba(139, 92, 246, 0.14);
            }}
            QCheckBox::indicator:checked {{
                background: #8B5CF6;
                border: 1px solid #A855F7;
                image: url("{chk_icon}");
            }}
            QCheckBox::indicator:checked:hover {{
                background: #A855F7;
                border: 1px solid #C084FC;
            }}
        """

        self._settings_card_base_qss = card_qss + input_qss + btn_qss + chk_qss

        def _make_settings_card(title_text):
            card = QFrame()
            card.setObjectName("SettingsCard")
            theme_key = getattr(self, "settings", {}).get("theme", "electric_amethyst")
            card_themed_qss = theme_manager.generate_theme_qss(self._settings_card_base_qss, theme_key)
            card.setStyleSheet(card_themed_qss)
            lay = QVBoxLayout(card)
            lay.setContentsMargins(18, 16, 18, 16)
            lay.setSpacing(12)
            hdr = QLabel(title_text)
            hdr.setObjectName("SettingsCardHeader")
            hdr.setStyleSheet(
                "font-family: 'Segoe UI', sans-serif; font-size: 15px; font-weight: 800; "
                "color: #F1F5F9; background: transparent; border: none;"
            )
            lay.addWidget(hdr)
            return card, lay, hdr

        def _make_cat_page():
            w = QWidget()
            w.setStyleSheet("background: transparent;")
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(14)
            return w, lay

        label_style = (
            "color: #94A3B8; font-family: 'Segoe UI', sans-serif; font-size: 12px; "
            "font-weight: 600; background: transparent; border: none;"
        )
        mono_input_style = (
            "font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 12px;"
        )

        def _add_field(parent_layout, label_widget, control_or_layout):
            box = QVBoxLayout()
            box.setSpacing(5)
            box.setContentsMargins(0, 0, 0, 0)
            if label_widget is not None:
                label_widget.setStyleSheet(label_style)
                box.addWidget(label_widget)
            if isinstance(control_or_layout, QLayout):
                box.addLayout(control_or_layout)
            elif control_or_layout is not None:
                box.addWidget(control_or_layout)
            parent_layout.addLayout(box)

        # =====================================================================
        # CATEGORY 0: Genel & Dil
        # =====================================================================
        page_gen, page_gen_lay = _make_cat_page()
        card_gen, lay_gen, self.lbl_card_gen_hdr = _make_settings_card(
            tx("General, Language & Window", "Genel, Dil & Pencere", curr_lang)
        )

        self.lbl_lang_field = QLabel("Arayüz Dili / Language:")
        self.combo_lang = QComboBox()
        self.combo_lang.addItem("Türkçe (TR)", "tr")
        self.combo_lang.addItem("English (EN)", "en")
        idx_lang = self.combo_lang.findData(self.settings.get("language", "tr"))
        if idx_lang >= 0:
            self.combo_lang.setCurrentIndex(idx_lang)
        self.combo_lang.currentIndexChanged.connect(self._on_settings_changed)
        _add_field(lay_gen, self.lbl_lang_field, self.combo_lang)

        self.lbl_winsize_field = QLabel("Açılış & Pencere Boyutu:")
        self.combo_winsize = QComboBox()
        self.combo_winsize.addItem("Otomatik (Ekrana Göre)", "auto")
        self.combo_winsize.addItem("Kompakt (1280 x 720)", "1280x720")
        self.combo_winsize.addItem("Yarı Ekran / Orta (1350 x 755)", "1350x755")
        self.combo_winsize.addItem("Geniş (1440 x 810)", "1440x810")
        self.combo_winsize.addItem("Tam Ekran (Maksimize)", "maximized")
        self.combo_winsize.addItem("Son Boyutu Hatırla", "remember")
        idx_ws = self.combo_winsize.findData(self.settings.get("window_size", "auto"))
        if idx_ws >= 0:
            self.combo_winsize.setCurrentIndex(idx_ws)
        self.combo_winsize.currentIndexChanged.connect(self._on_winsize_changed)
        _add_field(lay_gen, self.lbl_winsize_field, self.combo_winsize)

        self.lbl_onlaunch_field = QLabel("Oyun Başladığında Başlatıcı:")
        self.combo_onlaunch = QComboBox()
        self.combo_onlaunch.addItem("Simge Durumuna Küçült", "minimize")
        self.combo_onlaunch.addItem("Açık Tut", "keep")
        self.combo_onlaunch.addItem("Tamamen Gizle (Oyun Kapanınca Aç)", "hide")
        idx_ol = self.combo_onlaunch.findData(self.settings.get("on_launch", "minimize"))
        if idx_ol >= 0:
            self.combo_onlaunch.setCurrentIndex(idx_ol)
        self.combo_onlaunch.currentIndexChanged.connect(self._on_settings_changed)
        _add_field(lay_gen, self.lbl_onlaunch_field, self.combo_onlaunch)

        page_gen_lay.addWidget(card_gen)
        self.settings_stack.addWidget(page_gen)

        # =====================================================================
        # CATEGORY 1: Java & Bellek
        # =====================================================================
        page_java, page_java_lay = _make_cat_page()

        # Card 1: Java Runtimes + Custom Java Path
        card_java, lay_java, self.lbl_card_java_hdr = _make_settings_card(
            tx("Java Runtimes", "Java çalışma zamanları", curr_lang)
        )
        lay_java.setSpacing(10)

        self.lbl_temurin_field = QLabel(
            tx(
                "Each profile automatically picks the matching Java version.",
                "Her profil, sürümüne uyan Java'yı otomatik seçer.",
                curr_lang,
            )
        )
        self.lbl_temurin_field.setStyleSheet(
            "color: #94A3B8; font-family: 'Segoe UI', sans-serif; font-size: 12px; "
            "background: transparent; border: none;"
        )
        lay_java.addWidget(self.lbl_temurin_field)

        self.temurin_container = QFrame()
        self.temurin_container.setObjectName("TemurinContainer")
        self.temurin_container.setStyleSheet(
            "QFrame#TemurinContainer { background: transparent; border: none; }"
        )
        lay_tem = QVBoxLayout(self.temurin_container)
        lay_tem.setContentsMargins(0, 0, 0, 0)
        lay_tem.setSpacing(0)

        self._temurin_rows = {}
        for major, label_txt, sub_tr, sub_en in [
            (8, "Java 8", "1.16 ve öncesi", "1.16 & earlier"),
            (17, "Java 17", "1.17 – 1.20.4", "1.17 – 1.20.4"),
            (21, "Java 21", "1.20.5 – 1.21.x", "1.20.5 – 1.21.x"),
            (25, "Java 25", "26.1 ve sonrası", "26.1 & later"),
        ]:
            row_frame = QFrame()
            row_frame.setObjectName("JavaRuntimeRow")
            row_frame.setStyleSheet(
                "QFrame#JavaRuntimeRow { background: transparent; border: none; "
                "border-top: 1px solid rgba(255, 255, 255, 0.05); }"
            )
            r_lay = QHBoxLayout(row_frame)
            r_lay.setContentsMargins(0, 8, 0, 8)
            r_lay.setSpacing(12)

            lbl_title = QLabel(label_txt)
            lbl_title.setFixedWidth(70)
            lbl_title.setStyleSheet(
                "font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 13px; "
                "font-weight: 600; color: #F1F5F9; background: transparent; border: none;"
            )

            lbl_sub = QLabel(tx(sub_en, sub_tr, curr_lang))
            lbl_sub.setStyleSheet(
                "font-family: 'Segoe UI', sans-serif; font-size: 13px; color: #94A3B8; "
                "background: transparent; border: none;"
            )

            lbl_status = QLabel(tx("Checking...", "Kontrol...", curr_lang))
            lbl_status.setStyleSheet(self._JAVA_CHIP_BASE + " color: #94A3B8;")

            btn_dl = QPushButton(tx("Download", "İndir", curr_lang))
            btn_dl.setCursor(Qt.PointingHandCursor)
            btn_dl.setStyleSheet(self._JAVA_BTN_NEUTRAL)
            btn_dl.clicked.connect(lambda checked=False, m=major: self._install_temurin_manual(m))

            r_lay.addWidget(lbl_title, 0)
            r_lay.addWidget(lbl_sub, 1)
            r_lay.addWidget(lbl_status, 0)
            r_lay.addWidget(btn_dl, 0)
            lay_tem.addWidget(row_frame)

            self._temurin_rows[major] = {
                "title": lbl_title,
                "sub": lbl_sub,
                "status": lbl_status,
                "btn": btn_dl,
                "sub_txt": sub_tr,
                "sub_en": sub_en,
                "label_txt": label_txt,
            }

        lay_java.addWidget(self.temurin_container)

        self.lbl_java_field = QLabel("Özel Java Yolu (Boş = Otomatik):")
        java_row = QHBoxLayout()
        java_row.setSpacing(8)
        self.line_java_path = QLineEdit(self.settings.get("java_path", ""))
        self.line_java_path.setPlaceholderText("Otomatik (Varsayılan Java)")
        self.line_java_path.setStyleSheet(mono_input_style)
        self.line_java_path.textChanged.connect(self._on_settings_changed)
        self.btn_browse_java = QPushButton("Gözat...")
        self.btn_browse_java.setCursor(Qt.PointingHandCursor)
        self.btn_browse_java.clicked.connect(lambda checked=False: self._browse_java_path())
        self.btn_reset_java = QPushButton("Sıfırla")
        self.btn_reset_java.setCursor(Qt.PointingHandCursor)
        self.btn_reset_java.clicked.connect(lambda checked=False: self.line_java_path.clear())
        java_row.addWidget(self.line_java_path, 1)
        java_row.addWidget(self.btn_browse_java)
        java_row.addWidget(self.btn_reset_java)
        _add_field(lay_java, self.lbl_java_field, java_row)

        # Card 2: Memory & JVM Arguments
        card_perf, lay_perf, self.lbl_card_perf_hdr = _make_settings_card(
            tx("Memory", "Bellek", curr_lang)
        )
        ram_initial = int(self.settings.get("default_ram", 4096) or 4096)
        self.lbl_ram_gb_val = QLabel(_format_ram_gb(ram_initial))
        self.lbl_ram_gb_val.setStyleSheet(
            f"font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 18px; "
            f"font-weight: 600; color: {initial_accent}; background: transparent; border: none;"
        )
        # Place Memory title and GB readout on the same header baseline
        lay_perf.removeWidget(self.lbl_card_perf_hdr)
        mem_hdr_row = QHBoxLayout()
        mem_hdr_row.setContentsMargins(0, 0, 0, 0)
        mem_hdr_row.addWidget(self.lbl_card_perf_hdr)
        mem_hdr_row.addStretch()
        mem_hdr_row.addWidget(self.lbl_ram_gb_val)
        lay_perf.addLayout(mem_hdr_row)

        self.lbl_defram_field = QLabel("Varsayılan RAM Miktarı (MB):")
        ram_row = QHBoxLayout()
        ram_row.setSpacing(8)
        self.spin_default_ram = QSpinBox()
        self.spin_default_ram.setRange(1024, 32768)
        self.spin_default_ram.setSingleStep(512)
        self.spin_default_ram.setValue(ram_initial)
        self.spin_default_ram.valueChanged.connect(self._on_ram_value_changed)
        self.btn_apply_ram_all = QPushButton("Tüm Profillere Uygula")
        self.btn_apply_ram_all.setCursor(Qt.PointingHandCursor)
        self.btn_apply_ram_all.clicked.connect(lambda checked=False: self._apply_ram_to_all_profiles())
        ram_row.addWidget(self.spin_default_ram, 1)
        ram_row.addWidget(self.btn_apply_ram_all)
        _add_field(lay_perf, self.lbl_defram_field, ram_row)

        self._total_ram_gb = get_total_ram_gb()
        self.ram_safe_container = QWidget()
        self.ram_safe_container.setStyleSheet("background: transparent; border: none;")
        ram_safe_lay = QVBoxLayout(self.ram_safe_container)
        ram_safe_lay.setContentsMargins(0, 0, 0, 0)
        ram_safe_lay.setSpacing(6)
        self.lbl_ram_safe_range = QLabel("")
        self.lbl_ram_safe_range.setStyleSheet(
            "color: #94A3B8; font-family: 'Segoe UI', sans-serif; font-size: 12px; "
            "background: transparent; border: none;"
        )
        self.ram_safe_bar = _RamSafeRangeBar(marker_hex=initial_accent, parent=self.ram_safe_container)
        ram_safe_lay.addWidget(self.lbl_ram_safe_range)
        ram_safe_lay.addWidget(self.ram_safe_bar)
        lay_perf.addWidget(self.ram_safe_container)
        self._update_ram_safe_indicator(ram_initial, curr_lang)

        self.lbl_jvm_field = QLabel("Ek JVM Argümanları:")
        self.line_jvm_args = QLineEdit(self.settings.get("jvm_args", ""))
        self.line_jvm_args.setPlaceholderText("Örn: -XX:+UseG1GC -Dsun.rmi.dgc.server.gcInterval=2147483646")
        self.line_jvm_args.setStyleSheet(mono_input_style)
        self.line_jvm_args.textChanged.connect(self._on_settings_changed)
        _add_field(lay_perf, self.lbl_jvm_field, self.line_jvm_args)

        page_java_lay.addWidget(card_java)
        page_java_lay.addWidget(card_perf)
        self.settings_stack.addWidget(page_java)

        # =====================================================================
        # CATEGORY 2: Hesaplar
        # =====================================================================
        page_acc, page_acc_lay = _make_cat_page()
        card_acc, lay_acc, self.lbl_card_acc_hdr = _make_settings_card(
            tx("Microsoft Account", "Microsoft Hesabı", curr_lang)
        )

        self.lbl_acc_status = QLabel("")
        self.lbl_acc_status.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: 700; "
            "color: #F1F5F9; background: transparent; border: none;"
        )
        lay_acc.addWidget(self.lbl_acc_status)

        acc_btn_row = QHBoxLayout()
        acc_btn_row.setSpacing(8)
        self.btn_acc_login = QPushButton("Giriş Yap / Hesap Değiştir")
        self.btn_acc_login.setObjectName("BtnAccLogin")
        self.btn_acc_login.setCursor(Qt.PointingHandCursor)
        self.btn_acc_login.clicked.connect(lambda checked=False: self._settings_login_microsoft())

        self.btn_acc_skin = QPushButton("Skin Değiştir...")
        self.btn_acc_skin.setCursor(Qt.PointingHandCursor)
        self.btn_acc_skin.clicked.connect(lambda checked=False: self._change_skin())

        self.btn_acc_logout = QPushButton("Oturumu Kapat")
        self.btn_acc_logout.setObjectName("BtnAccLogout")
        self.btn_acc_logout.setCursor(Qt.PointingHandCursor)
        self.btn_acc_logout.clicked.connect(lambda checked=False: self._settings_logout_microsoft())
        acc_btn_row.addWidget(self.btn_acc_login, 1)
        acc_btn_row.addWidget(self.btn_acc_skin)
        acc_btn_row.addWidget(self.btn_acc_logout)
        _add_field(lay_acc, None, acc_btn_row)

        page_acc_lay.addWidget(card_acc)
        self.settings_stack.addWidget(page_acc)

        # =====================================================================
        # CATEGORY 3: Görünüm & Tema
        # =====================================================================
        page_app, page_app_lay = _make_cat_page()

        # Card 1: Theme Picker + Background Image
        card_theme, lay_theme, self.lbl_card_theme_hdr = _make_settings_card(
            tx("Theme & Background", "Tema & Arka Plan", curr_lang)
        )

        self.lbl_theme_field = QLabel("Arayüz Teması / Vurgu:")
        self.combo_theme = _ThemeCardPicker(
            on_select=self._on_theme_changed,
            lang=curr_lang,
            current_key=cur_t,
            parent=card_theme,
            on_theme_sync=self._apply_settings_nav_theme,
            on_lang_refresh=self._refresh_settings_language,
        )
        self.theme_cards = self.combo_theme.cards
        self.theme_button_group = self.combo_theme.button_group
        _add_field(lay_theme, self.lbl_theme_field, self.combo_theme)

        self.lbl_bg_field = QLabel("Özel Arka Plan Görseli:")
        bg_row = QHBoxLayout()
        bg_row.setSpacing(8)
        self.btn_choose_bg = QPushButton("Arka Plan Seç...")
        self.btn_choose_bg.setCursor(Qt.PointingHandCursor)
        self.btn_choose_bg.clicked.connect(lambda checked=False: self._choose_custom_bg())
        self.btn_reset_bg = QPushButton("Varsayılan Arka Plan")
        self.btn_reset_bg.setCursor(Qt.PointingHandCursor)
        self.btn_reset_bg.clicked.connect(lambda checked=False: self._reset_custom_bg())
        bg_row.addWidget(self.btn_choose_bg)
        bg_row.addWidget(self.btn_reset_bg)
        bg_row.addStretch()
        _add_field(lay_theme, self.lbl_bg_field, bg_row)

        # Card 2: Ambient Particles
        card_part, lay_part, self.lbl_card_particles_hdr = _make_settings_card(
            tx("Ambient Particles", "Ortam Parçacıkları", curr_lang)
        )

        self.check_particles = QCheckBox("Ortam Parçacıkları (Akıllı Performans Modu)")
        self.check_particles.blockSignals(True)
        self.check_particles.setChecked(bool(self.settings.get("particles_enabled", True)))
        self.check_particles.blockSignals(False)
        self.check_particles.toggled.connect(self._on_particles_toggled)
        lay_part.addWidget(self.check_particles)

        part_row = QHBoxLayout()
        part_row.setSpacing(8)
        self.lbl_particle_preset = QLabel("Parçacık Efekti:")
        self.lbl_particle_preset.setStyleSheet(label_style)
        self.combo_particle_preset = QComboBox()
        presets_list = [
            ("portal", "Nether & Ender Portal (Varsayılan)", "Nether & Ender Portal (Default)"),
            ("runes", "Büyü Masası Rünleri (SGA)", "Enchanting Runes (SGA)"),
            ("stars", "End Çubuğu Yıldızları", "End Rod Stars"),
            ("souls", "Ruhlar & Sculk", "Souls & Sculk"),
            ("sparkles", "Kıvılcımlar & Alevler", "Sparkles & Flames"),
            ("all", "Karışık (Tümü)", "Mixed (All)"),
        ]
        for k, tr_t, en_t in presets_list:
            self.combo_particle_preset.addItem(en_t if curr_lang == "en" else tr_t, k)
        cur_preset = self.settings.get("particle_preset", "portal")
        idx_p = self.combo_particle_preset.findData(cur_preset)
        if idx_p >= 0:
            self.combo_particle_preset.setCurrentIndex(idx_p)
        self.combo_particle_preset.currentIndexChanged.connect(self._on_particle_preset_changed)
        part_row.addWidget(self.lbl_particle_preset)
        part_row.addWidget(self.combo_particle_preset, 1)
        _add_field(lay_part, None, part_row)

        part_opacity_row = QHBoxLayout()
        part_opacity_row.setSpacing(8)
        self.lbl_particle_opacity = QLabel(tx("Opacity Level:", "Saydamlık Düzeyi:", curr_lang))
        self.lbl_particle_opacity.setStyleSheet(label_style)
        self.slider_particle_opacity = QSlider(Qt.Horizontal)
        self.slider_particle_opacity.setRange(5, 100)
        self.slider_particle_opacity.setValue(int(self.settings.get("particle_opacity", 50)))
        self.slider_particle_opacity.setStyleSheet(self._get_slider_qss(cur_t))
        self.lbl_part_opacity_val = QLabel(f"%{self.slider_particle_opacity.value()}")
        self.lbl_part_opacity_val.setStyleSheet(
            f"color: {initial_accent}; font-weight: 700; font-size: 12px; min-width: 38px; "
            "background: transparent; border: none;"
        )
        self.slider_particle_opacity.valueChanged.connect(self._on_particle_opacity_changed)
        part_opacity_row.addWidget(self.lbl_particle_opacity)
        part_opacity_row.addWidget(self.slider_particle_opacity, 1)
        part_opacity_row.addWidget(self.lbl_part_opacity_val)
        _add_field(lay_part, None, part_opacity_row)

        page_app_lay.addWidget(card_theme)
        page_app_lay.addWidget(card_part)
        self.settings_stack.addWidget(page_app)

        # =====================================================================
        # CATEGORY 4: Ses & Performans
        # =====================================================================
        page_snd, page_snd_lay = _make_cat_page()
        card_snd, lay_snd, self.lbl_card_sound_hdr = _make_settings_card(
            tx("Sound Effects", "Ses Efektleri", curr_lang)
        )

        self.check_sounds = QCheckBox("UI && Bildirim Ses Efektleri")
        self.check_sounds.blockSignals(True)
        self.check_sounds.setChecked(bool(self.settings.get("sound_enabled", True)))
        self.check_sounds.blockSignals(False)
        self.check_sounds.toggled.connect(self._on_sounds_toggled)
        lay_snd.addWidget(self.check_sounds)

        vol_row = QHBoxLayout()
        vol_row.setSpacing(8)
        self.lbl_volume_field = QLabel("Ses Düzeyi:")
        self.lbl_volume_field.setStyleSheet(label_style)
        self.slider_volume = QSlider(Qt.Horizontal)
        self.slider_volume.setRange(0, 100)
        self.slider_volume.setValue(int(self.settings.get("sound_volume", 70)))
        self.slider_volume.setStyleSheet(self._get_slider_qss(cur_t))
        self.lbl_vol_val = QLabel(f"%{self.slider_volume.value()}")
        self.lbl_vol_val.setStyleSheet(
            f"color: {initial_accent}; font-weight: 700; font-size: 12px; min-width: 38px; "
            "background: transparent; border: none;"
        )
        self.slider_volume.valueChanged.connect(self._on_volume_changed)

        self.btn_test_sound = QPushButton("Test")
        self.btn_test_sound.setCursor(Qt.PointingHandCursor)
        self.btn_test_sound.setStyleSheet("padding: 5px 12px; font-size: 12px;")
        self.btn_test_sound.clicked.connect(lambda checked=False: self._test_sound())

        vol_row.addWidget(self.lbl_volume_field)
        vol_row.addWidget(self.slider_volume, 1)
        vol_row.addWidget(self.lbl_vol_val)
        vol_row.addWidget(self.btn_test_sound)
        _add_field(lay_snd, None, vol_row)

        page_snd_lay.addWidget(card_snd)
        self.settings_stack.addWidget(page_snd)

        # =====================================================================
        # CATEGORY 5: Depolama & Güncelleme
        # =====================================================================
        page_sys, page_sys_lay = _make_cat_page()

        # Card 1: Folders & Cache
        card_sys, lay_sys, self.lbl_card_sys_hdr = _make_settings_card(
            tx("Storage & Folders", "Depolama & Klasörler", curr_lang)
        )

        folder_grid = QGridLayout()
        folder_grid.setSpacing(8)
        self.btn_f_mc = QPushButton(".minecraft Klasörü")
        self.btn_f_mc.setCursor(Qt.PointingHandCursor)
        self.btn_f_mc.clicked.connect(lambda checked=False: (os.makedirs(self.mc_dir, exist_ok=True), safe_open_path(self.mc_dir)))
        self.btn_f_prof = QPushButton("Profiller Klasörü")
        self.btn_f_prof.setCursor(Qt.PointingHandCursor)
        self.btn_f_prof.clicked.connect(lambda checked=False: (os.makedirs(self.profiles_dir, exist_ok=True), safe_open_path(self.profiles_dir)))
        self.btn_f_srv = QPushButton("Sunucular Klasörü")
        self.btn_f_srv.setCursor(Qt.PointingHandCursor)
        self.btn_f_srv.clicked.connect(lambda checked=False: (os.makedirs(os.path.join(self.data_dir, "servers"), exist_ok=True), safe_open_path(os.path.join(self.data_dir, "servers"))))
        self.btn_clear_cache = QPushButton("Log && Çökme Raporlarını Temizle")
        self.btn_clear_cache.setCursor(Qt.PointingHandCursor)
        self.btn_clear_cache.clicked.connect(lambda checked=False: self._clear_launcher_cache())
        folder_grid.addWidget(self.btn_f_mc, 0, 0)
        folder_grid.addWidget(self.btn_f_prof, 0, 1)
        folder_grid.addWidget(self.btn_f_srv, 1, 0)
        folder_grid.addWidget(self.btn_clear_cache, 1, 1)
        self.btn_playit = QPushButton("Playit Programını && İzinlerini Sil")
        self.btn_playit.setCursor(Qt.PointingHandCursor)
        self.btn_playit.clicked.connect(lambda checked=False: playit_agent.revoke(self, os.path.join(self.data_dir, "playit")))
        folder_grid.addWidget(self.btn_playit, 2, 0, 1, 2)
        lay_sys.addLayout(folder_grid)

        # Card 2: Updates & About
        card_upd, lay_upd, self.lbl_card_update_hdr = _make_settings_card(
            tx("Updates & About", "Güncelleme & Hakkında", curr_lang)
        )
        ver_row = QHBoxLayout()
        ver_row.setSpacing(8)
        self.lbl_version_info = QLabel(f"Vega Launcher v{__version__} — by {__author__}")
        self.lbl_version_info.setStyleSheet(
            "color: #94A3B8; font-family: 'Segoe UI', sans-serif; font-size: 13px; "
            "font-weight: 600; background: transparent; border: none;"
        )
        self.btn_check_updates = QPushButton("Güncellemeleri Kontrol Et")
        self.btn_check_updates.setObjectName("BtnCheckUpdates")
        self.btn_check_updates.setCursor(Qt.PointingHandCursor)
        self.btn_check_updates.clicked.connect(lambda checked=False: self._manual_check_updates())
        ver_row.addWidget(self.lbl_version_info)
        ver_row.addStretch()
        ver_row.addWidget(self.btn_check_updates)
        lay_upd.addLayout(ver_row)

        page_sys_lay.addWidget(card_sys)
        page_sys_lay.addWidget(card_upd)
        self.settings_stack.addWidget(page_sys)

        # Assemble right column
        content_lay.addWidget(self.settings_stack)
        self.lbl_settings_autosave = QLabel(
            tx("Changes are saved automatically.", "Değişiklikler anında kaydedilir.", curr_lang)
        )
        self.lbl_settings_autosave.setStyleSheet(
            "color: #8391A7; font-family: 'Segoe UI', sans-serif; font-size: 12px; "
            "background: transparent; border: none;"
        )
        content_lay.addWidget(self.lbl_settings_autosave)
        content_lay.addStretch(1)

        right_wrap_lay.addWidget(self.settings_content_col, 1)
        right_wrap_lay.addStretch(0)
        self.settings_scroll.setWidget(right_wrap)
        outer_layout.addWidget(self.settings_scroll, 1)

        self._select_settings_category(0)
        self._refresh_account_status_label()
        self._refresh_temurin_ui()
        return page

    def _select_settings_category(self, index: int):
        if not hasattr(self, "settings_stack"):
            return
        if index < 0 or index >= self.settings_stack.count():
            return
        self.settings_stack.setCurrentIndex(index)
        self.settings_stack.updateGeometry()
        if hasattr(self, "settings_cat_buttons") and 0 <= index < len(self.settings_cat_buttons):
            btn = self.settings_cat_buttons[index]
            if not btn.isChecked():
                prev = self.settings_cat_group.blockSignals(True)
                btn.setChecked(True)
                self.settings_cat_group.blockSignals(prev)
        if hasattr(self, "settings_scroll") and self.settings_scroll is not None:
            self.settings_scroll.verticalScrollBar().setValue(0)

    def _apply_settings_nav_theme(self, theme_key: str):
        if hasattr(self, "settings_cat_nav") and hasattr(self, "_settings_nav_base_qss"):
            self.settings_cat_nav.setStyleSheet(
                theme_manager.generate_theme_qss(self._settings_nav_base_qss, theme_key)
            )
        if hasattr(self, "lbl_ram_gb_val"):
            accent = theme_manager.get_theme(theme_key).get("primary_light", "#A855F7")
            self.lbl_ram_gb_val.setStyleSheet(
                f"font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 18px; "
                f"font-weight: 600; color: {accent}; background: transparent; border: none;"
            )
            if hasattr(self, "ram_safe_bar"):
                self.ram_safe_bar.set_marker_color(accent)

    def _refresh_settings_language(self, lang: str):
        if hasattr(self, "lbl_settings_title"):
            self.lbl_settings_title.setText(tx("Settings", "Ayarlar", lang))
        if hasattr(self, "settings_cat_buttons"):
            for btn, (_key, en_txt, tr_txt) in zip(self.settings_cat_buttons, self._SETTINGS_CATEGORIES):
                btn.setText(tx(en_txt, tr_txt, lang).replace("&", "&&"))
        if hasattr(self, "lbl_card_java_hdr"):
            self.lbl_card_java_hdr.setText(tx("Java Runtimes", "Java çalışma zamanları", lang))
        if hasattr(self, "lbl_temurin_field"):
            self.lbl_temurin_field.setText(
                tx(
                    "Each profile automatically picks the matching Java version.",
                    "Her profil, sürümüne uyan Java'yı otomatik seçer.",
                    lang,
                )
            )
        if hasattr(self, "lbl_card_perf_hdr"):
            self.lbl_card_perf_hdr.setText(tx("Memory", "Bellek", lang))
        if hasattr(self, "lbl_card_acc_hdr"):
            self.lbl_card_acc_hdr.setText(tx("Microsoft Account", "Microsoft Hesabı", lang))
        if hasattr(self, "lbl_card_theme_hdr"):
            self.lbl_card_theme_hdr.setText(tx("Theme & Background", "Tema & Arka Plan", lang))
        if hasattr(self, "lbl_card_particles_hdr"):
            self.lbl_card_particles_hdr.setText(tx("Ambient Particles", "Ortam Parçacıkları", lang))
        if hasattr(self, "lbl_card_sound_hdr"):
            self.lbl_card_sound_hdr.setText(tx("Sound Effects", "Ses Efektleri", lang))
        if hasattr(self, "lbl_card_sys_hdr"):
            self.lbl_card_sys_hdr.setText(tx("Storage & Folders", "Depolama & Klasörler", lang))
        if hasattr(self, "lbl_card_update_hdr"):
            self.lbl_card_update_hdr.setText(tx("Updates & About", "Güncelleme & Hakkında", lang))
        if hasattr(self, "lbl_settings_autosave"):
            self.lbl_settings_autosave.setText(
                tx("Changes are saved automatically.", "Değişiklikler anında kaydedilir.", lang)
            )
        if hasattr(self, "_temurin_rows"):
            for info in self._temurin_rows.values():
                if "sub" in info:
                    info["sub"].setText(tx(info["sub_en"], info["sub_txt"], lang))
        if hasattr(self, "spin_default_ram"):
            self._update_ram_safe_indicator(self.spin_default_ram.value(), lang)

    def _update_ram_safe_indicator(self, selected_mb: int, lang: str | None = None):
        if not hasattr(self, "ram_safe_container"):
            return
        info = compute_ram_safe_range(getattr(self, "_total_ram_gb", None), selected_mb)
        if info is None:
            self.ram_safe_container.setVisible(False)
            return
        self.ram_safe_container.setVisible(True)
        total_gb = info["total_gb"]
        min_gb = info["min_gb"]
        max_gb = info["max_gb"]
        base_en = f"System has {total_gb} GB · safe range {min_gb}–{max_gb} GB"
        base_tr = f"Sistemde {total_gb} GB var · güvenli aralık {min_gb}–{max_gb} GB"
        if info["in_safe_range"]:
            self.lbl_ram_safe_range.setText(tx(base_en, base_tr, lang))
            self.lbl_ram_safe_range.setStyleSheet(
                "color: #94A3B8; font-family: 'Segoe UI', sans-serif; font-size: 12px; "
                "background: transparent; border: none;"
            )
        else:
            self.lbl_ram_safe_range.setText(
                tx(f"{base_en} · outside recommended", f"{base_tr} · önerilenin dışında", lang)
            )
            self.lbl_ram_safe_range.setStyleSheet(
                "color: #FBBF24; font-family: 'Segoe UI', sans-serif; font-size: 12px; "
                "background: transparent; border: none;"
            )
        self.ram_safe_bar.update_state(info["safe_start"], info["safe_end"], info["selected_ratio"])

    def _on_ram_value_changed(self, value: int):
        if hasattr(self, "lbl_ram_gb_val"):
            self.lbl_ram_gb_val.setText(_format_ram_gb(value))
        self._update_ram_safe_indicator(value)
        self._on_settings_changed()

    def _refresh_temurin_ui(self):
        """Java durumları `java -version` çalıştırır (her biri ~100 ms); ana thread'i bloklamasın diye arka planda."""
        if not hasattr(self, "_temurin_rows"):
            return
        from java_provisioner import JavaStatusThread
        th = JavaStatusThread(self.mc_dir, self)
        th.statuses_ready.connect(self._apply_temurin_statuses)
        self._active_threads = [t for t in self._active_threads if t.isRunning()]
        self._active_threads.append(th)
        th.start()

    def _apply_temurin_statuses(self, statuses):
        try:
            for major, info in self._temurin_rows.items():
                st = statuses.get(major, {})
                installed = st.get("installed", False)
                is_portable = st.get("is_portable", False)
                ver_str = st.get("version_str") or f"{major}.x"
                lbl_title = info["title"]
                lbl_sub = info.get("sub")
                lbl_status = info["status"]
                btn = info["btn"]

                lbl_title.setText(info["label_txt"])
                if lbl_sub is not None:
                    lbl_sub.setText(tx(info["sub_en"], info["sub_txt"]))
                if installed:
                    lbl_status.setStyleSheet(self._JAVA_CHIP_BASE + " color: #34D399;")
                    lbl_status.setToolTip(ver_str)
                    btn.setStyleSheet(self._JAVA_BTN_NEUTRAL)
                    if is_portable:
                        lbl_status.setText(tx("Installed", "Kurulu"))
                        btn.setText(tx("Reinstall", "Yeniden kur"))
                    else:
                        lbl_status.setText(tx("Installed (System)", "Kurulu (Sistem)"))
                        btn.setText(tx("Install Local", "Dahili kur"))
                else:
                    lbl_status.setText(tx("Missing", "Eksik"))
                    lbl_status.setToolTip("")
                    lbl_status.setStyleSheet(self._JAVA_CHIP_BASE + " color: #FBBF24;")
                    btn.setText(tx("Download", "İndir"))
                    btn.setStyleSheet(self._JAVA_BTN_DOWNLOAD)
        except Exception:
            pass

    def _install_temurin_manual(self, major: int):
        from java_provisioner import JavaDownloadThread
        prev = getattr(self, "java_manual_thread", None)
        if prev is not None and prev.isRunning():  # a cancelled download may still be unwinding
            self.statusBar().showMessage(tx("Another Java download is still finishing.", "Önceki Java indirmesi hâlâ bitiyor."), 3000)
            return
        thread = self.java_manual_thread = JavaDownloadThread(
            target_major=major,
            mc_dir=self.mc_dir,
            lang=i18n.current(),
            parent=self,
        )
        self._active_threads = [t for t in self._active_threads if t.isRunning()]
        self._active_threads.append(self.java_manual_thread)

        progress_dlg = QProgressDialog(
            tx(f"Downloading Eclipse Temurin Java {major}...", f"Adoptium Temurin Java {major} indiriliyor..."),
            tx("Cancel", "İptal"),
            0,
            100,
            self,
        )
        progress_dlg.setWindowTitle(tx("Adoptium Java Provisioner", "Dahili Java Kurulumu"))
        progress_dlg.setWindowModality(Qt.WindowModal)
        progress_dlg.setAutoClose(False)  # the download hits 100% before extraction
        progress_dlg.setAutoReset(False)

        self.java_manual_thread.progress_status.connect(progress_dlg.setLabelText)
        self.java_manual_thread.progress_status.connect(
            lambda s: self.statusBar().showMessage(s, 2000)
        )
        self.java_manual_thread.progress_val.connect(
            lambda cur, tot: progress_dlg.setValue(int(cur * 100 / tot) if tot > 0 else 0)
        )
        progress_dlg.canceled.connect(self.java_manual_thread.cancel)

        def _on_manual_done(success: bool, path_or_err: str):
            # read before close(): QProgressDialog.closeEvent emits canceled -> thread.cancel()
            cancelled = getattr(thread, "_is_cancelled", False)
            progress_dlg.close()
            self._refresh_temurin_ui()
            if cancelled:
                self.statusBar().showMessage(tx("Download cancelled.", "İndirme iptal edildi."), 3000)
                return
            if success:
                if hasattr(self, "sound_mgr") and self.sound_mgr:
                    self.sound_mgr.play_levelup()
                self.statusBar().showMessage(
                    tx(f"Java {major} installed to {path_or_err}", f"Java {major} başarıyla kuruldu: {path_or_err}"),
                    4000
                )
                QMessageBox.information(
                    self,
                    tx("Java Provisioned", "Java Kurulumu Tamamlandı"),
                    tx(f"Adoptium Eclipse Temurin Java {major} has been successfully installed and verified!\nPath: {path_or_err}", f"Adoptium Eclipse Temurin Java {major} başarıyla indirildi ve kuruldu!\nDosya: {path_or_err}"),
                )
            else:
                if hasattr(self, "sound_mgr") and self.sound_mgr:
                    self.sound_mgr.play_error()
                QMessageBox.critical(
                    self,
                    tx("Java Download Error", "Java İndirme Hatası"),
                    tx(f"Failed to install Java {major}:\n{path_or_err}", f"Java {major} indirilirken hata oluştu:\n{path_or_err}"),
                )

        self.java_manual_thread.download_finished.connect(_on_manual_done)
        self.java_manual_thread.start()
        progress_dlg.exec()

    def _refresh_account_status_label(self):
        acc_dict = getattr(self, "ms_login", {}) or {}
        acc_name = acc_dict.get("name")
        acc_type = acc_dict.get("type", "ms")
        if hasattr(self, "nav_bar") and hasattr(self.nav_bar, "update_user"):
            self.nav_bar.update_user(acc_name, bool(acc_name), acc_type)
        if not hasattr(self, "lbl_acc_status"):
            return
        self.btn_acc_skin.setVisible(bool(acc_name) and acc_type != "offline")  # offline names have no skin at Mojang
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        if acc_name:
            type_label = " (Offline)" if (lang == "en" and acc_type == "offline") else (" (Çevrimdışı)" if acc_type == "offline" else " (Microsoft)")
            color = "#38BDF8" if acc_type == "offline" else "#34D399"
            self.lbl_acc_status.setText(f"{tx('Active Account', 'Aktif Hesap')}: {acc_name}{type_label}")
            self.lbl_acc_status.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {color}; background: transparent;")
        else:
            self.lbl_acc_status.setText(tx("Not Logged In", "Giriş Yapılmadı"))
            self.lbl_acc_status.setStyleSheet("font-size: 13px; font-weight: 600; color: #94A3B8; background: transparent;")
    def _current_theme_key(self):
        if hasattr(self, "combo_theme") and self.combo_theme is not None:
            return self.combo_theme.currentData() or "electric_amethyst"
        return self.settings.get("theme", "electric_amethyst")

    def _refresh_theme_card_names(self, lang=None):
        if hasattr(self, "combo_theme") and hasattr(self.combo_theme, "refresh_names"):
            self.combo_theme.refresh_names(lang or i18n.current())

    def _on_theme_changed(self, theme_key=None):
        if not theme_key:
            if not hasattr(self, "combo_theme"):
                return
            theme_key = self._current_theme_key()
        self.settings["theme"] = theme_key
        self.save_config()
        self.apply_theme(theme_key)
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            self.sound_mgr.play_amethyst_shimmer()

    def _on_particles_toggled(self, checked):
        self.settings["particles_enabled"] = bool(checked)
        self.save_config()
        if hasattr(self, "particle_overlay") and self.particle_overlay:
            self.particle_overlay.set_enabled(bool(checked))
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            if checked:
                self.sound_mgr.play_lever_on()
            else:
                self.sound_mgr.play_lever_off()

    def _on_particle_preset_changed(self):
        if not hasattr(self, "combo_particle_preset"):
            return
        preset = self.combo_particle_preset.currentData() or "portal"
        self.settings["particle_preset"] = preset
        self.save_config()
        if hasattr(self, "particle_overlay") and self.particle_overlay:
            self.particle_overlay.set_preset(preset)
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            self.sound_mgr.play_enchant()

    def _schedule_config_save(self):
        """Sliders and text fields fire per step/keystroke; save_config fsyncs and syncs other launchers,
        so coalesce into one write. self.settings is already current, and closeEvent saves too."""
        timer = getattr(self, "_config_save_timer", None)
        if timer is None:
            from PySide6.QtCore import QTimer
            timer = self._config_save_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(400)
            timer.timeout.connect(self.save_config)
        timer.start()

    def _on_particle_opacity_changed(self, value):
        self.settings["particle_opacity"] = int(value)
        if hasattr(self, "lbl_part_opacity_val"):
            self.lbl_part_opacity_val.setText(f"%{value}")
        self._schedule_config_save()
        if hasattr(self, "particle_overlay") and self.particle_overlay:
            self.particle_overlay.set_opacity_percent(int(value))

    def _on_sounds_toggled(self, checked):
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            if checked:
                self.sound_mgr.set_enabled(True)
                self.sound_mgr.play_lever_on(force=True)
            else:
                self.sound_mgr.play_lever_off(force=True)
                self.sound_mgr.set_enabled(False)
        self.settings["sound_enabled"] = bool(checked)
        self.save_config()

    def _on_volume_changed(self, value):
        self.settings["sound_volume"] = int(value)
        if hasattr(self, "lbl_vol_val"):
            self.lbl_vol_val.setText(f"%{value}")
        self._schedule_config_save()
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            self.sound_mgr.set_volume(int(value))

    def _test_sound(self):
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            self.sound_mgr.play_levelup(force=True)

    def _on_winsize_changed(self):
        self._on_settings_changed()
        self.apply_window_size_setting(self.settings.get("window_size", "auto"))

    def _on_settings_changed(self):
        if not hasattr(self, "combo_lang"):
            return
        old_lang = self.settings.get("language", "tr")
        new_lang = self.combo_lang.currentData() or "tr"
        self.settings["language"] = new_lang
        self.settings["window_size"] = self.combo_winsize.currentData() or "auto"
        self.settings["on_launch"] = self.combo_onlaunch.currentData() or "minimize"
        self.settings["default_ram"] = self.spin_default_ram.value()
        self.settings["java_path"] = self.line_java_path.text().strip().strip('"')  # Explorer's "Copy as path" adds quotes
        self.settings["jvm_args"] = self.line_jvm_args.text().strip()
        theme_val = self._current_theme_key() if hasattr(self, "combo_theme") else None
        if theme_val:
            self.settings["theme"] = theme_val
        if hasattr(self, "check_particles"):
            self.settings["particles_enabled"] = self.check_particles.isChecked()
        if hasattr(self, "combo_particle_preset") and self.combo_particle_preset.currentData():
            self.settings["particle_preset"] = self.combo_particle_preset.currentData()
        if hasattr(self, "slider_particle_opacity"):
            self.settings["particle_opacity"] = self.slider_particle_opacity.value()
        if hasattr(self, "check_sounds"):
            self.settings["sound_enabled"] = self.check_sounds.isChecked()
        if hasattr(self, "slider_volume"):
            self.settings["sound_volume"] = self.slider_volume.value()
        self._schedule_config_save()
        if new_lang != old_lang:
            self.apply_language(new_lang)
            self._refresh_theme_card_names(new_lang)

    def _apply_ram_to_all_profiles(self):
        ram_val = self.spin_default_ram.value()
        pid, _ = self.get_selected_profile()
        for pdata in self.profiles.values():
            pdata["ram"] = ram_val
        self.save_config()
        right_vis = self.right_stack.isVisible()
        self.refresh_profile_list()  # clears the selection
        item = self._get_profile_item(pid) if pid else None
        if item:
            self.profile_list.setCurrentItem(item)
        self.on_profile_selected(force=True)
        if self.stack.currentIndex() != 0:  # on_profile_selected shows the profile panel; keep Settings as it was
            self.right_stack.setVisible(right_vis)
        QMessageBox.information(
            self,
            tx("Info", "Bilgi"),
            tx(f"RAM allocation for all profiles updated to {ram_val} MB.", f"Tüm profillerin RAM değeri {ram_val} MB olarak güncellendi.")
        )

    def _browse_java_path(self):
        from PySide6.QtWidgets import QFileDialog
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            tx("Select Java (javaw.exe / java.exe)", "Java Seç (javaw.exe / java.exe)"),
            "",
            tx("Java (java.exe javaw.exe)", "Java (java.exe javaw.exe)")
        )
        if file_path:
            self.line_java_path.setText(file_path)

    def _settings_login_microsoft(self):
        dialog = MicrosoftLoginDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self.ms_login = dialog.get_account_data()
            self.save_config()
            self._refresh_account_status_label()

    def _settings_logout_microsoft(self):
        self.ms_login = {}
        self.save_config()
        self._refresh_account_status_label()
        QMessageBox.information(
            self,
            tx("Info", "Bilgi"),
            tx("Signed out of Microsoft account.", "Microsoft oturumu kapatıldı.")
        )

    def _change_skin(self):
        title = tx("Change Skin", "Skin Değiştir")
        path, _ = QFileDialog.getOpenFileName(self, title, "", tx("Minecraft skin (*.png)", "Minecraft skini (*.png)"))
        if not path:
            return
        try:
            with open(path, "rb") as f:
                png = f.read()
        except OSError as e:
            QMessageBox.warning(self, title, str(e))
            return
        skin = QImage.fromData(png, "PNG")
        if (skin.width(), skin.height()) not in ((64, 64), (64, 32)):
            QMessageBox.warning(self, title, tx("This is not a Minecraft skin. Choose a 64x64 or 64x32 PNG file.",
                                                "Bu bir Minecraft skini değil. 64x64 veya 64x32 boyutunda bir PNG seçin."))
            return

        face = _skin_face(skin)
        name = self.ms_login.get("name")
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIconPixmap(QPixmap.fromImage(face))
        box.setText(tx(f"This replaces the current skin of {name} for everyone. Which arm model does the new skin use?",
                       f"{name} hesabının mevcut skini herkes için değişecek. Yeni skin hangi kol modelini kullanıyor?"))
        classic = box.addButton(tx("Classic (wide arms)", "Klasik (geniş kol)"), QMessageBox.AcceptRole)
        slim = box.addButton(tx("Slim (thin arms)", "İnce kol"), QMessageBox.AcceptRole)
        box.setEscapeButton(box.addButton(tx("Cancel", "İptal"), QMessageBox.RejectRole))
        # slim skins leave the 4th column of the arm's back empty
        box.setDefaultButton(slim if skin.height() == 64 and skin.pixelColor(54, 20).alpha() == 0 else classic)
        box.exec()
        if box.clickedButton() not in (classic, slim):
            return

        account_id = self.ms_login.get("id")
        self.btn_acc_skin.setEnabled(False)
        self.statusBar().showMessage(tx("Uploading skin...", "Skin yükleniyor..."))
        thread = SkinUploadThread(self.ms_login, png, "slim" if box.clickedButton() is slim else "classic",
                                  i18n.current(), parent=self)
        thread.upload_finished.connect(lambda error, renewed: self._on_skin_uploaded(error, renewed, account_id, name, face))
        self._active_threads = [t for t in self._active_threads if t.isRunning()]
        self._active_threads.append(thread)
        thread.start()

    def _on_skin_uploaded(self, error, renewed, account_id, name, face):
        self.btn_acc_skin.setEnabled(True)
        self.statusBar().clearMessage()
        if renewed and self.ms_login.get("id") == account_id:  # the user may have switched accounts meanwhile
            self.ms_login.update(renewed)
            self.save_config()
        title = tx("Change Skin", "Skin Değiştir")
        if error:
            QMessageBox.warning(self, title, error)
            return
        buf = QBuffer()
        buf.open(QBuffer.WriteOnly)
        face.save(buf, "PNG")
        self.nav_bar.user_card._on_face_loaded(name, bytes(buf.data()))
        QMessageBox.information(self, title, tx("Skin changed. Restart Minecraft if it is open.",
                                                "Skin değiştirildi. Minecraft açıksa yeniden başlatın."))

    def _choose_custom_bg(self):
        from PySide6.QtWidgets import QFileDialog
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            tx("Select Background Image", "Arka Plan Görseli Seç"),
            "",
            tx("Images (*.png *.jpg *.jpeg *.webp *.bmp)", "Görseller (*.png *.jpg *.jpeg *.webp *.bmp)")
        )
        if file_path:
            self.settings["custom_bg"] = file_path
            self.save_config()
            self.apply_background()

    def _reset_custom_bg(self):
        self.settings["custom_bg"] = ""
        self.save_config()
        self.apply_background()

    def _clear_launcher_cache(self):
        # profiles launch with gameDirectory=<profile path>, so their logs live there, not only in .minecraft
        roots = {}
        for r in [self.mc_dir] + [p.get("path") for p in (getattr(self, "profiles", {}) or {}).values()
                                  if isinstance(p, dict)]:
            if r:  # a profile pointing at .minecraft must not be counted twice
                roots.setdefault(os.path.normcase(os.path.realpath(r)), r)
        files = []
        for r in roots.values():
            for sub in ("logs", "crash-reports"):
                d = os.path.join(r, sub)
                try:
                    names = os.listdir(d) if os.path.isdir(d) else []
                except OSError:
                    continue
                files += [os.path.join(d, f) for f in names if os.path.isfile(os.path.join(d, f))]
        if not files:
            QMessageBox.information(self, tx("Nothing to clear", "Temizlenecek bir şey yok"),
                                    tx("There are no log or crash report files.", "Log veya çökme raporu dosyası yok."))
            return
        if QMessageBox.question(
            self, tx("Clear Logs", "Logları Temizle"),
            tx(f"Delete {len(files)} log/crash report file(s) from .minecraft and all profiles? Worlds and mods are not touched.",
               f".minecraft ve tüm profillerdeki {len(files)} log/çökme raporu dosyası silinsin mi? Dünyalara ve modlara dokunulmaz."),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            self.sound_mgr.play_fizz()
        removed = skipped = 0
        for fp in files:
            try:
                os.remove(fp)
                removed += 1
            except OSError:
                skipped += 1  # e.g. latest.log of a running game
        msg = tx(f"Cleared {removed} log/crash report file(s).", f"{removed} adet log/çökme raporu temizlendi.")
        if skipped:
            msg += "\n" + tx(f"{skipped} file(s) in use were skipped.", f"Kullanımda olan {skipped} dosya atlandı.")
        QMessageBox.information(self, tx("Cleared", "Temizlendi"), msg)

    def _manual_check_updates(self):
        if not hasattr(self, "_app_updater") or self._app_updater is None:
            from app_updater import AppUpdater
            self._app_updater = AppUpdater(self, __version__)
        self._app_updater.check(manual=True)
