from PySide6.QtWidgets import (QVBoxLayout, QHBoxLayout, QLabel, QFrame, QPushButton, QSizePolicy)
from PySide6.QtCore import Qt, Signal, QThread, QEvent, QSize
from PySide6.QtGui import QPixmap, QImage, QPainter, QPainterPath
from net import requests
from i18n import tx


_LOADER_META = {
    "neoforge": ("NeoForge", "#22D3EE"),
    "fabric": ("Fabric", "#6EE7B7"),
    "forge": ("Forge", "#FDBA74"),
    "quilt": ("Quilt", "#C4B5FD"),
    "iris": ("Iris", "#22D3EE"),
    "optifine": ("OptiFine", "#CBD5E1"),
    "vanilla": ("Vanilla", "#CBD5E1"),
    "canvas": ("Canvas", "#CBD5E1"),
}

_MOD_LOADERS = ("neoforge", "fabric", "forge", "quilt")
_SHADER_LOADERS = ("iris", "optifine", "canvas", "vanilla")


def _extract_loaders(data, is_shader=False):
    raw = []
    for key in ("loaders", "categories", "display_categories"):
        vals = data.get(key) or []
        if isinstance(vals, (list, tuple)):
            raw.extend(vals)
    target_order = _SHADER_LOADERS if is_shader else _MOD_LOADERS
    lower_set = {str(v).strip().lower() for v in raw if v}
    found = []
    for key in target_order:
        if key in lower_set:
            found.append(_LOADER_META[key])
    return found


def _preview_url_for_card(data, is_shader=False):
    if is_shader:
        fg = data.get("featured_gallery")
        if isinstance(fg, str) and fg.strip():
            return fg.strip()
        gallery = data.get("gallery") or []
        if isinstance(gallery, list) and gallery:
            first = gallery[0]
            if isinstance(first, str) and first.strip():
                return first.strip()
            if isinstance(first, dict):
                u = first.get("url") or first.get("raw_url")
                if isinstance(u, str) and u.strip():
                    return u.strip()
    icon = data.get("icon_url")
    return icon.strip() if isinstance(icon, str) and icon.strip() else ""


def _render_rounded_pixmap(pixmap, target_size, radius=8, cover=False):
    if pixmap is None or pixmap.isNull():
        return pixmap
    w = max(1, target_size.width())
    h = max(1, target_size.height())
    if cover:
        scaled = pixmap.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x = max(0, (scaled.width() - w) // 2)
        y = max(0, (scaled.height() - h) // 2)
        cropped = scaled.copy(x, y, w, h)
    else:
        cropped = pixmap.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        w, h = cropped.width(), cropped.height()

    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    path = QPainterPath()
    path.addRoundedRect(0, 0, w, h, radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return out


def _chip_style(color="#CBD5E1", mono=True):
    fam = "'Consolas', monospace" if mono else "'Segoe UI', sans-serif"
    return (
        f"font-family: {fam};"
        f"font-size: 11px;"
        f"font-weight: 600;"
        f"color: {color};"
        f"background-color: #171A2B;"
        f"border: 1px solid rgba(255, 255, 255, 0.07);"
        f"border-radius: 6px;"
        f"padding: 2px 7px;"
    )


def elide_lines(text, fm, width, max_lines=2):
    """Metni kelime sınırlarından en fazla max_lines satıra böler; taşan son satır '…' ile biter."""
    words = (text or "").split()
    if not words or width <= 0:
        return text or ""
    lines, cur = [], ""
    for i, word in enumerate(words):
        cand = f"{cur} {word}" if cur else word
        if not cur or fm.horizontalAdvance(cand) <= width:
            cur = cand
            continue
        if len(lines) >= max_lines - 1:  # last allowed line: elide everything left (max_lines=1 too)
            lines.append(fm.elidedText(" ".join([cur] + words[i:]), Qt.ElideRight, width))
            return "\n".join(lines)
        lines.append(fm.elidedText(cur, Qt.ElideRight, width))
        cur = word
    lines.append(fm.elidedText(cur, Qt.ElideRight, width))
    return "\n".join(lines)

def format_number(val):
    if not val:
        return "0"
    try:
        val = int(val)
    except (ValueError, TypeError):
        return str(val)
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}M"
    elif val >= 1_000:
        return f"{val / 1_000:.1f}K"
    return str(val)

_ICON_CACHE = {}
_PIXMAP_CACHE = {}
_MAX_CACHE_SIZE = 300
_MAX_CONCURRENT_ICON_THREADS = 6
_PENDING_ICON_QUEUE = []
_IN_FLIGHT_REQUESTS = {}

def _cache_icon(url, data_bytes):
    if not url or not data_bytes:
        return
    if len(_ICON_CACHE) >= _MAX_CACHE_SIZE:
        try:
            first_key = next(iter(_ICON_CACHE))
            del _ICON_CACHE[first_key]
            _PIXMAP_CACHE.pop(first_key, None)
        except (StopIteration, KeyError):
            pass
    _ICON_CACHE[url] = data_bytes

def _process_icon_queue():
    while _PENDING_ICON_QUEUE and len(CardWidget._active_threads) < _MAX_CONCURRENT_ICON_THREADS:
        item = _PENDING_ICON_QUEUE.pop(0)
        scale_to = 44
        if isinstance(item, tuple):
            if len(item) == 3:
                card_ref, url, scale_to = item
            else:
                card_ref, url = item
            req_key = (url, scale_to)
            if card_ref is not None:
                if req_key not in _IN_FLIGHT_REQUESTS:
                    _IN_FLIGHT_REQUESTS[req_key] = []
                _IN_FLIGHT_REQUESTS[req_key].append(card_ref)
        else:
            url = item
            req_key = (url, scale_to)

        if not url:
            continue

        cache_key = url if scale_to <= 44 else (url, scale_to)
        if cache_key in _PIXMAP_CACHE or url in _ICON_CACHE:
            refs = _IN_FLIGHT_REQUESTS.pop(req_key, [])
            if scale_to <= 44:
                refs += _IN_FLIGHT_REQUESTS.pop(url, [])
            cached_pix = _PIXMAP_CACHE.get(cache_key)
            cached_data = _ICON_CACHE.get(url)
            val = cached_pix if cached_pix is not None else cached_data
            for ref in refs:
                c = ref() if hasattr(ref, "__call__") else ref
                if c:
                    try:
                        c.set_icon(val)
                    except (RuntimeError, Exception):
                        pass
            continue

        thread = ImageLoaderThread(url)
        CardWidget._active_threads.add(thread)

        thread.scale_to = scale_to

        def _on_loaded(data, image, u=url, rk=req_key, ck=cache_key, sc=scale_to):
            _cache_icon(u, data)
            scaled = None
            try:
                if not image.isNull():  # decoded + scaled in the loader thread
                    scaled = QPixmap.fromImage(image)
                    if len(_PIXMAP_CACHE) >= _MAX_CACHE_SIZE:
                        first_k = next(iter(_PIXMAP_CACHE), None)
                        if first_k:
                            _PIXMAP_CACHE.pop(first_k, None)
                    _PIXMAP_CACHE[ck] = scaled
            except Exception:
                pass
            refs = _IN_FLIGHT_REQUESTS.pop(rk, [])
            if sc <= 44:
                refs += _IN_FLIGHT_REQUESTS.pop(u, [])
            for ref in refs:
                c = ref() if hasattr(ref, "__call__") else ref
                if c:
                    try:
                        c.set_icon(scaled if scaled is not None else data)
                    except (RuntimeError, Exception):
                        pass

        def _on_finished(th=thread, rk=req_key, u=url, sc=scale_to):
            CardWidget._active_threads.discard(th)
            _IN_FLIGHT_REQUESTS.pop(rk, None)
            if sc <= 44:
                _IN_FLIGHT_REQUESTS.pop(u, None)
            _process_icon_queue()

        thread.loaded_image.connect(_on_loaded)
        thread.finished.connect(_on_finished)
        thread.start()

_ICON_SESSION = None


def _icon_session():
    """Shared session: icon requests reuse TLS connections instead of a new handshake each."""
    global _ICON_SESSION
    if _ICON_SESSION is None:
        from version_info import __version__
        _ICON_SESSION = requests.Session()
        _ICON_SESSION.headers["User-Agent"] = f"VegaLauncher/{__version__}"
        adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=_MAX_CONCURRENT_ICON_THREADS + 2)
        _ICON_SESSION.mount("https://", adapter)
    return _ICON_SESSION


class ImageLoaderThread(QThread):
    loaded = Signal(bytes)
    loaded_with_url = Signal(str, bytes)
    loaded_image = Signal(bytes, QImage)  # bytes + decoded image scaled to scale_to (QImage is thread-safe)
    scale_to = 0

    def __init__(self, url):
        super().__init__()
        self.url = url

    def run(self):
        try:
            resp = _icon_session().get(self.url, timeout=7)
            if resp.status_code == 200:
                data = resp.content
                self.loaded.emit(data)
                self.loaded_with_url.emit(self.url, data)
                if self.scale_to:
                    img = QImage()
                    if img.loadFromData(data):
                        img = img.scaled(self.scale_to, self.scale_to, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    self.loaded_image.emit(data, img)
        except Exception:
            pass

class CardWidget(QFrame):
    clicked = Signal(object)
    update_clicked = Signal(object)
    _active_threads = set()
    
    def __init__(self, data, parent=None, lang=None):
        super().__init__(parent, Qt.Widget)
        self.setWindowFlags(Qt.Widget)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.data = data or {}
        if lang is None:
            lang = "tr"
            p = parent
            while p is not None:
                if hasattr(p, "lang"):
                    lang = p.lang
                    break
                if hasattr(p, "settings") and isinstance(p.settings, dict):
                    lang = p.settings.get("language", "tr")
                    break
                p = p.parent() if hasattr(p, "parent") and callable(p.parent) else None
        self.lang = lang
        self.setObjectName("ModpackCard")
        self.setMinimumWidth(210)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.img_thread = None
        self.is_selected = False
        self.is_hovered = False
        self._active_theme = None
        self._raw_preview_pixmap = None
        self.cat_pills = []
        self.loader_pills = []
        self.destroyed.connect(lambda obj=None: self.cleanup())

        pt = (self.data.get("project_type") or "").lower()
        self._is_shader = "shader" in pt
        self._is_mod = pt == "mod"
        self._preview_url = _preview_url_for_card(self.data, self._is_shader)

        raw_title = self.data.get("title", tx("Untitled", "İsimsiz", lang)) or ""
        self._raw_title = raw_title
        self.setToolTip(raw_title)

        author = self.data.get("author") or ""
        downloads = self.data.get("downloads") or 0
        follows = self.data.get("follows") or 0
        versions = self.data.get("versions") or []
        latest_version = str(versions[-1]) if versions else ""
        loaders = _extract_loaders(self.data, is_shader=self._is_shader)
        loader_names_lower = {name.lower() for name, _ in loaders}

        categories = self.data.get("categories") or []
        cat_name = ""
        for cat in categories:
            c_low = str(cat).strip().lower()
            if c_low not in ("modpack", "minecraft", "shader", "shaders") and c_low not in loader_names_lower:
                cat_name = str(cat).strip().capitalize()
                break
        if not cat_name and self.data.get("client_side") == "required":
            cat_name = "Client"

        self.update_btn = QPushButton(tx("Update", "Güncelle", lang), self)
        self.update_btn.setWindowFlags(Qt.Widget)
        self.update_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #171A2B;"
            "  color: #FBBF24;"
            "  font-family: 'Segoe UI', sans-serif;"
            "  font-size: 11px;"
            "  font-weight: 600;"
            "  border: 1px solid rgba(251, 191, 36, 0.45);"
            "  border-radius: 6px;"
            "  padding: 2px 8px;"
            "}"
            "QPushButton:hover {"
            "  background-color: #24212B;"
            "  border-color: #FBBF24;"
            "}"
        )
        self.update_btn.setVisible(False)
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.clicked.connect(
            lambda checked=False: self.update_clicked.emit(self.data) if hasattr(self, "update_clicked") else None
        )

        self.downloads_lbl = QLabel(format_number(downloads), self)
        self.downloads_lbl.setWindowFlags(Qt.Widget)
        self.downloads_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.downloads_lbl.setStyleSheet(
            "font-family: 'Consolas', monospace;"
            "font-size: 11px;"
            "font-weight: 600;"
            "color: #94A3B8;"
            "background: transparent;"
            "border: none;"
        )
        self.downloads_lbl.setToolTip(tx("Downloads", "İndirme", lang))

        self.follows_lbl = QLabel(format_number(follows), self)
        self.follows_lbl.setWindowFlags(Qt.Widget)
        self.follows_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.follows_lbl.setStyleSheet(
            "font-family: 'Consolas', monospace;"
            "font-size: 11px;"
            "font-weight: 600;"
            "color: #FBBF24;"
            "background: transparent;"
            "border: none;"
        )
        self.follows_lbl.setToolTip(tx("Followers", "Takipçi", lang))
        self.follows_lbl.hide()

        self.version_lbl = QLabel(latest_version, self)
        self.version_lbl.setWindowFlags(Qt.Widget)
        self.version_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.version_lbl.setStyleSheet(_chip_style("#CBD5E1", mono=True))
        self.version_lbl.setToolTip(tx("Minecraft version", "Minecraft sürümü", lang))
        if not latest_version:
            self.version_lbl.hide()

        self.is_installed = bool(self.data.get("is_installed", False))
        self.installed_badge = QLabel(tx("Installed", "Yüklü", lang), self)
        self.installed_badge.setWindowFlags(Qt.Widget)
        self.installed_badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.installed_badge.setObjectName("InstalledBadge")
        self.installed_badge.setStyleSheet(
            "font-family: 'Consolas', monospace;"
            "font-size: 11px;"
            "font-weight: 600;"
            "color: #10B981;"
            "background-color: #171A2B;"
            "border: 1px solid rgba(16, 185, 129, 0.38);"
            "border-radius: 6px;"
            "padding: 2px 7px;"
        )
        self.installed_badge.setVisible(self.is_installed)

        self.title = QLabel(raw_title, self)
        self.title.setWindowFlags(Qt.Widget)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.title.setObjectName("CardTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.title.installEventFilter(self)
        self.title.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif;"
            "font-size: 14px;"
            "font-weight: 700;"
            "color: #F1F5F9;"
            "background: transparent;"
            "border: none;"
        )
        self.title.ensurePolished()

        self.author_lbl = QLabel(author, self)
        self.author_lbl.setWindowFlags(Qt.Widget)
        self.author_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.author_lbl.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif;"
            "font-size: 12px;"
            "color: #94A3B8;"
            "font-weight: 500;"
            "background: transparent;"
            "border: none;"
        )
        self.author_lbl.setVisible(bool(author))

        desc_text = (self.data.get("description") or "").strip()
        self._raw_desc = desc_text
        self.desc = QLabel(desc_text, self)
        self.desc.setWindowFlags(Qt.Widget)
        self.desc.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.desc.setObjectName("CardSubtitle")
        self.desc.setWordWrap(True)
        self.desc.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.desc.installEventFilter(self)
        self.desc.setStyleSheet(
            "font-family: 'Segoe UI', sans-serif;"
            "font-size: 12px;"
            "color: #94A3B8;"
            "line-height: 1.4;"
            "background: transparent;"
            "border: none;"
        )
        self.desc.ensurePolished()
        self.desc.setMaximumHeight(2 * self.desc.fontMetrics().lineSpacing() + 4)

        self._meta_items = []
        self._optional_chips = []

        if self._is_shader:
            # Shader card: 16:9 preview on top, title + downloads, author, loader chips at bottom
            self._shader_body_height = 98
            self._preview_height = 136
            self.setFixedHeight(self._preview_height + self._shader_body_height)

            layout = QVBoxLayout(self)
            layout.setContentsMargins(10, 10, 10, 10)
            layout.setSpacing(10)

            self.icon_lbl = QLabel("", self)
            self.icon_lbl.setWindowFlags(Qt.Widget)
            self.icon_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.icon_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.icon_lbl.setFixedHeight(self._preview_height)
            self.icon_lbl.setAlignment(Qt.AlignCenter)
            self.icon_lbl.setStyleSheet(
                "background-color: #161B2C;"
                "border: 1px solid rgba(255, 255, 255, 0.06);"
                "border-radius: 8px;"
            )
            self.icon_lbl.installEventFilter(self)
            layout.addWidget(self.icon_lbl)

            body = QVBoxLayout()
            body.setContentsMargins(4, 0, 4, 2)
            body.setSpacing(4)

            self.title.setMaximumHeight(self.title.fontMetrics().lineSpacing() + 4)
            title_row = QHBoxLayout()
            title_row.setSpacing(8)
            title_row.addWidget(self.title, 1)
            title_row.addWidget(self.update_btn)
            title_row.addWidget(self.downloads_lbl)
            body.addLayout(title_row)
            body.addWidget(self.author_lbl)

            self.desc.hide()
            body.addStretch(1)

            stats_row = QHBoxLayout()
            stats_row.setSpacing(6)
            stats_row.setAlignment(Qt.AlignVCenter)

            for lbl_txt, color in loaders[:2]:
                chip = QLabel(lbl_txt, self)
                chip.setWindowFlags(Qt.Widget)
                chip.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                chip.setStyleSheet(_chip_style(color, mono=True))
                stats_row.addWidget(chip)
                self.loader_pills.append(chip)
                self._meta_items.append((chip, None))

            if not loaders and latest_version:
                stats_row.addWidget(self.version_lbl)
                self._meta_items.append((self.version_lbl, None))
            else:
                self.version_lbl.hide()

            if not loaders and not latest_version and cat_name:
                self.cat_pill = QLabel(cat_name, self)
                self.cat_pill.setWindowFlags(Qt.Widget)
                self.cat_pill.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                self.cat_pill.setStyleSheet(_chip_style("#CBD5E1", mono=False))
                self.cat_pills.append(self.cat_pill)
                stats_row.addWidget(self.cat_pill)
                self._meta_items.append((self.cat_pill, None))

            self._meta_spacing = stats_row.spacing()
            stats_row.addStretch()
            stats_row.addWidget(self.installed_badge)
            self._meta_items.append((self.installed_badge, None))
            body.addLayout(stats_row)
            layout.addLayout(body, 1)
        else:
            # Modpack & Mod card: obsidian surface, header icon + title/author, 2-line desc, bottom chips + Consolas downloads
            icon_sz = 40 if self._is_mod else 46
            self.setFixedHeight(150 if self._is_mod else 158)

            layout = QVBoxLayout(self)
            layout.setContentsMargins(14, 14, 14, 14)
            layout.setSpacing(8)

            header_layout = QHBoxLayout()
            header_layout.setSpacing(10)
            header_layout.setAlignment(Qt.AlignVCenter)

            monogram = raw_title.strip()[:1].upper() if raw_title.strip() else ""
            self._monogram = monogram

            self.icon_lbl = QLabel(monogram, self)
            self.icon_lbl.setWindowFlags(Qt.Widget)
            self.icon_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.icon_lbl.setFixedSize(icon_sz, icon_sz)
            self.icon_lbl.setAlignment(Qt.AlignCenter)
            self.icon_lbl.setStyleSheet(
                "background-color: #171A2B;"
                "border: 1px solid rgba(255, 255, 255, 0.08);"
                "border-radius: 10px;"
                "color: #E2E8F0;"
                "font-family: 'Segoe UI', sans-serif;"
                "font-size: 16px;"
                "font-weight: 800;"
            )
            header_layout.addWidget(self.icon_lbl)

            title_box = QVBoxLayout()
            title_box.setSpacing(2)
            title_box.setAlignment(Qt.AlignVCenter)
            self.title.setMaximumHeight(2 * self.title.fontMetrics().lineSpacing() + 2)
            title_box.addWidget(self.title)
            title_box.addWidget(self.author_lbl)
            header_layout.addLayout(title_box, 1)
            header_layout.addWidget(self.update_btn)
            layout.addLayout(header_layout)

            layout.addWidget(self.desc)
            layout.addStretch(1)

            stats_row = QHBoxLayout()
            stats_row.setSpacing(6)
            stats_row.setAlignment(Qt.AlignVCenter)

            if loaders:
                lbl_txt, color = loaders[0]
                chip = QLabel(lbl_txt, self)
                chip.setWindowFlags(Qt.Widget)
                chip.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                chip.setStyleSheet(_chip_style(color, mono=True))
                stats_row.addWidget(chip)
                self.loader_pills.append(chip)
                self._meta_items.append((chip, None))

            if self._is_mod and cat_name:
                self.cat_pill = QLabel(cat_name, self)
                self.cat_pill.setWindowFlags(Qt.Widget)
                self.cat_pill.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                self.cat_pill.setStyleSheet(_chip_style("#CBD5E1", mono=False))
                self.cat_pills.append(self.cat_pill)
                stats_row.addWidget(self.cat_pill)
                self._meta_items.append((self.cat_pill, None))
                self._optional_chips.append(self.cat_pill)
                self.version_lbl.hide()
            elif latest_version:
                stats_row.addWidget(self.version_lbl)
                self._meta_items.append((self.version_lbl, None))
                self._optional_chips.append(self.version_lbl)
            elif cat_name:
                self.cat_pill = QLabel(cat_name, self)
                self.cat_pill.setWindowFlags(Qt.Widget)
                self.cat_pill.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                self.cat_pill.setStyleSheet(_chip_style("#CBD5E1", mono=False))
                self.cat_pills.append(self.cat_pill)
                stats_row.addWidget(self.cat_pill)
                self._meta_items.append((self.cat_pill, None))
                self._optional_chips.append(self.cat_pill)

            stats_row.addStretch(1)
            stats_row.addWidget(self.downloads_lbl)
            self._meta_items.append((self.downloads_lbl, None))
            stats_row.addWidget(self.installed_badge)
            self._meta_items.append((self.installed_badge, None))
            self._meta_spacing = stats_row.spacing()
            layout.addLayout(stats_row)

        # Load Icon / Shader 16:9 Preview
        load_url = self._preview_url
        if load_url:
            scale_to = 480 if self._is_shader else 44
            cache_key = load_url if scale_to <= 44 else (load_url, scale_to)
            req_key = (load_url, scale_to)
            if cache_key in _PIXMAP_CACHE:
                self.set_icon(_PIXMAP_CACHE[cache_key])
            elif load_url in _ICON_CACHE:
                self.set_icon(_ICON_CACHE[load_url])
            elif req_key in _IN_FLIGHT_REQUESTS:
                import weakref
                _IN_FLIGHT_REQUESTS[req_key].append(weakref.ref(self))
            else:
                import weakref
                _IN_FLIGHT_REQUESTS[req_key] = [weakref.ref(self)]
                _PENDING_ICON_QUEUE.append((None, load_url, scale_to))
                _process_icon_queue()

        self._update_style()

    def set_installed(self, installed: bool):
        self.is_installed = bool(installed)
        if hasattr(self, "installed_badge") and self.installed_badge:
            self.installed_badge.setVisible(self.is_installed)

    def set_language(self, lang="tr"):
        self.lang = lang
        if hasattr(self, "update_btn"):
            self.update_btn.setText(tx("Update", "Güncelle", lang))
        if hasattr(self, "installed_badge"):
            self.installed_badge.setText(tx("Installed", "Yüklü", lang))
        if hasattr(self, "downloads_lbl"):
            self.downloads_lbl.setToolTip(tx("Downloads", "İndirme", lang))
        if hasattr(self, "follows_lbl"):
            self.follows_lbl.setToolTip(tx("Followers", "Takipçi", lang))
        if hasattr(self, "version_lbl"):
            self.version_lbl.setToolTip(tx("Minecraft version", "Minecraft sürümü", lang))
        if hasattr(self, "title") and not self.data.get("title"):
            self._raw_title = tx("Untitled", "İsimsiz", lang)
            self._relayout_title()

    def _relayout_title(self):
        max_lines = 1 if self._is_shader else 2
        self.title.setText(elide_lines(self._raw_title, self.title.fontMetrics(), self.title.width(), max_lines=max_lines))

    def _relayout_desc(self):
        width = self.desc.width()
        if not self._is_shader:
            self.desc.setText(elide_lines(self._raw_desc, self.desc.fontMetrics(), width))
        # Hide optional trailing chips if bottom row runs out of horizontal room
        optional = list(getattr(self, "_optional_chips", []))
        for item in optional:
            item.show()
        avail = max(width, self.width() - 28)
        def needed():
            ws = [item.sizeHint().width() for item, _ in self._meta_items if not item.isHidden()]
            return sum(ws) + self._meta_spacing * max(0, len(ws) - 1)
        for item in reversed(optional):
            if needed() <= avail:
                break
            item.hide()

    def _refresh_shader_preview(self):
        if not self._is_shader:
            return
        preview_w = max(160, self.width() - 20)
        target_h = max(118, min(180, round(preview_w * 9 / 16)))
        if target_h != self._preview_height:
            self._preview_height = target_h
            self.icon_lbl.setFixedHeight(target_h)
            self.setFixedHeight(target_h + self._shader_body_height)
        if self._raw_preview_pixmap is not None and not self._raw_preview_pixmap.isNull():
            sz = QSize(max(1, self.icon_lbl.width() or preview_w), self._preview_height)
            self.icon_lbl.setPixmap(_render_rounded_pixmap(self._raw_preview_pixmap, sz, radius=8, cover=True))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._is_shader:
            self._refresh_shader_preview()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "title", None) and event.type() == QEvent.Resize:
            self._relayout_title()
        elif obj is getattr(self, "desc", None) and event.type() == QEvent.Resize:
            self._relayout_desc()
        elif obj is getattr(self, "icon_lbl", None) and self._is_shader and event.type() == QEvent.Resize:
            if self._raw_preview_pixmap is not None and not self._raw_preview_pixmap.isNull():
                self.icon_lbl.setPixmap(
                    _render_rounded_pixmap(self._raw_preview_pixmap, self.icon_lbl.size(), radius=8, cover=True)
                )
        return super().eventFilter(obj, event)

    def _update_style(self):
        if self.is_selected:
            base = """
                #ModpackCard {
                    background-color: #171A2B;
                    border: 1px solid #A855F7;
                    border-radius: 12px;
                }
                #ModpackCard:hover {
                    background-color: #171A2B;
                    border: 1px solid #A855F7;
                    border-radius: 12px;
                }
                QLabel {
                    background: transparent;
                    border: none;
                }
            """
        else:
            base = """
                #ModpackCard {
                    background-color: #111322;
                    border: 1px solid rgba(255, 255, 255, 0.07);
                    border-radius: 12px;
                }
                #ModpackCard:hover {
                    background-color: #171A2B;
                    border: 1px solid rgba(139, 92, 246, 0.55);
                    border-radius: 12px;
                }
                QLabel {
                    background: transparent;
                    border: none;
                }
            """
        theme_key = getattr(self, "_active_theme", None)
        if not theme_key:
            try:
                win = self.window()
                if win and hasattr(win, "settings") and isinstance(win.settings, dict):
                    theme_key = win.settings.get("theme", "electric_amethyst")
            except Exception:
                theme_key = "electric_amethyst"

        if theme_key and theme_key != "electric_amethyst":
            import theme_manager
            themed = theme_manager.generate_theme_qss(base, theme_key)
            self.setStyleSheet(themed)
        else:
            self.setStyleSheet(base)
        if getattr(self, "_last_badged_theme", None) != (theme_key or "electric_amethyst"):
            self._update_accent_badges(theme_key or "electric_amethyst")
            self._last_badged_theme = theme_key or "electric_amethyst"

    def _update_accent_badges(self, theme_key="electric_amethyst"):
        # Cards use neutral obsidian borders/surfaces by default; only hover/selected uses theme accent.
        return

    def set_theme(self, theme_key: str):
        self._active_theme = theme_key
        self._update_style()

    def enterEvent(self, event):
        self.is_hovered = True
        try:
            super().enterEvent(event)
        except Exception:
            pass

    def leaveEvent(self, event):
        self.is_hovered = False
        try:
            super().leaveEvent(event)
        except Exception:
            pass

    def set_selected(self, selected: bool):
        self.is_selected = selected
        self._update_style()

    def set_icon(self, data_or_pixmap):
        try:
            if not (hasattr(self, "icon_lbl") and self.icon_lbl):
                return
            pixmap = None
            if isinstance(data_or_pixmap, QPixmap):
                pixmap = data_or_pixmap
            elif isinstance(data_or_pixmap, (bytes, bytearray)):
                pixmap = QPixmap()
                pixmap.loadFromData(data_or_pixmap)
                url = getattr(self, "_preview_url", None) or (getattr(self, "data", {}) or {}).get("icon_url")
                if url and not pixmap.isNull():
                    scale_to = 480 if self._is_shader else 44
                    cache_key = url if scale_to <= 44 else (url, scale_to)
                    if len(_PIXMAP_CACHE) >= _MAX_CACHE_SIZE:
                        first_k = next(iter(_PIXMAP_CACHE), None)
                        if first_k:
                            _PIXMAP_CACHE.pop(first_k, None)
                    _PIXMAP_CACHE[cache_key] = pixmap

            if pixmap is None or pixmap.isNull():
                return

            self.icon_lbl.setText("")
            if self._is_shader:
                self._raw_preview_pixmap = pixmap
                preview_w = max(160, self.icon_lbl.width() or (self.width() - 20))
                sz = QSize(preview_w, self._preview_height)
                self.icon_lbl.setPixmap(_render_rounded_pixmap(pixmap, sz, radius=8, cover=True))
            else:
                sz = self.icon_lbl.size()
                self.icon_lbl.setPixmap(_render_rounded_pixmap(pixmap, sz, radius=8, cover=True))
        except Exception:
            pass

    def cleanup(self):
        self.img_thread = None

    @classmethod
    def cleanup_all_threads(cls):
        global _PENDING_ICON_QUEUE, _IN_FLIGHT_REQUESTS
        _PENDING_ICON_QUEUE.clear()
        _IN_FLIGHT_REQUESTS.clear()
        from ui_components import park_thread
        for th in list(cls._active_threads):
            try:
                if th.isRunning() and not th.wait(500):
                    park_thread(th)  # blocked on HTTP; dropping it here destroyed a running QThread
            except Exception:
                pass
        cls._active_threads.clear()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not getattr(self, "is_selected", False):
            self.clicked.emit(self.data)
        super().mousePressEvent(event)
