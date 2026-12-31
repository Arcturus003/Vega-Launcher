from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from PySide6.QtCore import QEvent, Qt, Signal, QTimer, QSize
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QLineEdit,
    QScrollArea,
    QComboBox,
    QGridLayout,
    QFrame,
    QSizePolicy,
)
from PySide6.QtGui import QPixmap

from mod_manager import (
    ModrinthSearchThread,
    ProjectDetailsThread,
    pick_pack_version,
    DEFAULT_CATALOG,
    DEFAULT_CURSEFORGE_CATALOG,
)
from card_widget import (
    CardWidget,
    ImageLoaderThread,
    format_number,
    _ICON_CACHE,
    _LOADER_META,
    _cache_icon,
    _chip_style,
    _extract_loaders,
    _render_rounded_pixmap,
    elide_lines,
)
from i18n import tx, is_en
from sound_manager import ui_sound

_ACTIVE_BROWSER_THREADS: list = []

_FEATURED_PACK_CACHE = {"ts": 0.0, "data": None}
_FEATURED_PACK_CACHE_TTL = 86400  # 24 hours (daily cache)

_LOADER_SUFFIX_RE = re.compile(r"[-_](?:fabric|neoforge|forge|quilt|mc\d[\d.]*)$", re.IGNORECASE)
_ENTRY_STEM_RE = re.compile(r"^([a-zA-Z0-9_\-\s]+?)(?:[-_\s](?:v|r)?\d|$)", re.IGNORECASE)


FEATURED_PACK_COUNT = 5
FEATURED_ROTATE_MS = 8000


def project_page_url(data):
    """Public web page of a catalog entry: CurseForge gives website_url, Modrinth is built from type + slug."""
    if not isinstance(data, dict):
        return ""
    if data.get("website_url"):
        return data["website_url"]
    ident = data.get("slug") or data.get("project_id") or data.get("id")
    if not ident:
        return ""
    ptype = data.get("project_type") or "mod"
    return f"https://modrinth.com/{ptype}/{ident}"


def select_featured_packs(hits, now=None, count=FEATURED_PACK_COUNT):
    """Packs of the week: a window of `count` packs that slides one step per ISO week.

    Pool = packs updated in the last 90 days (still maintained); if none qualify, all hits.
    The pool is ordered by project id, so the weekly pick stays the same all week
    even when follower counts shift between fetches, and every pack gets its turn.
    """
    packs = [h for h in (hits or []) if isinstance(h, dict)]
    if not packs:
        return None
    ref_now = now or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    cutoff = ref_now - timedelta(days=90)

    def _updated_recently(hit):
        try:
            dt = datetime.fromisoformat(str(hit.get("date_modified") or "").replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return False
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt >= cutoff

    pool = [h for h in packs if _updated_recently(h)] or packs
    pool.sort(key=lambda h: str(h.get("project_id") or h.get("slug") or h.get("title") or ""))
    iso_year, iso_week, _ = ref_now.isocalendar()
    start = (iso_year * 53 + iso_week) % len(pool)
    return [pool[(start + i) % len(pool)] for i in range(min(count, len(pool)))]


def scan_installed_entries(profile_path, project_type: str) -> set[str]:
    """Scans profile's mods/ or shaderpacks/ folder and returns normalized matching tokens."""
    if not profile_path or project_type not in ("mod", "shader"):
        return set()
    subdir = "shaderpacks" if project_type == "shader" else "mods"
    target_dir = os.path.join(str(profile_path), subdir)
    if not os.path.isdir(target_dir):
        return set()

    tokens: set[str] = set()
    try:
        entries = os.listdir(target_dir)
    except OSError:
        return set()

    for name in entries:
        low = name.lower().removesuffix(".disabled")  # a switched-off mod is installed too
        full = os.path.join(target_dir, name)
        if project_type == "mod":
            if not low.endswith((".jar", ".zip")):
                continue
        else:
            if not (low.endswith(".zip") or os.path.isdir(full)):
                continue

        base = re.sub(r"\.(?:jar|zip)$", "", low)
        if not base:
            continue
        tokens.add(base)
        compact_full = re.sub(r"[^a-z0-9]", "", base)
        if compact_full:
            tokens.add(compact_full)

        m = _ENTRY_STEM_RE.match(base)
        stem = (m.group(1).strip(" -_") if m else base) or base
        tokens.add(stem)

        stripped = stem
        for _ in range(2):
            nxt = _LOADER_SUFFIX_RE.sub("", stripped).strip(" -_")
            if not nxt or nxt == stripped:
                break
            stripped = nxt
            tokens.add(stripped)

        for variant in (stem, stripped):
            comp = re.sub(r"[^a-z0-9]", "", variant)
            if comp:
                tokens.add(comp)

    return tokens


def is_project_installed(data, installed_tokens: set[str], project_type: str = "mod") -> bool:
    """Checks whether a project's slug/title/filename matches any scanned installed entry."""
    if not installed_tokens or not isinstance(data, dict):
        return False

    candidates: set[str] = set()
    for field in ("slug", "title", "filename"):
        val = data.get(field)
        if not val or not isinstance(val, str):
            continue
        norm = re.sub(r"\.(?:jar|zip)$", "", val.strip().lower())
        if not norm:
            continue
        candidates.add(norm)
        comp = re.sub(r"[^a-z0-9]", "", norm)
        if comp:
            candidates.add(comp)
        if project_type == "shader":
            for suffix in ("shaders", "shader"):
                if comp.endswith(suffix) and len(comp) - len(suffix) >= 3:
                    candidates.add(comp[:-len(suffix)])
                stripped_dash = re.sub(rf"[-_\s]+{suffix}$", "", norm).strip()
                if stripped_dash and len(stripped_dash) >= 3:
                    candidates.add(stripped_dash)

    return bool(candidates & installed_tokens)


def _extract_profile_meta(pdata: dict, win=None) -> tuple[Optional[str], Optional[str]]:
    """Extracts (base_mc_version, loader_lower) from a profile dictionary."""
    if not isinstance(pdata, dict):
        return None, None
    mc_ver = None
    try:
        from mod_manager import detect_profile_game_version
        mc_ver = detect_profile_game_version(pdata)
    except Exception:
        mc_ver = None
    if not mc_ver:
        raw_v = pdata.get("game_version") or pdata.get("version") or ""
        try:
            from mc_versions import extract_base_version
            mc_ver = extract_base_version(raw_v, default=None)
        except Exception:
            mc_ver = None
        if not mc_ver and raw_v:
            m = re.search(r"(?<![\d\.])(1\.(?:[7-9]|\d{2})(?:\.\d+)?)(?![\d\.])", str(raw_v))
            mc_ver = m.group(1) if m else str(raw_v)

    loader = None
    raw_loader = pdata.get("loader")
    if raw_loader:
        loader = str(raw_loader).strip().lower()
    elif win is not None and hasattr(win, "get_active_profile_loader"):
        try:
            det = win.get_active_profile_loader(pdata)
            if det:
                loader = str(det).strip().lower()
        except Exception:
            pass
    if not loader:
        v_low = str(pdata.get("version") or "").lower()
        for key in ("neoforge", "fabric", "quilt", "forge"):
            if key in v_low:
                loader = key
                break
    if loader in ("vanilla", "none", ""):
        loader = None
    return mc_ver, loader


def _sync_window_target_profile(widget, profile_id: Optional[str]) -> bool:
    """Syncs main window's active profile selection to profile_id while keeping right_stack intact."""
    if not profile_id:
        return False
    try:
        win = widget.window()
    except Exception:
        return False
    if win is None or not hasattr(win, "profile_list"):
        return False
    plist = win.profile_list
    target_item = None
    for i in range(plist.count()):
        item = plist.item(i)
        if item is not None and item.data(Qt.UserRole) == profile_id:
            target_item = item
            break
    if target_item is None:
        return False

    cur_item = plist.currentItem()
    if cur_item is target_item:
        return True

    rstack = getattr(win, "right_stack", None)
    prev_vis = rstack.isVisible() if rstack is not None else False
    prev_widget = rstack.currentWidget() if rstack is not None else None

    plist.setCurrentItem(target_item)
    if hasattr(win, "on_profile_selected"):
        try:
            win.on_profile_selected()
        except Exception:
            pass

    if rstack is not None:
        if prev_widget is not None:
            try:
                rstack.setCurrentWidget(prev_widget)
            except Exception:
                pass
        rstack.setVisible(prev_vis)
    return True


def _resolve_theme_key(widget) -> str:
    theme_key = getattr(widget, "_active_theme", None)
    if not theme_key:
        try:
            win = widget.window()
            if win and hasattr(win, "settings") and isinstance(win.settings, dict):
                theme_key = win.settings.get("theme", "electric_amethyst")
        except Exception:
            theme_key = "electric_amethyst"
    return theme_key or "electric_amethyst"


def _themed_qss(base_qss: str, theme_key: str) -> str:
    if theme_key and theme_key != "electric_amethyst":
        import theme_manager
        return theme_manager.generate_theme_qss(base_qss, theme_key)
    return base_qss


_INPUT_QSS = """
QLineEdit {
    background-color: #0D0E18;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 8px;
    padding: 0 12px;
    color: #F1F5F9;
    font-family: 'Segoe UI', sans-serif;
    font-size: 13px;
}
QLineEdit:hover {
    border-color: rgba(139, 92, 246, 0.45);
}
QLineEdit:focus {
    border-color: #A855F7;
    background-color: #111322;
}
"""

_COMBO_QSS = """
QComboBox {
    background-color: #0D0E18;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 8px;
    padding: 0 10px;
    color: #F1F5F9;
    font-family: 'Segoe UI', sans-serif;
    font-size: 12px;
    font-weight: 600;
}
QComboBox:hover {
    border-color: rgba(139, 92, 246, 0.45);
}
QComboBox:focus {
    border-color: #A855F7;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #0E101C;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 8px;
    color: #F1F5F9;
    font-family: 'Segoe UI', sans-serif;
    font-size: 12px;
    selection-background-color: #171A2B;
    selection-color: #F1F5F9;
    padding: 4px;
    outline: 0px;
}
QComboBox QAbstractItemView::item {
    min-height: 26px;
    padding: 4px 8px;
    border-radius: 6px;
}
QComboBox QAbstractItemView::item:hover {
    background-color: #171A2B;
    color: #FFFFFF;
}
QComboBox QAbstractItemView::item:selected {
    background-color: #8B5CF6;
    color: #FFFFFF;
}
"""

_TARGET_COMBO_QSS = """
QComboBox {
    background-color: #0D0E18;
    border: 1px solid rgba(139, 92, 246, 0.40);
    border-radius: 8px;
    padding: 0 10px;
    color: #E9D5FF;
    font-family: 'Segoe UI', sans-serif;
    font-size: 12px;
    font-weight: 600;
}
QComboBox:hover {
    border-color: rgba(139, 92, 246, 0.65);
}
QComboBox:focus {
    border-color: #A855F7;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #0E101C;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 8px;
    color: #F1F5F9;
    font-family: 'Segoe UI', sans-serif;
    font-size: 12px;
    selection-background-color: #171A2B;
    selection-color: #F1F5F9;
    padding: 4px;
    outline: 0px;
}
QComboBox QAbstractItemView::item {
    min-height: 26px;
    padding: 4px 8px;
    border-radius: 6px;
}
QComboBox QAbstractItemView::item:hover {
    background-color: #171A2B;
    color: #FFFFFF;
}
QComboBox QAbstractItemView::item:selected {
    background-color: #8B5CF6;
    color: #FFFFFF;
}
"""


def _track_browser_thread(thread):
    _ACTIVE_BROWSER_THREADS[:] = [t for t in _ACTIVE_BROWSER_THREADS if getattr(t, "isRunning", lambda: False)()]
    _ACTIVE_BROWSER_THREADS.append(thread)
    if hasattr(thread, "finished") and hasattr(thread.finished, "connect"):
        try:
            thread.finished.connect(lambda t=thread: _ACTIVE_BROWSER_THREADS.remove(t) if t in _ACTIVE_BROWSER_THREADS else None)
        except Exception:
            pass


class DetailPanel(QWidget):
    download_requested = Signal(object)
    drawer_closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Widget)
        self.setWindowFlags(Qt.Widget)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setObjectName("DetailPanel")
        self.setMinimumWidth(320)
        self.setMaximumWidth(440)
        self.current_project = None
        self.current_data = None
        self._current_preview_pixmap = None
        self._active_theme = None
        self.img_threads = []
        self.image_cache = {}
        self.lang = "tr"
        from settings_page import get_total_ram_gb
        self.selected_ram = 6144 if (get_total_ram_gb() or 16) >= 10 else 4096  # leave Windows 4 GB
        self._loaded_thumb_urls = set()
        self._current_gallery_urls = set()

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(10)

        # Header (Title + Author meta + Close Button)
        header_layout = QHBoxLayout()
        header_layout.setSpacing(8)
        header_layout.setAlignment(Qt.AlignTop)

        header_text = QVBoxLayout()
        header_text.setContentsMargins(0, 0, 0, 0)
        header_text.setSpacing(2)

        self.title = QLabel("Seçim Bekleniyor", self)
        self.title.setWindowFlags(Qt.Widget)
        self.title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif;"
            "font-size: 16px;"
            "font-weight: 800;"
            "color: #F1F5F9;"
            "background: transparent;"
            "border: none;"
        )
        self.title.setWordWrap(True)
        header_text.addWidget(self.title)

        self.author_lbl = QLabel("", self)
        self.author_lbl.setWindowFlags(Qt.Widget)
        self.author_lbl.setStyleSheet(
            "font-family: 'Consolas', monospace;"
            "font-size: 11px;"
            "color: #94A3B8;"
            "font-weight: 500;"
            "background: transparent;"
            "border: none;"
        )
        self.author_lbl.setVisible(False)
        header_text.addWidget(self.author_lbl)

        header_layout.addLayout(header_text, 1)

        self.web_btn = QPushButton("↗", self)
        self.web_btn.setObjectName("DetailWebBtn")
        self.web_btn.setFixedSize(28, 28)
        self.web_btn.setCursor(Qt.PointingHandCursor)
        self.web_btn.setToolTip(tx("Open in browser", "Tarayıcıda Aç"))
        self.web_btn.setStyleSheet(
            "QPushButton#DetailWebBtn { background: rgba(255,255,255,0.05); color: #CBD5E1; font-size: 14px;"
            " font-weight: 700; border: 1px solid rgba(255,255,255,0.10); border-radius: 8px; padding: 0; }"
            " QPushButton#DetailWebBtn:hover { color: #FFFFFF; border-color: rgba(255,255,255,0.25); }")
        self.web_btn.clicked.connect(lambda checked=False: self.open_project_page())
        header_layout.addWidget(self.web_btn)

        self.close_btn = QPushButton("✕", self)
        self.close_btn.setWindowFlags(Qt.Widget)
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setStyleSheet("""
            QPushButton {
                background-color: #171A2B;
                color: #94A3B8;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 700;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
                padding: 0px;
                margin: 0px;
                text-align: center;
            }
            QPushButton:hover {
                background-color: rgba(239, 68, 68, 0.25);
                color: #FFFFFF;
                border-color: #EF4444;
            }
            QPushButton:pressed {
                background-color: rgba(220, 38, 38, 0.45);
                border-color: #DC2626;
            }
        """)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_drawer)
        header_layout.addWidget(self.close_btn)
        main_layout.addLayout(header_layout)

        # Scrollable content area
        self.content_scroll = QScrollArea(self)
        self.content_scroll.setWindowFlags(Qt.Widget)
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QFrame.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.content_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self.content_widget = QWidget(self.content_scroll)
        self.content_widget.setWindowFlags(Qt.Widget)
        self.content_widget.setStyleSheet("background: transparent;")
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 0, 4, 0)
        self.content_layout.setSpacing(10)

        # Gallery Preview (16:9 main image)
        self.main_gallery_preview = QLabel("Görsel Bulunmuyor", self.content_widget)
        self.main_gallery_preview.setWindowFlags(Qt.Widget)
        self.main_gallery_preview.setFixedHeight(174)
        self.main_gallery_preview.setAlignment(Qt.AlignCenter)
        self.main_gallery_preview.setStyleSheet(
            "background-color: #111322;"
            "border: 1px solid rgba(255, 255, 255, 0.07);"
            "border-radius: 8px;"
            "color: #8391A7;"
            "font-family: 'Segoe UI', sans-serif;"
            "font-size: 12px;"
        )
        self.content_layout.addWidget(self.main_gallery_preview)

        # Thumbnail strip
        self.thumb_scroll = QScrollArea(self.content_widget)
        self.thumb_scroll.setWindowFlags(Qt.Widget)
        self.thumb_scroll.setFixedHeight(54)
        self.thumb_scroll.setWidgetResizable(True)
        self.thumb_scroll.setFrameShape(QFrame.NoFrame)
        self.thumb_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.thumb_container = QWidget(self.thumb_scroll)
        self.thumb_container.setWindowFlags(Qt.Widget)
        self.thumb_container.setStyleSheet("background: transparent;")
        self.thumb_layout = QHBoxLayout(self.thumb_container)
        self.thumb_layout.setContentsMargins(0, 2, 0, 2)
        self.thumb_layout.setSpacing(6)
        self.thumb_layout.setAlignment(Qt.AlignLeft)
        self.thumb_scroll.setWidget(self.thumb_container)
        self.thumb_scroll.setVisible(False)
        self.content_layout.addWidget(self.thumb_scroll)

        # Stats row (Consolas chips)
        self.stats_row = QHBoxLayout()
        self.stats_row.setSpacing(6)
        self.downloads_lbl = QLabel("0", self.content_widget)
        self.downloads_lbl.setWindowFlags(Qt.Widget)
        self.downloads_lbl.setStyleSheet(_chip_style("#CBD5E1", mono=True))
        self.follows_lbl = QLabel("0", self.content_widget)
        self.follows_lbl.setWindowFlags(Qt.Widget)
        self.follows_lbl.setStyleSheet(_chip_style("#FBBF24", mono=True))
        self.stats_row.addWidget(self.downloads_lbl)
        self.stats_row.addWidget(self.follows_lbl)
        self.stats_row.addStretch()
        self.content_layout.addLayout(self.stats_row)

        # Tags row
        self.tags_row = QHBoxLayout()
        self.tags_row.setSpacing(6)
        self.tags_row.setAlignment(Qt.AlignLeft)
        self.content_layout.addLayout(self.tags_row)

        # Description
        self.desc_header = QLabel("Hakkında", self.content_widget)
        self.desc_header.setWindowFlags(Qt.Widget)
        self.desc_header.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif;"
            "font-size: 11px;"
            "font-weight: 700;"
            "color: #8391A7;"
            "background: transparent;"
            "border: none;"
            "margin-top: 2px;"
        )
        self.content_layout.addWidget(self.desc_header)

        self.desc = QLabel("", self.content_widget)
        self.desc.setWindowFlags(Qt.Widget)
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif;"
            "color: #94A3B8;"
            "font-size: 12px;"
            "line-height: 1.45;"
            "background: transparent;"
            "border: none;"
        )
        self.content_layout.addWidget(self.desc)

        self.content_layout.addStretch(1)

        # Modpack Settings (Version + Segmented RAM Track)
        self.modpack_settings_widget = QWidget(self.content_widget)
        self.modpack_settings_widget.setWindowFlags(Qt.Widget)
        self.modpack_settings_widget.setStyleSheet("background: transparent;")
        self.modpack_settings_layout = QVBoxLayout(self.modpack_settings_widget)
        self.modpack_settings_layout.setContentsMargins(0, 4, 0, 0)
        self.modpack_settings_layout.setSpacing(6)

        self.lbl_ver_header = QLabel("Sürüm & Yükleyici:", self.modpack_settings_widget)
        self.lbl_ver_header.setWindowFlags(Qt.Widget)
        self.lbl_ver_header.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif;"
            "font-size: 11px;"
            "font-weight: 700;"
            "color: #8391A7;"
            "background: transparent;"
            "border: none;"
        )
        self.modpack_settings_layout.addWidget(self.lbl_ver_header)

        self.version_combo = QComboBox(self.modpack_settings_widget)
        self.version_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)  # long names must not widen the drawer
        self.version_combo.setMinimumContentsLength(10)
        self.version_combo.setWindowFlags(Qt.Widget)
        self.version_combo.setFixedHeight(34)
        self.modpack_settings_layout.addWidget(self.version_combo)

        self.lbl_ram_header = QLabel("Önerilen Bellek (RAM):", self.modpack_settings_widget)
        self.lbl_ram_header.setWindowFlags(Qt.Widget)
        self.lbl_ram_header.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif;"
            "font-size: 11px;"
            "font-weight: 700;"
            "color: #8391A7;"
            "background: transparent;"
            "border: none;"
            "margin-top: 4px;"
        )
        self.modpack_settings_layout.addWidget(self.lbl_ram_header)

        self.ram_track = QFrame(self.modpack_settings_widget)
        self.ram_track.setWindowFlags(Qt.Widget)
        self.ram_track.setAttribute(Qt.WA_StyledBackground, True)
        self.ram_track.setObjectName("RamTrack")
        self.ram_track.setStyleSheet(
            "#RamTrack {"
            "  background-color: #08090F;"
            "  border: 1px solid rgba(255, 255, 255, 0.07);"
            "  border-radius: 8px;"
            "}"
        )
        self.ram_chips_layout = QHBoxLayout(self.ram_track)
        self.ram_chips_layout.setContentsMargins(3, 3, 3, 3)
        self.ram_chips_layout.setSpacing(4)
        self.ram_buttons = {}
        for amt, txt in [(4096, "4 GB"), (6144, "6 GB"), (8192, "8 GB")]:
            btn = QPushButton(txt, self.ram_track)
            btn.setWindowFlags(Qt.Widget)
            btn.setFixedHeight(28)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda ch=False, a=amt: self.set_ram(a))
            self.ram_buttons[amt] = btn
            self.ram_chips_layout.addWidget(btn, 1)
        self.modpack_settings_layout.addWidget(self.ram_track)

        self.content_layout.addWidget(self.modpack_settings_widget)

        self.content_scroll.setWidget(self.content_widget)
        main_layout.addWidget(self.content_scroll, 1)

        # Pinned Full-Width Primary CTA Button
        self.download_btn = QPushButton("Modpack'i Kur ve Profil Oluştur", self)
        self.download_btn.setWindowFlags(Qt.Widget)
        self.download_btn.setFixedHeight(40)
        self.download_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.download_btn.setCursor(Qt.PointingHandCursor)
        self.download_btn.clicked.connect(self.on_download_click)
        self.download_btn.setEnabled(False)
        main_layout.addWidget(self.download_btn)

        self._apply_theme_styles()

    def _apply_theme_styles(self):
        theme_key = _resolve_theme_key(self)

        panel_qss = """
            #DetailPanel {
                background-color: #0E101C;
                border: 1px solid rgba(139, 92, 246, 0.30);
                border-radius: 12px;
            }
        """
        self.setStyleSheet(_themed_qss(panel_qss, theme_key))
        self.version_combo.setStyleSheet(_themed_qss(_COMBO_QSS, theme_key))

        cta_qss = """
            QPushButton {
                background-color: #8B5CF6;
                border: 1px solid rgba(192, 132, 252, 0.35);
                border-radius: 10px;
                color: #FFFFFF;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 700;
                padding: 0 16px;
            }
            QPushButton:hover {
                background-color: #A855F7;
                border-color: rgba(192, 132, 252, 0.65);
            }
            QPushButton:pressed {
                background-color: #6D28D9;
            }
            QPushButton:disabled {
                background-color: #171A2B;
                border: 1px solid rgba(255, 255, 255, 0.07);
                color: #64748B;
            }
        """
        self.download_btn.setStyleSheet(_themed_qss(cta_qss, theme_key))
        self.update_ram_chips()

    def set_theme(self, theme_key: str):
        self._active_theme = theme_key
        self._apply_theme_styles()

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_theme_styles()

    def close_drawer(self):
        ui_sound("enderchest_close")
        self.current_project = None
        self.current_data = None
        self._current_preview_pixmap = None
        self.hide()
        self.drawer_closed.emit()

    def set_ram(self, amount):
        if getattr(self, "selected_ram", None) == amount:
            return
        ui_sound("click")
        self.selected_ram = amount
        self.update_ram_chips()

    def update_ram_chips(self):
        theme_key = _resolve_theme_key(self)
        active_qss = _themed_qss(
            """
            QPushButton {
                background-color: #171A2B;
                border: 1px solid rgba(139, 92, 246, 0.50);
                border-radius: 6px;
                color: #F1F5F9;
                font-family: 'Consolas', monospace;
                font-weight: 700;
                font-size: 12px;
                padding: 0 8px;
            }
            """,
            theme_key,
        )
        inactive_qss = """
            QPushButton {
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: 6px;
                color: #94A3B8;
                font-family: 'Consolas', monospace;
                font-weight: 600;
                font-size: 12px;
                padding: 0 8px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 0.04);
                color: #F1F5F9;
            }
        """
        for amt, btn in self.ram_buttons.items():
            btn.setStyleSheet(active_qss if amt == self.selected_ram else inactive_qss)

    def set_language(self, lang="tr"):
        self.lang = lang
        self.close_btn.setToolTip(tx("Close Panel", "Paneli Kapat", lang))
        self.web_btn.setToolTip(tx("Open in browser", "Tarayıcıda Aç", lang))
        self.lbl_ver_header.setText(tx("Version & Loader:", "Sürüm & Yükleyici:", lang))
        self.lbl_ram_header.setText(tx("Recommended RAM:", "Önerilen Bellek (RAM):", lang))
        self.desc_header.setText(tx("About", "Hakkında", lang))
        self.downloads_lbl.setToolTip(tx("Downloads", "İndirme", lang))
        self.follows_lbl.setToolTip(tx("Followers", "Takipçi", lang))
        cur_gal_txt = self.main_gallery_preview.text()
        if cur_gal_txt in ("Görsel Bulunmuyor", "No Images Available"):
            self.main_gallery_preview.setText(tx("No Images Available", "Görsel Bulunmuyor", lang))
        elif cur_gal_txt in ("Görsel yükleniyor...", "Loading image...", "Görseller Yükleniyor...", "Loading Visuals..."):
            self.main_gallery_preview.setText(tx("Loading Visuals...", "Görseller Yükleniyor...", lang))
        if self.version_combo.count() > 0:
            v0 = self.version_combo.itemText(0)
            if v0 in ("En Son Sürüm (Otomatik)", "Latest Version (Auto)", "Default / Latest", "Varsayılan / En Güncel"):
                self.version_combo.setItemText(0, tx("Latest Version (Auto)", "En Son Sürüm (Otomatik)", lang))
        if not self.current_project:
            self.title.setText(tx("Waiting for Selection", "Seçim Bekleniyor", lang))
        self.reset_download_text()

    def reset_download_text(self):
        """The button's normal text for the project on show, which may not be the one that was just downloaded."""
        if (self.current_project or {}).get("project_type", "modpack") == "modpack":
            self.download_btn.setText(tx("Install Modpack as New Profile", "Modpack'i Kur ve Profil Oluştur", self.lang))
        else:
            self.download_btn.setText(tx("Download to Active Profile", "Aktif Profile İndir", self.lang))

    def update_info(self, data):
        prev = getattr(self, "current_project", None) or getattr(self, "current_data", None)
        parent = self.parentWidget()
        is_panel_open = (
            not self.isHidden()
            and (parent is None or not parent.isHidden())
            and (parent is None or not hasattr(parent, "currentWidget") or parent.currentWidget() is self)
        )
        if is_panel_open and isinstance(prev, dict) and isinstance(data, dict):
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

        self.current_project = data
        self.current_data = data
        self._apply_theme_styles()
        self.show()

        ptype = data.get("project_type", "modpack")
        title_str = data.get("title", tx("Loading...", "Yükleniyor..."))
        self.title.setText(title_str)

        author = data.get("author") or ""
        versions = data.get("versions") or []
        latest_ver = str(versions[-1]) if versions else ""
        meta_parts = [p for p in (author, latest_ver) if p]
        self.author_lbl.setText(" · ".join(meta_parts))
        self.author_lbl.setVisible(bool(meta_parts))

        downloads = data.get("downloads", 0)
        follows = data.get("follows", 0)
        self.downloads_lbl.setText(format_number(downloads))
        self.downloads_lbl.setToolTip(tx("Downloads", "İndirme", self.lang))
        if follows:
            self.follows_lbl.setText(f"★ {format_number(follows)}")
            self.follows_lbl.setToolTip(tx("Followers", "Takipçi", self.lang))
            self.follows_lbl.setVisible(True)
        else:
            self.follows_lbl.setVisible(False)

        # Clear old tags
        while self.tags_row.count():
            item = self.tags_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Add tags as flat obsidian chips
        categories = data.get("categories", [])
        # two fit the drawer's width; the loader matters most
        for cat in sorted(categories, key=lambda c: str(c).strip().lower() not in _LOADER_META)[:2]:
            c_low = str(cat).strip().lower()
            if c_low in ("modpack", "minecraft"):
                continue
            if c_low in _LOADER_META:
                disp, color = _LOADER_META[c_low]
                mono = True
            else:
                disp, color, mono = str(cat).capitalize(), "#CBD5E1", False
            pill = QLabel(disp, self)
            pill.setWindowFlags(Qt.Widget)
            pill.setStyleSheet(_chip_style(color, mono=mono))
            self.tags_row.addWidget(pill)

        self.desc.setText(data.get("description", ""))
        self.clear_gallery()

        self.modpack_settings_widget.setVisible(ptype == "modpack")
        self.reset_download_text()

        # drop the previous project's versions until this one's details arrive
        self.version_combo.clear()
        self.version_combo.addItem(tx("Default / Latest", "Varsayılan / En Güncel", self.lang), None)
        self.download_btn.setEnabled(True)

        project_id = data.get("project_id")
        if not project_id:
            return

        if not hasattr(self, "_api_threads"):
            self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]

        v_filter = data.get("filter_version")
        l_filter = data.get("filter_loader")
        cat = DEFAULT_CURSEFORGE_CATALOG if data.get("source") == "curseforge" else DEFAULT_CATALOG
        thread = ProjectDetailsThread(project_id, version=v_filter, loader=l_filter, catalog=cat)
        self._api_threads.append(thread)
        _track_browser_thread(thread)
        thread.task_finished.connect(self.on_details_loaded)
        thread.load_failed.connect(self.on_details_failed)
        thread.start()

    def on_details_failed(self, project_id):
        if self.current_project and str(self.current_project.get("project_id")) == project_id:
            self.main_gallery_preview.setText(tx("Details could not be loaded.\nCheck your internet connection.",
                                                 "Ayrıntılar yüklenemedi.\nİnternet bağlantını kontrol et."))

    def on_details_loaded(self, details):
        if not self.current_project:
            return
        cur_id = self.current_project.get("project_id")
        cur_slug = self.current_project.get("slug")
        ret_id = details.get("id") or details.get("project_id")
        ret_slug = details.get("slug")
        if cur_id and ret_id and cur_id != ret_id and cur_slug != ret_slug:
            return

        self.title.setText(details.get("title", tx("Untitled", "İsimsiz")))
        self.desc.setText(details.get("description", tx("No description available.", "Açıklama bulunmuyor.")))

        # Populate versions if modpack
        versions_list = details.get("versions_list", [])
        self.version_combo.clear()
        if versions_list:
            for ver in versions_list[:30]:
                v_num = ver.get("version_number") or ver.get("name") or "v"
                mc_vers = ver.get("game_versions", [])
                mc_str = mc_vers[0] if mc_vers else ""
                loaders = [l.capitalize() for l in ver.get("loaders", [])]
                ldr_str = ", ".join(loaders) if loaders else ""

                label = f"{v_num}"
                extra = []
                if mc_str:
                    extra.append(f"MC {mc_str}")
                if ldr_str:
                    extra.append(ldr_str)
                if ver.get("version_type") in ("alpha", "beta"):
                    extra.append(ver["version_type"])
                if extra:
                    label += f" ({' • '.join(extra)})"
                self.version_combo.addItem(label, ver)
            if self.current_project.get("project_type", "modpack") == "modpack":
                self.version_combo.setCurrentIndex(versions_list[:30].index(pick_pack_version(versions_list[:30])))
        else:
            self.version_combo.addItem(tx("Default / Latest", "Varsayılan / En Güncel"), None)

        gallery = details.get("gallery", [])
        urls_to_load = []
        if gallery:
            for item in gallery:
                url = item.get("url") if isinstance(item, dict) else item
                if url:
                    urls_to_load.append(url)
        elif details.get("icon_url"):
            urls_to_load.append(details.get("icon_url"))

        if urls_to_load:
            capped_urls = urls_to_load[:6]
            self._current_gallery_urls = set(capped_urls)
            self.img_threads = [t for t in self.img_threads if t.isRunning()]
            for idx, url in enumerate(capped_urls):
                if url in self.image_cache:
                    pix = self.image_cache[url]
                    if idx == 0:
                        self.set_main_preview(pix)
                    if url not in self._loaded_thumb_urls:
                        self._loaded_thumb_urls.add(url)
                        self.add_thumbnail(pix)
                elif url in _ICON_CACHE:
                    pix = QPixmap()
                    pix.loadFromData(_ICON_CACHE[url])
                    self.image_cache[url] = pix
                    if idx == 0:
                        self.set_main_preview(pix)
                    if url not in self._loaded_thumb_urls:
                        self._loaded_thumb_urls.add(url)
                        self.add_thumbnail(pix)
                else:
                    thread = ImageLoaderThread(url)
                    thread.loaded_with_url.connect(self.on_image_loaded)
                    thread.finished.connect(self._on_image_thread_finished)
                    self.img_threads.append(thread)
                    thread.start()
        else:
            self.main_gallery_preview.setText(tx("No Images Available", "Görsel Bulunmuyor"))

    def _on_image_thread_finished(self):
        """A failed image sends nothing: once none of this project's is left, stop saying "Loading"."""
        urls = self._current_gallery_urls
        if getattr(self.sender(), "url", None) not in urls or any(t.url in urls and t.isRunning() for t in self.img_threads):
            return
        if self.main_gallery_preview.pixmap().isNull():
            self.main_gallery_preview.setText(tx("No Images Available", "Görsel Bulunmuyor", self.lang))

    def on_image_loaded(self, url, data_bytes):
        if url not in self._current_gallery_urls:
            return
        pixmap = QPixmap()
        pixmap.loadFromData(data_bytes)
        if len(self.image_cache) >= 30:
            excess = len(self.image_cache) - 29
            for k in list(self.image_cache.keys())[:excess]:
                del self.image_cache[k]
        self.image_cache[url] = pixmap

        if not self.main_gallery_preview.pixmap() or self.main_gallery_preview.pixmap().isNull():
            self.set_main_preview(pixmap)

        if url not in self._loaded_thumb_urls:
            self._loaded_thumb_urls.add(url)
            self.add_thumbnail(pixmap)

    def set_main_preview(self, pixmap):
        cur_pix = getattr(self, "_current_preview_pixmap", None)
        if cur_pix is not None and (
            cur_pix is pixmap
            or (
                hasattr(cur_pix, "cacheKey")
                and hasattr(pixmap, "cacheKey")
                and cur_pix.cacheKey() == pixmap.cacheKey()
            )
        ):
            existing = self.main_gallery_preview.pixmap()
            if existing is not None and not existing.isNull():
                return
        self._current_preview_pixmap = pixmap
        rounded = _render_rounded_pixmap(pixmap, self.main_gallery_preview.size(), radius=8, cover=False)
        self.main_gallery_preview.setPixmap(rounded)
        self.main_gallery_preview.setText("")

    def clear_gallery(self):
        self._current_preview_pixmap = None
        self._current_gallery_urls.clear()
        self._loaded_thumb_urls.clear()
        self.main_gallery_preview.clear()
        self.main_gallery_preview.setText(tx("Loading Visuals...", "Görseller Yükleniyor..."))
        self.thumb_scroll.setVisible(False)
        while self.thumb_layout.count():
            item = self.thumb_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def open_project_page(self):
        url = project_page_url(self.current_project or self.current_data)
        if url:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl(url))

    def on_download_click(self):
        ui_sound("click")
        if not self.current_project:
            return
        payload = dict(self.current_project)
        payload["selected_ram"] = self.selected_ram
        selected_ver = self.version_combo.currentData()
        # detaylar henüz yüklenmediyse combo önceki projenin sürümünü taşıyor olabilir
        cur_id = payload.get("project_id") or payload.get("id")
        ver_pid = selected_ver.get("project_id") if isinstance(selected_ver, dict) else None
        if ver_pid is not None and cur_id and str(ver_pid) != str(cur_id):
            selected_ver = None
        if selected_ver:
            payload["selected_version_obj"] = selected_ver
        target_pid = payload.get("target_profile_id")
        if target_pid and payload.get("project_type") != "modpack":
            _sync_window_target_profile(self, target_pid)
        self.download_requested.emit(payload)

    def add_thumbnail(self, pixmap):
        theme_key = _resolve_theme_key(self)
        thumb_btn = QPushButton(self.thumb_container)
        thumb_btn.setWindowFlags(Qt.Widget)
        thumb_btn.setFixedSize(48, 48)
        thumb_btn.setCursor(Qt.PointingHandCursor)
        thumb_pix = pixmap.scaled(44, 44, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        from PySide6.QtGui import QIcon
        thumb_btn.setIcon(QIcon(thumb_pix))
        thumb_btn.setIconSize(QSize(44, 44))
        thumb_btn.setStyleSheet(_themed_qss(
            """
            QPushButton {
                background-color: #111322;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 6px;
                padding: 1px;
            }
            QPushButton:hover {
                border-color: rgba(139, 92, 246, 0.55);
            }
            """,
            theme_key,
        ))
        thumb_btn.clicked.connect(lambda ch=False, p=pixmap: self.set_main_preview(p))
        self.thumb_layout.addWidget(thumb_btn)
        if self.thumb_layout.count() > 1:
            self.thumb_scroll.setVisible(True)


_MODRINTH_CACHE = {}
_MODRINTH_CACHE_TTL = 900  # 15 minutes TTL for instant 0ms tab switching


class ModrinthBrowser(QWidget):
    item_selected = Signal(object)
    update_item_requested = Signal(object)
    selection_cleared = Signal()
    source_changed = Signal(str)  # the user picked "modrinth" or "curseforge"

    # Bir kartın rahat sığdığı genişlik (kart min ~220px + ızgara boşluğu).
    CARD_SLOT_WIDTH = 246
    SHADER_CARD_SLOT_WIDTH = 286
    FILTERS_ONE_ROW_MIN_WIDTH = 860
    FILTERS_ONE_ROW_WITH_TARGET_MIN_WIDTH = 1160

    def __init__(self, project_type, parent=None):
        super().__init__(parent, Qt.Widget)
        self.setWindowFlags(Qt.Widget)
        self.project_type = project_type
        self.lang = "tr"
        self._active_theme = None
        self.current_version = None
        self.current_loader = None
        self.current_category = None
        self.columns = 4
        self.cards = []
        self.selected_card = None
        self._search_thread = None
        self._search_threads = []
        self._featured_pack = None
        self._featured_packs = []
        self._featured_idx = 0
        self._featured_dots = []
        self._featured_timer = QTimer(self)
        self._featured_timer.setInterval(FEATURED_ROTATE_MS)
        self._featured_timer.timeout.connect(self._on_featured_tick)
        self._featured_thread = None
        self._featured_threads = []
        self._featured_img_threads = []
        self._featured_icon_url = None
        self._target_profile_id = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 0)
        layout.setSpacing(14)

        # Pack of the Week Banner (Modpack browser only, 148px opaque obsidian card, no gradient/vignette)
        if self.project_type == "modpack":
            self.featured_banner = QFrame(self)
            self.featured_banner.setWindowFlags(Qt.Widget)
            self.featured_banner.setAttribute(Qt.WA_StyledBackground, True)
            self.featured_banner.setObjectName("FeaturedPackBanner")
            self.featured_banner.setFixedHeight(148)

            banner_layout = QHBoxLayout(self.featured_banner)
            banner_layout.setContentsMargins(22, 14, 22, 14)
            banner_layout.setSpacing(20)
            # No layout-wide AlignVCenter: it pins banner_info to its one-line sizeHint and clips the wrapped desc.

            self.featured_icon_lbl = QLabel("★", self.featured_banner)
            self.featured_icon_lbl.setWindowFlags(Qt.Widget)
            self.featured_icon_lbl.setFixedSize(76, 76)
            self.featured_icon_lbl.setAlignment(Qt.AlignCenter)
            self.featured_icon_lbl.setStyleSheet(
                "background-color: #171A2B;"
                "border: 1px solid rgba(255, 255, 255, 0.08);"
                "border-radius: 12px;"
                "color: #E2E8F0;"
                "font-family: 'Segoe UI', sans-serif;"
                "font-size: 26px;"
                "font-weight: 800;"
            )
            banner_layout.addWidget(self.featured_icon_lbl, 0, Qt.AlignVCenter)

            banner_info = QVBoxLayout()
            banner_info.setContentsMargins(0, 0, 0, 0)
            banner_info.setSpacing(4)

            banner_meta = QHBoxLayout()
            banner_meta.setContentsMargins(0, 0, 0, 0)
            banner_meta.setSpacing(8)

            self.featured_badge_lbl = QLabel(tx("PACK OF THE WEEK", "HAFTANIN PAKETİ", self.lang), self.featured_banner)
            self.featured_badge_lbl.setWindowFlags(Qt.Widget)
            banner_meta.addWidget(self.featured_badge_lbl)

            self.featured_ver_chip = QLabel("", self.featured_banner)
            self.featured_ver_chip.setWindowFlags(Qt.Widget)
            self.featured_ver_chip.setStyleSheet(_chip_style("#CBD5E1", mono=True))
            self.featured_ver_chip.hide()
            banner_meta.addWidget(self.featured_ver_chip)

            self.featured_loader_chip = QLabel("", self.featured_banner)
            self.featured_loader_chip.setWindowFlags(Qt.Widget)
            self.featured_loader_chip.setStyleSheet(_chip_style("#6EE7B7", mono=True))
            self.featured_loader_chip.hide()
            banner_meta.addWidget(self.featured_loader_chip)

            self.featured_dl_lbl = QLabel("", self.featured_banner)
            self.featured_dl_lbl.setWindowFlags(Qt.Widget)
            self.featured_dl_lbl.setStyleSheet(
                "font-family: 'Consolas', monospace;"
                "font-size: 11px;"
                "color: #94A3B8;"
                "background: transparent;"
                "border: none;"
            )
            self.featured_dl_lbl.hide()
            banner_meta.addWidget(self.featured_dl_lbl)
            banner_meta.addStretch(1)
            self.featured_dots_row = QHBoxLayout()
            self.featured_dots_row.setContentsMargins(0, 0, 0, 0)
            self.featured_dots_row.setSpacing(6)
            banner_meta.addLayout(self.featured_dots_row)
            banner_info.addStretch(1)
            banner_info.addLayout(banner_meta)

            self.featured_title_lbl = QLabel(tx("Loading...", "Yükleniyor...", self.lang), self.featured_banner)
            self.featured_title_lbl.setWindowFlags(Qt.Widget)
            self.featured_title_lbl.setStyleSheet(
                "font-family: 'Segoe UI', sans-serif;"
                "font-size: 20px;"
                "font-weight: 800;"
                "color: #F1F5F9;"
                "background: transparent;"
                "border: none;"
            )
            self.featured_title_lbl.setMinimumWidth(1)  # a long pack name must not widen the window
            banner_info.addWidget(self.featured_title_lbl)

            self.featured_desc_lbl = QLabel("", self.featured_banner)
            self.featured_desc_lbl.setWindowFlags(Qt.Widget)
            self.featured_desc_lbl.setWordWrap(True)
            self.featured_desc_lbl.setStyleSheet(
                "font-family: 'Segoe UI', sans-serif;"
                "font-size: 13px;"
                "color: #94A3B8;"
                "background: transparent;"
                "border: none;"
            )
            self.featured_desc_lbl.setMaximumHeight(40)
            self.featured_desc_lbl.installEventFilter(self)
            banner_info.addWidget(self.featured_desc_lbl)
            banner_info.addStretch(1)

            banner_layout.addLayout(banner_info, 1)

            self.featured_detail_btn = QPushButton(tx("Details", "Detay", self.lang), self.featured_banner)
            self.featured_detail_btn.setWindowFlags(Qt.Widget)
            self.featured_detail_btn.setFixedHeight(40)
            self.featured_detail_btn.setCursor(Qt.PointingHandCursor)
            self.featured_detail_btn.setEnabled(False)
            self.featured_detail_btn.clicked.connect(lambda ch=False: self.on_featured_detail_clicked())
            banner_layout.addWidget(self.featured_detail_btn, 0, Qt.AlignVCenter)

            layout.addWidget(self.featured_banner)

            if _FEATURED_PACK_CACHE["data"] and (time.time() - _FEATURED_PACK_CACHE["ts"] < _FEATURED_PACK_CACHE_TTL):
                self._set_featured_packs(_FEATURED_PACK_CACHE["data"])

        # Single-row 48px Obsidian Filter Bar
        self.filter_bar = QFrame(self)
        self.filter_bar.setWindowFlags(Qt.Widget)
        self.filter_bar.setAttribute(Qt.WA_StyledBackground, True)
        self.filter_bar.setObjectName("FilterBar")
        self.filter_bar.setFixedHeight(48)
        self.filter_bar.setStyleSheet(
            "#FilterBar {"
            "  background-color: #111322;"
            "  border: 1px solid rgba(255, 255, 255, 0.07);"
            "  border-radius: 12px;"
            "}"
        )

        filter_bar_layout = QVBoxLayout(self.filter_bar)
        filter_bar_layout.setContentsMargins(10, 6, 10, 6)
        filter_bar_layout.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        # Target Profile Selector (Mod & Shader browsers only, at the start of the filter bar)
        if self.project_type in ("mod", "shader"):
            self.target_profile_combo = QComboBox(self.filter_bar)
            self.target_profile_combo.setWindowFlags(Qt.Widget)
            self.target_profile_combo.setObjectName("TargetProfileCombo")
            self.target_profile_combo.setFixedHeight(34)
            self.target_profile_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.target_profile_combo.setMinimumContentsLength(14)
            self.target_profile_combo.setMinimumWidth(280)
            self.target_profile_combo.setMaximumWidth(280)
            self.target_profile_combo.view().setMinimumWidth(290)
            self.target_profile_combo.currentIndexChanged.connect(self.on_target_profile_changed)
            top_row.addWidget(self.target_profile_combo)

        self.search_input = QLineEdit(self.filter_bar)
        self.search_input.setWindowFlags(Qt.Widget)
        self.search_input.setFixedHeight(34)
        self.search_input.setMinimumWidth(120)
        self.search_input.setPlaceholderText(f"{project_type.capitalize()} ara...")
        self.search_input.textChanged.connect(self.on_text_changed)
        top_row.addWidget(self.search_input, 1)

        self.current_source = "modrinth"
        self.source_container = QFrame(self.filter_bar)
        self.source_container.setWindowFlags(Qt.Widget)
        self.source_container.setAttribute(Qt.WA_StyledBackground, True)
        self.source_container.setObjectName("SourceSwitcher")
        self.source_container.setFixedHeight(34)
        self.source_container.setStyleSheet(
            "#SourceSwitcher {"
            "  background-color: #0D0E18;"
            "  border: 1px solid rgba(255, 255, 255, 0.07);"
            "  border-radius: 8px;"
            "}"
        )
        source_box_layout = QHBoxLayout(self.source_container)
        source_box_layout.setContentsMargins(3, 3, 3, 3)
        source_box_layout.setSpacing(3)

        self.btn_source_modrinth = QPushButton("Modrinth", self.source_container)
        self.btn_source_modrinth.setWindowFlags(Qt.Widget)
        self.btn_source_modrinth.setFixedHeight(26)
        self.btn_source_modrinth.setCursor(Qt.PointingHandCursor)
        self.btn_source_modrinth.clicked.connect(lambda ch=False: self.set_source("modrinth"))

        self.btn_source_curseforge = QPushButton("CurseForge", self.source_container)
        self.btn_source_curseforge.setWindowFlags(Qt.Widget)
        self.btn_source_curseforge.setFixedHeight(26)
        self.btn_source_curseforge.setCursor(Qt.PointingHandCursor)
        self.btn_source_curseforge.clicked.connect(lambda ch=False: self.set_source("curseforge"))

        source_box_layout.addWidget(self.btn_source_modrinth)
        source_box_layout.addWidget(self.btn_source_curseforge)
        top_row.addWidget(self.source_container)

        self.version_combo = QComboBox(self.filter_bar)
        self.version_combo.setWindowFlags(Qt.Widget)
        self.version_combo.setFixedHeight(34)
        self.version_combo.addItem("Sürüm: Otomatik", "detect")
        self.version_combo.addItem("Sürüm: Tüm Sürümler", "all")
        for v in ["26.4.1", "26.4", "26.3", "26.2", "26.1.2", "26.1.1", "26.1",
                  "1.21.11", "1.21.10", "1.21.9", "1.21.8", "1.21.7", "1.21.6", "1.21.5", "1.21.4", "1.21.3", "1.21.2", "1.21.1", "1.21", "1.20.6", "1.20.4", "1.20.2", "1.20.1", "1.20",
                  "1.19.4", "1.19.2", "1.18.2", "1.16.5", "1.12.2", "1.7.10"]:
            self.version_combo.addItem(f"Sürüm: {v}", v)
        self.version_combo.currentIndexChanged.connect(lambda x=None: self.search())
        top_row.addWidget(self.version_combo)

        self.loader_combo = QComboBox(self.filter_bar)
        self.loader_combo.setWindowFlags(Qt.Widget)
        self.loader_combo.setFixedHeight(34)
        self.loader_combo.addItem("Yükleyici: Otomatik", "detect")
        self.loader_combo.addItem("Yükleyici: Tümü", "all")
        for l in ["Forge", "NeoForge", "Fabric", "Quilt"]:
            self.loader_combo.addItem(f"Yükleyici: {l}", l.lower())
        self.loader_combo.currentIndexChanged.connect(lambda x=None: self.search())
        top_row.addWidget(self.loader_combo)
        if self.project_type == "shader":
            self.loader_combo.setVisible(False)  # shader aramasında loader filtresi API'ye gitmiyor

        self.sort_combo = QComboBox(self.filter_bar)
        self.sort_combo.setWindowFlags(Qt.Widget)
        self.sort_combo.setFixedHeight(34)
        self.sort_combo.addItem("Sırala: İlgililik", "relevance")
        self.sort_combo.addItem("Sırala: İndirme", "downloads")
        self.sort_combo.addItem("Sırala: En Yeni", "newest")
        self.sort_combo.addItem("Sırala: Güncellenen", "updated")
        self.sort_combo.currentIndexChanged.connect(lambda x=None: self.search())
        top_row.addWidget(self.sort_combo)

        # Compact single-row widths; popup view still shows full option labels.
        combo_widths = (
            (self.version_combo, 176, 176),
            (self.loader_combo, 196, 196),
            (self.sort_combo, 160, 160),
        )
        for cb, min_w, max_w in combo_widths:
            cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(10)
            cb.setMinimumWidth(min_w)
            cb.setMaximumWidth(max_w)
            cb.view().setMinimumWidth(max(180, cb.view().sizeHintForColumn(0) + 28))

        filter_bar_layout.addLayout(top_row)
        self._top_row = top_row

        # Extra narrow window fallback row (hidden at normal widths so bar stays 48px single-row).
        self._filter_row_host = QWidget(self.filter_bar)
        self._filter_row_host.setWindowFlags(Qt.Widget)
        self._filter_row_host.setStyleSheet("background: transparent;")
        self._filter_row = QHBoxLayout(self._filter_row_host)
        self._filter_row.setContentsMargins(0, 0, 0, 0)
        self._filter_row.setSpacing(8)
        self._filter_row_host.setVisible(False)
        filter_bar_layout.addWidget(self._filter_row_host)

        self._filters = ((self.version_combo, self.sort_combo) if self.project_type == "shader"
                         else (self.version_combo, self.loader_combo, self.sort_combo))
        self._filters_narrow = False
        self._shown_cols = None

        layout.addWidget(self.filter_bar)

        # Category Filter Chips (Modpack only)
        if self.project_type == "modpack":
            # Çipler yatay kaydırılabilir alanda: dar pencerede sayfaya alt genişlik dayatmasın.
            self.chips_scroll = QScrollArea(self)
            self.chips_scroll.setWidgetResizable(True)
            self.chips_scroll.setFrameShape(QFrame.NoFrame)
            self.chips_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.chips_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            chips_host = QWidget(self.chips_scroll)
            chips_host.setObjectName("ChipsHost")
            chips_host.setStyleSheet("#ChipsHost { background: transparent; }")
            chips_layout = QHBoxLayout(chips_host)
            chips_layout.setContentsMargins(0, 0, 0, 0)
            chips_layout.setSpacing(8)
            self.category_chips = []

            for cat_id, label in self._chip_labels().items():
                btn = QPushButton(label, chips_host)
                btn.setWindowFlags(Qt.Widget)
                btn.setAttribute(Qt.WA_NativeWindow, False)
                btn.setFixedHeight(30)
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(lambda ch=False, c=cat_id, b=btn: self.on_category_chip_clicked(c, b))
                chips_layout.addWidget(btn)
                self.category_chips.append((cat_id, btn))

            chips_layout.addStretch()
            self.chips_scroll.setWidget(chips_host)
            self.chips_scroll.setFixedHeight(30 + self.chips_scroll.horizontalScrollBar().sizeHint().height())
            layout.addWidget(self.chips_scroll)

        # For modpacks, default to "all" so catalog isn't constrained to the active profile's version/loader
        if self.project_type == "modpack":
            self.version_combo.blockSignals(True)
            self.loader_combo.blockSignals(True)
            self.version_combo.setCurrentIndex(1)
            self.loader_combo.setCurrentIndex(1)
            self.version_combo.blockSignals(False)
            self.loader_combo.blockSignals(False)
        elif hasattr(self, "target_profile_combo"):
            self.refresh_target_profiles(sync_filters=False)

        self.search_timer = QTimer()
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self.search)

        # Grid Area
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.grid_container = QWidget(self.scroll)
        self.grid_container.setObjectName("GridContainer")
        self.grid_container.setWindowFlags(Qt.Widget)
        self.grid_container.setStyleSheet("#GridContainer { background: transparent; }")

        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setContentsMargins(0, 0, 4, 0)
        self.grid_layout.setVerticalSpacing(14)
        self.grid_layout.setHorizontalSpacing(14)
        self.grid_layout.setAlignment(Qt.AlignTop)
        for c in range(self.columns):
            self.grid_layout.setColumnStretch(c, 1)

        # grid + page numbers live in one scroll page so the numbers sit after the last card row
        scroll_page = QWidget(self.scroll)
        scroll_page.setObjectName("GridPage")
        scroll_page.setStyleSheet("#GridPage { background: transparent; }")
        page_lay = QVBoxLayout(scroll_page)
        page_lay.setContentsMargins(0, 0, 0, 12)
        page_lay.setSpacing(12)
        self.grid_container.setParent(scroll_page)
        page_lay.addWidget(self.grid_container)
        self.page_bar = QWidget(scroll_page)
        self.page_bar_row = QHBoxLayout(self.page_bar)
        self.page_bar_row.setContentsMargins(0, 0, 0, 0)
        self.page_bar_row.setSpacing(6)
        self.page_bar.hide()
        page_lay.addWidget(self.page_bar, 0, Qt.AlignHCenter)
        page_lay.addStretch(1)
        self._page = 0
        self._total_hits = 0
        self.scroll.setWidget(scroll_page)
        layout.addWidget(self.scroll, 1)

        self._apply_theme_styles()

    def _apply_theme_styles(self):
        theme_key = _resolve_theme_key(self)
        self.search_input.setStyleSheet(_themed_qss(_INPUT_QSS, theme_key))
        combo_css = _themed_qss(_COMBO_QSS, theme_key)
        for cb in (self.version_combo, self.loader_combo, self.sort_combo):
            cb.setStyleSheet(combo_css)
        if hasattr(self, "target_profile_combo"):
            self.target_profile_combo.setStyleSheet(_themed_qss(_TARGET_COMBO_QSS, theme_key))
        if hasattr(self, "featured_banner"):
            self.featured_banner.setStyleSheet(_themed_qss(
                "#FeaturedPackBanner {"
                "  background-color: #111322;"
                "  border: 1px solid rgba(139, 92, 246, 0.32);"
                "  border-radius: 12px;"
                "}",
                theme_key,
            ))
            self.featured_badge_lbl.setStyleSheet(_themed_qss(
                "font-family: 'Segoe UI', sans-serif;"
                "font-size: 11px;"
                "font-weight: 700;"
                "letter-spacing: 1px;"
                "color: #C084FC;"
                "background: transparent;"
                "border: none;",
                theme_key,
            ))
            self.featured_detail_btn.setStyleSheet(_themed_qss(
                """
                QPushButton {
                    background-color: #171A2B;
                    color: #F1F5F9;
                    font-family: 'Segoe UI', sans-serif;
                    font-size: 13px;
                    font-weight: 700;
                    border: 1px solid rgba(139, 92, 246, 0.50);
                    border-radius: 10px;
                    padding: 0 20px;
                }
                QPushButton:hover {
                    background-color: #1E2136;
                    border-color: #A855F7;
                }
                QPushButton:disabled {
                    background-color: #171A2B;
                    border-color: rgba(255, 255, 255, 0.07);
                    color: #64748B;
                }
                """,
                theme_key,
            ))
        if hasattr(self, "chips_scroll"):
            self.chips_scroll.setStyleSheet(_themed_qss(
                "QScrollArea { background: transparent; border: none; }"
                "QScrollBar:horizontal { height: 6px; background: transparent; margin: 0; }"
                "QScrollBar::handle:horizontal { background: rgba(139, 92, 246, 0.45); border-radius: 3px; min-width: 24px; }"
                "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }"
                "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }",
                theme_key,
            ))
        self.update_source_styles()
        self.update_chip_styles()

    def set_theme(self, theme_key: str):
        self._active_theme = theme_key
        self._apply_theme_styles()
        self._style_featured_dots()
        self._render_page_bar()
        for card in getattr(self, "cards", []):
            if hasattr(card, "set_theme"):
                card.set_theme(theme_key)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_theme_styles()
        if hasattr(self, "target_profile_combo"):
            self.refresh_target_profiles(sync_filters=False)
            self.refresh_installed_badges()

    # --- Featured Pack of the Week (Modpack browser) ---

    def load_featured_pack(self, force: bool = False):
        if self.project_type != "modpack" or not hasattr(self, "featured_banner"):
            return
        now = time.time()
        if not force and _FEATURED_PACK_CACHE["data"] and (now - _FEATURED_PACK_CACHE["ts"] < _FEATURED_PACK_CACHE_TTL):
            self._set_featured_packs(_FEATURED_PACK_CACHE["data"])
            return

        self._featured_threads = [t for t in self._featured_threads if t.isRunning()]
        if self._featured_thread is not None and getattr(self._featured_thread, "isRunning", lambda: False)():
            return

        thread = ModrinthSearchThread("", "modpack", "follows", 24, None, None, None, catalog=DEFAULT_CATALOG)
        self._featured_thread = thread
        self._featured_threads.append(thread)
        _track_browser_thread(thread)
        thread.search_finished.connect(self._on_featured_pack_loaded)
        thread.start()

    def _on_featured_pack_loaded(self, results):
        sender = self.sender()
        if sender is not None and self._featured_thread is not None and sender is not self._featured_thread:
            return
        packs = select_featured_packs(results)
        if not packs:
            # offline / API error: a banner stuck on "Loading..." with a dead Detay button helps no one
            if not getattr(self, "_featured_packs", None) and hasattr(self, "featured_banner"):
                self.featured_banner.hide()
            return
        _FEATURED_PACK_CACHE["ts"] = time.time()
        _FEATURED_PACK_CACHE["data"] = [dict(p) for p in packs]
        if hasattr(self, "featured_banner"):
            self.featured_banner.show()
        self._set_featured_packs(packs)

    def _set_featured_packs(self, packs):
        self._featured_packs = [p for p in (packs or []) if isinstance(p, dict)]
        if not self._featured_packs or not hasattr(self, "featured_banner"):
            return
        for dot in self._featured_dots:
            self.featured_dots_row.removeWidget(dot)
            dot.deleteLater()
        self._featured_dots = []
        if len(self._featured_packs) > 1:
            for i in range(len(self._featured_packs)):
                dot = QPushButton(self.featured_banner)
                dot.setWindowFlags(Qt.Widget)
                dot.setFixedSize(8, 8)
                dot.setCursor(Qt.PointingHandCursor)
                dot.setToolTip(self._featured_packs[i].get("title") or "")
                dot.clicked.connect(lambda ch=False, i=i: self.show_featured_pack(i, restart_timer=True))
                self.featured_dots_row.addWidget(dot)
                self._featured_dots.append(dot)
        self.show_featured_pack(0, restart_timer=True)

    def show_featured_pack(self, index: int, restart_timer: bool = False):
        if not self._featured_packs:
            return
        self._featured_idx = index % len(self._featured_packs)
        self._apply_featured_pack(self._featured_packs[self._featured_idx])
        self._style_featured_dots()
        if restart_timer:
            self._featured_timer.stop()
            if len(self._featured_packs) > 1:
                self._featured_timer.start()

    def _on_featured_tick(self):
        # Hold still while the user is reading it or the page is off screen.
        banner = getattr(self, "featured_banner", None)
        if banner is None or not banner.isVisible() or banner.underMouse():
            return
        self.show_featured_pack(self._featured_idx + 1)

    def _style_featured_dots(self):
        theme_key = getattr(self, "_active_theme", None)
        for i, dot in enumerate(self._featured_dots):
            color = "#A855F7" if i == self._featured_idx else "rgba(255, 255, 255, 0.22)"
            dot.setStyleSheet(_themed_qss(
                f"QPushButton {{ background-color: {color}; border: none; border-radius: 4px; }}", theme_key))

    def _apply_featured_pack(self, pack: dict):
        if not isinstance(pack, dict) or not hasattr(self, "featured_banner"):
            return
        pack_copy = dict(pack)
        pack_copy.setdefault("project_type", "modpack")
        self._featured_pack = pack_copy

        title = pack_copy.get("title") or tx("Untitled", "İsimsiz", self.lang)
        desc = (pack_copy.get("description") or "").strip()
        versions = pack_copy.get("versions") or []
        latest_ver = str(versions[-1]) if versions else ""
        loaders = _extract_loaders(pack_copy, is_shader=False)
        downloads = pack_copy.get("downloads") or 0

        self.featured_title_lbl.setText(title)
        self._featured_desc = desc
        self._relayout_featured_text()
        self.featured_detail_btn.setEnabled(True)

        if latest_ver:
            self.featured_ver_chip.setText(latest_ver)
            self.featured_ver_chip.show()
        else:
            self.featured_ver_chip.hide()

        if loaders:
            ldr_name, ldr_color = loaders[0]
            self.featured_loader_chip.setText(ldr_name)
            self.featured_loader_chip.setStyleSheet(_chip_style(ldr_color, mono=True))
            self.featured_loader_chip.show()
        else:
            self.featured_loader_chip.hide()

        if downloads:
            dl_word = tx("downloads", "indirme", self.lang)
            self.featured_dl_lbl.setText(f"{format_number(downloads)} {dl_word}")
            self.featured_dl_lbl.show()
        else:
            self.featured_dl_lbl.hide()

        monogram = title.strip()[:1].upper() if title.strip() else "★"
        self.featured_icon_lbl.setPixmap(QPixmap())
        self.featured_icon_lbl.setText(monogram)

        icon_url = pack_copy.get("icon_url")
        self._featured_icon_url = icon_url
        if icon_url:
            if icon_url in _ICON_CACHE:
                self._on_featured_icon_loaded(icon_url, _ICON_CACHE[icon_url])
            else:
                self._featured_img_threads = [t for t in self._featured_img_threads if t.isRunning()]
                th = ImageLoaderThread(icon_url)
                th.loaded_with_url.connect(self._on_featured_icon_loaded)
                self._featured_img_threads.append(th)
                _track_browser_thread(th)
                th.start()

    def _relayout_featured_text(self):
        lbl, title = self.featured_desc_lbl, self.featured_title_lbl
        width = lbl.width() if lbl.width() > 100 else 0  # not laid out yet: full text until the first resize
        name = (self._featured_pack or {}).get("title")
        if name:
            title.setText(elide_lines(name, title.fontMetrics(), width, max_lines=1))
        lbl.setText(elide_lines(getattr(self, "_featured_desc", ""), lbl.fontMetrics(), width))

    def eventFilter(self, obj, event):
        if obj is getattr(self, "featured_desc_lbl", None) and event.type() == QEvent.Resize:
            self._relayout_featured_text()
        return super().eventFilter(obj, event)

    def _on_featured_icon_loaded(self, url: str, data_bytes: bytes):
        if url not in _ICON_CACHE:  # the packs rotate all day: ask for each icon once
            _cache_icon(url, data_bytes)
        if url != getattr(self, "_featured_icon_url", None) or not hasattr(self, "featured_icon_lbl"):
            return
        pix = QPixmap()
        if pix.loadFromData(data_bytes) and not pix.isNull():
            rounded = _render_rounded_pixmap(pix, self.featured_icon_lbl.size(), radius=10, cover=True)
            self.featured_icon_lbl.setText("")
            self.featured_icon_lbl.setPixmap(rounded)

    def on_featured_detail_clicked(self):
        if not self._featured_pack:
            return
        self.clear_selection()
        payload = dict(self._featured_pack)
        payload.setdefault("project_type", "modpack")
        payload["filter_version"] = self.get_active_version()
        payload["filter_loader"] = self.get_active_loader()
        self.item_selected.emit(payload)

    # --- Target Profile Selector & Installed Detection (Mod / Shader browsers) ---

    def _get_window_profiles(self) -> dict:
        try:
            win = self.window()
        except Exception:
            return {}
        profs = getattr(win, "profiles", None)
        return profs if isinstance(profs, dict) else {}

    def get_target_profile(self) -> tuple[Optional[str], Optional[dict]]:
        profs = self._get_window_profiles()
        if hasattr(self, "target_profile_combo") and self.target_profile_combo.count() > 0:
            pid = self.target_profile_combo.currentData()
            if pid and pid in profs:
                return pid, profs[pid]
        if self._target_profile_id and self._target_profile_id in profs:
            return self._target_profile_id, profs[self._target_profile_id]
        try:
            win = self.window()
            if hasattr(win, "get_selected_profile"):
                pid, pdata = win.get_selected_profile()
                if pid and isinstance(pdata, dict):
                    return pid, pdata
        except Exception:
            pass
        return None, None

    def get_target_profile_id(self) -> Optional[str]:
        pid, _ = self.get_target_profile()
        return pid

    def _format_target_profile_label(self, pdata: dict) -> str:
        prefix = tx("Target profile: ", "Hedef profil: ", self.lang)
        name = pdata.get("name") or tx("Profile", "Profil", self.lang)
        mc_ver, loader = _extract_profile_meta(pdata, self.window())
        ldr_disp = _LOADER_META[loader][0] if loader in _LOADER_META else (loader.capitalize() if loader else "")
        meta_parts = [p for p in (mc_ver, ldr_disp) if p]
        if meta_parts:
            return f"{prefix}{name} ({' · '.join(meta_parts)})"
        return f"{prefix}{name}"

    def refresh_target_profiles(self, sync_filters: bool = False):
        if not hasattr(self, "target_profile_combo"):
            return
        profs = self._get_window_profiles()
        previous_pid = self._target_profile_id
        active_pid = None
        try:
            win = self.window()
            if hasattr(win, "get_selected_profile"):
                active_pid, _ = win.get_selected_profile()
        except Exception:
            pass

        desired_pid = active_pid if active_pid in profs else (
            self._target_profile_id if self._target_profile_id in profs else None
        )
        if desired_pid not in profs:
            desired_pid = next(iter(profs), None)

        self.target_profile_combo.blockSignals(True)
        self.target_profile_combo.clear()
        if not profs:
            self.target_profile_combo.addItem(tx("Target profile: None", "Hedef profil: Yok", self.lang), None)
            self._target_profile_id = None
        else:
            sel_idx = 0
            for idx, (pid, pdata) in enumerate(profs.items()):
                if not isinstance(pdata, dict):
                    continue
                self.target_profile_combo.addItem(self._format_target_profile_label(pdata), pid)
                if pid == desired_pid:
                    sel_idx = self.target_profile_combo.count() - 1
            self.target_profile_combo.setCurrentIndex(sel_idx)
            self._target_profile_id = self.target_profile_combo.currentData()
        self.target_profile_combo.blockSignals(False)

        # the last target's version and loader must not stay behind when another page changed the profile
        moved = previous_pid and self._target_profile_id != previous_pid
        if self._target_profile_id and (sync_filters or (moved and self.version_combo.currentData() != "detect")):
            self._apply_profile_filters(self._target_profile_id)

    def _apply_profile_filters(self, pid: Optional[str]):
        profs = self._get_window_profiles()
        pdata = profs.get(pid) if pid else None
        if not isinstance(pdata, dict):
            return
        mc_ver, loader = _extract_profile_meta(pdata, self.window())

        self.version_combo.blockSignals(True)
        if mc_ver:
            v_idx = self.version_combo.findData(mc_ver)
            if v_idx < 0:
                self.version_combo.insertItem(2, tx(f"Version: {mc_ver}", f"Sürüm: {mc_ver}", self.lang), mc_ver)
                v_idx = 2
            self.version_combo.setCurrentIndex(v_idx)
        else:
            self.version_combo.setCurrentIndex(0)
        self.version_combo.blockSignals(False)

        self.loader_combo.blockSignals(True)
        if self.project_type == "mod":
            if loader:
                l_idx = self.loader_combo.findData(loader)
                self.loader_combo.setCurrentIndex(l_idx if l_idx >= 0 else 1)
            else:
                self.loader_combo.setCurrentIndex(1)
        else:
            # Shader search uses iris/optifine rather than mod loaders; keep Auto so get_active_loader() yields None.
            self.loader_combo.setCurrentIndex(0)
        self.loader_combo.blockSignals(False)

    def on_target_profile_changed(self, index: int):
        if not hasattr(self, "target_profile_combo") or index < 0:
            return
        pid = self.target_profile_combo.itemData(index)
        if not pid:
            self._target_profile_id = None
            return
        self._target_profile_id = pid
        _sync_window_target_profile(self, pid)
        self._apply_profile_filters(pid)
        self.refresh_installed_badges()
        self.search()

    def _get_installed_tokens(self) -> set[str]:
        if self.project_type not in ("mod", "shader"):
            return set()
        _, pdata = self.get_target_profile()
        if not isinstance(pdata, dict) or not pdata.get("path"):
            return set()
        return scan_installed_entries(pdata["path"], self.project_type)

    def refresh_update_buttons(self):
        """Show "Update" on the cards of packs that a profile has in an older version."""
        profs = self._get_window_profiles()
        updatable = {profs[pid].get("project_id") for pid in getattr(self.window(), "available_updates", {}) if pid in profs}
        for card in self.cards:
            card.update_btn.setVisible(card.data.get("project_id") in updatable)

    def refresh_installed_badges(self):
        if self.project_type not in ("mod", "shader"):
            return
        tokens = self._get_installed_tokens()
        for card in getattr(self, "cards", []):
            if hasattr(card, "set_installed"):
                card.set_installed(is_project_installed(card.data, tokens, self.project_type))

    def set_source(self, source):
        if getattr(self, "current_source", "modrinth") == source:
            return
        ui_sound("click")
        self.current_source = source
        self.update_source_styles()
        self.source_changed.emit(source)
        self.search()

    def update_source_styles(self):
        if not hasattr(self, "btn_source_modrinth"):
            return
        theme_key = _resolve_theme_key(self)
        active_qss = _themed_qss(
            """
            QPushButton {
                background-color: #171A2B;
                color: #F1F5F9;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 600;
                border: 1px solid rgba(139, 92, 246, 0.45);
                border-radius: 6px;
                padding: 0 12px;
            }
            """,
            theme_key,
        )
        inactive_qss = """
            QPushButton {
                background-color: transparent;
                color: #94A3B8;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 600;
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 0 12px;
            }
            QPushButton:hover {
                color: #F1F5F9;
                background-color: rgba(255, 255, 255, 0.04);
            }
        """
        if getattr(self, "current_source", "modrinth") == "curseforge":
            self.btn_source_modrinth.setStyleSheet(inactive_qss)
            self.btn_source_curseforge.setStyleSheet(active_qss)
        else:
            self.btn_source_modrinth.setStyleSheet(active_qss)
            self.btn_source_curseforge.setStyleSheet(inactive_qss)

    def on_category_chip_clicked(self, cat_id, btn):
        if self.current_category == cat_id:
            return
        self.current_category = cat_id
        self.update_chip_styles()
        self.search()

    def update_chip_styles(self):
        if not hasattr(self, "category_chips"):
            return
        theme_key = _resolve_theme_key(self)
        active_qss = _themed_qss(
            """
            QPushButton {
                background-color: #171A2B;
                color: #F1F5F9;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 700;
                border: 1px solid rgba(139, 92, 246, 0.55);
                border-radius: 8px;
                padding: 0 12px;
            }
            """,
            theme_key,
        )
        inactive_qss = _themed_qss(
            """
            QPushButton {
                background-color: #111322;
                color: #94A3B8;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 600;
                border: 1px solid rgba(255, 255, 255, 0.07);
                border-radius: 8px;
                padding: 0 12px;
            }
            QPushButton:hover {
                background-color: #171A2B;
                border-color: rgba(139, 92, 246, 0.45);
                color: #F1F5F9;
            }
            """,
            theme_key,
        )
        for cat_id, btn in self.category_chips:
            btn.setStyleSheet(active_qss if cat_id == self.current_category else inactive_qss)

    def set_columns(self, cols):
        """cols: üst sınır (çekmece açıkken 3, kapalıyken 4); gerçek sütun sayısı genişliğe göre azalır."""
        if self.columns != cols:
            self.columns = cols
            self.reflow_grid()

    def _grid_cols(self):
        avail = self.scroll.viewport().width() if self.scroll.isVisible() else self.width()
        slot_w = self.SHADER_CARD_SLOT_WIDTH if self.project_type == "shader" else self.CARD_SLOT_WIDTH
        return max(1, min(self.columns, (avail + 14) // slot_w))

    def _apply_column_stretch(self, cols):
        for c in range(max(4, cols)):
            self.grid_layout.setColumnStretch(c, 1 if c < cols else 0)

    def reflow_grid(self):
        cols = self._grid_cols()
        self._shown_cols = cols
        while self.grid_layout.count():
            self.grid_layout.takeAt(0)
        self._apply_column_stretch(cols)
        for i, card in enumerate(self.cards):
            self.grid_layout.addWidget(card, i // cols, i % cols)

    def _update_responsive_layout(self):
        min_w = (
            self.FILTERS_ONE_ROW_WITH_TARGET_MIN_WIDTH
            if hasattr(self, "target_profile_combo")
            else self.FILTERS_ONE_ROW_MIN_WIDTH
        )
        if self.project_type == "shader":
            min_w -= 196 + 8  # loader filter is hidden there
        narrow = 0 < self.width() < min_w
        if narrow != self._filters_narrow:
            self._filters_narrow = narrow
            for cb in self._filters:
                self._top_row.removeWidget(cb)
                self._filter_row.removeWidget(cb)
                if narrow:
                    cb.setMaximumWidth(16777215)
                    self._filter_row.addWidget(cb, 1)
                else:
                    self._top_row.addWidget(cb)
            if not narrow:
                self.version_combo.setMaximumWidth(176)
                self.loader_combo.setMaximumWidth(196)
                self.sort_combo.setMaximumWidth(160)
            self._filter_row_host.setVisible(narrow)
            self.filter_bar.setFixedHeight(88 if narrow else 48)
        if self._grid_cols() != self._shown_cols:
            self.reflow_grid()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_responsive_layout()

    def clear_selection(self):
        if self.selected_card:
            self.selected_card.set_selected(False)
            self.selected_card = None

    def on_card_clicked(self, data, card):
        if self.selected_card == card:
            return
        if self.selected_card and self.selected_card != card:
            self.selected_card.set_selected(False)
        card.set_selected(True)
        self.selected_card = card
        payload = dict(data)
        payload["filter_version"] = self.get_active_version()
        payload["filter_loader"] = self.get_active_loader()
        if hasattr(self, "target_profile_combo"):
            target_pid = self.get_target_profile_id()
            if target_pid:
                payload["target_profile_id"] = target_pid
        self.item_selected.emit(payload)

    @staticmethod
    def _chip_labels(lang=None):
        return {
            None: tx("All", "Tümü", lang),
            "optimization": tx("FPS / Performance", "FPS / Performans", lang),
            "adventure": tx("Adventure && RPG", "Macera && RPG", lang),  # && shows a literal & on a QPushButton
            "technology": tx("Technology", "Teknoloji", lang),
            "lightweight": "Vanilla+",
        }

    def set_language(self, lang="tr"):
        self.lang = lang
        en = is_en(lang)
        self.search_input.setPlaceholderText(
            tx(f"Search {self.project_type}...", f"{self.project_type.capitalize()} ara...", lang)
        )
        if hasattr(self, "featured_banner"):
            self.featured_badge_lbl.setText(tx("PACK OF THE WEEK", "HAFTANIN PAKETİ", lang))
            self.featured_detail_btn.setText(tx("Details", "Detay", lang))
            if self._featured_pack:
                dl = self._featured_pack.get("downloads") or 0
                if dl:
                    self.featured_dl_lbl.setText(f"{format_number(dl)} {tx('downloads', 'indirme', lang)}")
            else:
                self.featured_title_lbl.setText(tx("Loading...", "Yükleniyor...", lang))
        if hasattr(self, "target_profile_combo"):
            self.refresh_target_profiles(sync_filters=False)
        if hasattr(self, "category_chips"):
            chip_map = self._chip_labels(lang)
            for cat_id, btn in self.category_chips:
                if cat_id in chip_map:
                    btn.setText(chip_map[cat_id])

        self.sort_combo.blockSignals(True)
        labels = ["Sort: Relevance", "Sort: Downloads", "Sort: Newest", "Sort: Recently Updated"] if en else ["Sırala: İlgililik", "Sırala: İndirme", "Sırala: En Yeni", "Sırala: Güncellenen"]
        for i, txt in enumerate(labels):
            self.sort_combo.setItemText(i, txt)
        self.sort_combo.blockSignals(False)

        self.version_combo.blockSignals(True)
        self.version_combo.setItemText(0, tx("Version: Auto", "Sürüm: Otomatik", lang))
        self.version_combo.setItemText(1, tx("Version: All Versions", "Sürüm: Tüm Sürümler", lang))
        for i in range(2, self.version_combo.count()):
            v = self.version_combo.itemData(i)
            if v:
                self.version_combo.setItemText(i, tx(f"Version: {v}", f"Sürüm: {v}", lang))
        self.version_combo.blockSignals(False)

        self.loader_combo.blockSignals(True)
        self.loader_combo.setItemText(0, tx("Loader: Auto", "Yükleyici: Otomatik", lang))
        self.loader_combo.setItemText(1, tx("Loader: All", "Yükleyici: Tümü", lang))
        loader_names = {"forge": "Forge", "neoforge": "NeoForge", "fabric": "Fabric", "quilt": "Quilt"}
        for i in range(2, self.loader_combo.count()):
            l_key = self.loader_combo.itemData(i)
            l_disp = loader_names.get(l_key, str(l_key).capitalize())
            if l_key:
                self.loader_combo.setItemText(i, tx(f"Loader: {l_disp}", f"Yükleyici: {l_disp}", lang))
        self.loader_combo.blockSignals(False)

        self._render_page_bar()
        for card in getattr(self, "cards", []):
            if hasattr(card, "set_language"):
                card.set_language(lang)

    def get_active_loader(self):
        if hasattr(self, "loader_combo"):
            selected = self.loader_combo.currentData()
            if selected == "all":
                return None
            elif selected != "detect":
                return selected

        if self.project_type == "shader":
            return None

        _, pdata = self.get_target_profile()
        if isinstance(pdata, dict):
            _, ldr = _extract_profile_meta(pdata, self.window())
            if ldr:
                return ldr

        window = self.window()
        loader = getattr(window, "active_profile_loader", None)
        if loader:
            return loader
        if hasattr(window, "get_active_profile_loader"):
            return window.get_active_profile_loader()
        return None

    def refresh_if_needed(self):
        if self.project_type == "modpack":
            self.load_featured_pack()
        if hasattr(self, "target_profile_combo"):
            self.refresh_target_profiles(sync_filters=False)
        v = self.get_active_version()
        ldr = self.get_active_loader()
        if self.current_version != v or getattr(self, "current_loader", None) != ldr or len(self.cards) == 0:
            self.search()
        else:
            self.refresh_installed_badges()

    def on_text_changed(self, text):
        self.search_timer.start(500)

    def get_active_version(self):
        if hasattr(self, "version_combo"):
            selected = self.version_combo.currentData()
            if selected == "all":
                return None
            elif selected != "detect":
                return selected

        _, pdata = self.get_target_profile()
        if isinstance(pdata, dict):
            ver, _ = _extract_profile_meta(pdata, self.window())
            if ver:
                return ver

        window = self.window()
        if hasattr(window, "active_profile_version"):
            version = window.active_profile_version
            if not version:
                return None
            from mc_versions import extract_base_version
            extracted = extract_base_version(version, default=None)
            if extracted:
                return extracted
            match = re.search(r"(?<![\d\.])(1\.(?:[7-9]|\d{2})(?:\.\d+)?)(?![\d\.])", str(version))
            if match:
                return match.group(1)
            return version
        return None

    PAGE_SIZE = 24

    def _render_page_bar(self):
        """‹ 1 … 4 5 [6] 7 8 … 20 › under the grid; hidden when everything fits on one page."""
        while self.page_bar_row.count():
            w = self.page_bar_row.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        last = (self._total_hits - 1) // self.PAGE_SIZE
        self.page_bar.setVisible(last > 0)
        if last <= 0:
            return
        qss = _themed_qss(
            "QPushButton { background: #111322; color: #94A3B8; border: 1px solid rgba(255, 255, 255, 0.07);"
            " border-radius: 8px; padding: 0 8px; font-family: 'Segoe UI', sans-serif; font-size: 13px; font-weight: 600; }"
            "QPushButton:hover, QPushButton:focus { border-color: rgba(139, 92, 246, 0.45); color: #F1F5F9; }"
            "QPushButton:checked { background: #171A2B; color: #F1F5F9; border-color: #A855F7; }"
            "QPushButton:disabled { color: #3B4256; }",
            _resolve_theme_key(self),
        )

        def add(text, page, name):
            btn = QPushButton(text, self.page_bar)
            btn.setStyleSheet(qss)
            btn.setFixedHeight(34)
            btn.setMinimumWidth(36)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setAccessibleName(name)
            btn.setEnabled(0 <= page <= last)
            btn.clicked.connect(lambda checked=False: self.search(page))
            self.page_bar_row.addWidget(btn)
            return btn

        lang = self.lang
        add("‹", self._page - 1, tx("Previous page", "Önceki sayfa", lang))
        previous = -1
        for page in sorted({0, last, *range(max(0, self._page - 2), min(last, self._page + 2) + 1)}):
            if page > previous + 1:
                gap = QLabel("…", self.page_bar)
                gap.setStyleSheet("color: #64748B; background: transparent; border: none;")
                self.page_bar_row.addWidget(gap)
            btn = add(str(page + 1), page, tx(f"Page {page + 1}", f"Sayfa {page + 1}", lang))
            btn.setCheckable(True)
            btn.setChecked(page == self._page)
            previous = page
        add("›", self._page + 1, tx("Next page", "Sonraki sayfa", lang))

    def _populate_from_cache(self, cache_key):
        hit = _MODRINTH_CACHE.get(cache_key)
        if not hit or time.time() - hit[0] >= _MODRINTH_CACHE_TTL:
            return False
        # invalidate any in-flight request so it can't overwrite these results when it lands
        self._search_epoch = getattr(self, "_search_epoch", 0) + 1
        self._search_thread = None
        self.populate(hit[1])
        return True

    def search(self, page=0):
        """Any new query/filter starts at the first page; only the page numbers pass another one."""
        self._page = page
        if page == 0:
            self._total_hits = 0
        self.scroll.verticalScrollBar().setValue(0)
        query = self.search_input.text().strip()
        source = getattr(self, "current_source", "modrinth")
        catalog = DEFAULT_CURSEFORGE_CATALOG if source == "curseforge" else DEFAULT_CATALOG
        version = self.get_active_version()
        loader = self.get_active_loader()
        sort_index = self.sort_combo.currentData() if hasattr(self, "sort_combo") else "relevance"
        self.current_version, self.current_loader = version, loader  # what the cards on show were asked for
        cache_key = (source, self.project_type, query, sort_index, version, loader, self.current_category, page)
        if self._populate_from_cache(cache_key):
            return

        self.clear_grid()
        loading_lbl = QLabel(tx("Loading...", "Yükleniyor..."), parent=self.grid_container)
        loading_lbl.setAlignment(Qt.AlignCenter)
        loading_lbl.setStyleSheet("font-family: 'Segoe UI', sans-serif; color: #94A3B8; font-size: 13px; font-weight: 600; margin-top: 40px; background: transparent; border: none;")
        self.grid_layout.addWidget(loading_lbl, 0, 0, 1, self.columns)

        if not hasattr(self, "_search_threads"):
            self._search_threads = []

        self._search_threads = [t for t in self._search_threads if t.isRunning()]

        thread = ModrinthSearchThread(query, self.project_type, sort_index, self.PAGE_SIZE, version, loader, self.current_category,
                                      catalog=catalog, offset=page * self.PAGE_SIZE)
        thread._cache_key = cache_key
        self._search_epoch = getattr(self, "_search_epoch", 0) + 1
        thread._search_epoch = self._search_epoch
        thread.search_finished.connect(self.on_search_finished)
        self._search_threads.append(thread)
        _track_browser_thread(thread)
        self._search_thread = thread
        thread.start()

    def on_search_finished(self, results):
        sender = self.sender()
        if hasattr(self, "_search_thread") and sender != self._search_thread:
            return
        if hasattr(self, "_search_epoch") and getattr(sender, "_search_epoch", None) != self._search_epoch:
            return

        if results is None or not results:
            self.clear_grid()
            if results is None:
                msg = tx("Failed to load items, check your internet connection.", "İçerikler yüklenemedi, internet bağlantınızı kontrol edin.")
            else:
                msg = tx("No results found.", "Sonuç bulunamadı.")
            error_lbl = QLabel(msg, parent=self.grid_container)
            error_lbl.setAlignment(Qt.AlignCenter)
            error_lbl.setStyleSheet("font-family: 'Segoe UI', sans-serif; color: #F87171; font-size: 13px; font-weight: 600; margin-top: 40px; background: transparent; border: none;")
            self.grid_layout.addWidget(error_lbl, 0, 0, 1, self.columns)
            self._render_page_bar()  # a failed page can be retried, or left for another one
            return

        cache_key = getattr(sender, "_cache_key", None)
        if cache_key and results:
            if len(_MODRINTH_CACHE) >= 120:
                first_k = next(iter(_MODRINTH_CACHE), None)
                if first_k:
                    _MODRINTH_CACHE.pop(first_k, None)
            _MODRINTH_CACHE[cache_key] = (time.time(), results)

        self.populate(results)

    def clear_grid(self):
        self._populate_token = getattr(self, "_populate_token", 0) + 1
        self.page_bar.hide()
        had_selection = self.selected_card is not None
        if self.selected_card:
            self.selected_card.set_selected(False)
            self.selected_card = None
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                w = item.widget()
                w.hide()
                w.deleteLater()
        self.cards = []
        if self.columns != 4:
            self.columns = 4
        for c in range(max(4, self.columns)):
            self.grid_layout.setColumnStretch(c, 1 if c < self.columns else 0)
        if had_selection:
            self.selection_cleared.emit()

    def populate(self, results):
        self.clear_grid()
        self.cards = []
        self.selected_card = None
        cols = self._grid_cols()
        self._shown_cols = cols
        self._apply_column_stretch(cols)

        self._total_hits = getattr(results, "total", len(results))
        self._render_page_bar()

        if not results:
            return

        installed_tokens = self._get_installed_tokens()
        self._populate_token = getattr(self, "_populate_token", 0) + 1
        curr_token = self._populate_token

        def render_chunk(start_idx):
            if getattr(self, "_populate_token", 0) != curr_token:
                return
            end_idx = min(start_idx + 6, len(results))
            for i in range(start_idx, end_idx):
                raw = results[i]
                data = dict(raw) if isinstance(raw, dict) else raw
                if isinstance(data, dict):
                    if not data.get("project_type"):
                        data["project_type"] = self.project_type
                    if self.project_type in ("mod", "shader"):
                        data["is_installed"] = is_project_installed(data, installed_tokens, self.project_type)
                card = CardWidget(data, parent=self.grid_container, lang=getattr(self, "lang", "tr"))
                if self._active_theme:
                    card.set_theme(self._active_theme)
                card.clicked.connect(lambda d=data, c=card: self.on_card_clicked(d, c))
                if hasattr(card, "update_clicked"):
                    card.update_clicked.connect(self.update_item_requested.emit)
                self.cards.append(card)
                now_cols = self._shown_cols  # a resize between two chunks reflows the grid
                self.grid_layout.addWidget(card, i // now_cols, i % now_cols)
            self.refresh_update_buttons()
            if end_idx < len(results):
                QTimer.singleShot(10, lambda: render_chunk(end_idx))

        render_chunk(0)


__all__ = [
    "DetailPanel",
    "ModrinthBrowser",
    "_MODRINTH_CACHE",
    "_MODRINTH_CACHE_TTL",
    "_FEATURED_PACK_CACHE",
    "_FEATURED_PACK_CACHE_TTL",
    "select_featured_packs",
    "scan_installed_entries",
    "is_project_installed",
]
