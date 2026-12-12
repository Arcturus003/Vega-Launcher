from PySide6.QtWidgets import (QVBoxLayout, QHBoxLayout, QLabel, QFrame, QPushButton, QSizePolicy)
from PySide6.QtCore import Qt, Signal, QThread, QEvent
from PySide6.QtGui import QPixmap, QImage
from net import requests
from i18n import tx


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
        lines.append(fm.elidedText(cur, Qt.ElideRight, width))
        cur = word
        if len(lines) == max_lines - 1:
            rest = " ".join([cur] + words[i + 1:])
            lines.append(fm.elidedText(rest, Qt.ElideRight, width))
            return "\n".join(lines)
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
        if isinstance(item, tuple):
            card_ref, url = item
            if url not in _IN_FLIGHT_REQUESTS:
                _IN_FLIGHT_REQUESTS[url] = []
            _IN_FLIGHT_REQUESTS[url].append(card_ref)
        else:
            url = item

        if not url:
            continue

        if url in _PIXMAP_CACHE or url in _ICON_CACHE:
            refs = _IN_FLIGHT_REQUESTS.pop(url, [])
            cached_pix = _PIXMAP_CACHE.get(url)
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

        thread.scale_to = 38

        def _on_loaded(data, image, u=url):
            _cache_icon(u, data)
            scaled = None
            try:
                if not image.isNull():  # decoded + scaled in the loader thread
                    scaled = QPixmap.fromImage(image)
                    if len(_PIXMAP_CACHE) >= _MAX_CACHE_SIZE:
                        first_k = next(iter(_PIXMAP_CACHE), None)
                        if first_k:
                            _PIXMAP_CACHE.pop(first_k, None)
                    _PIXMAP_CACHE[u] = scaled
            except Exception:
                pass
            refs = _IN_FLIGHT_REQUESTS.pop(u, [])
            for ref in refs:
                c = ref() if hasattr(ref, "__call__") else ref
                if c:
                    try:
                        c.set_icon(scaled if scaled is not None else data)
                    except (RuntimeError, Exception):
                        pass

        def _on_finished(th=thread, u=url):
            CardWidget._active_threads.discard(th)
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
        self.data = data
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
        self.setFixedHeight(148)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.img_thread = None
        self.is_selected = False
        self.is_hovered = False
        self._active_theme = None
        self.cat_pills = []
        self.destroyed.connect(lambda obj=None: self.cleanup())
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        
        # Header (Icon + Title & Author + Version Badge)
        header_layout = QHBoxLayout()
        header_layout.setSpacing(8)
        header_layout.setAlignment(Qt.AlignVCenter)

        pt = (data.get("project_type") or "").lower()
        cats = [str(c).lower() for c in (data.get("categories") or [])]
        if "shader" in pt or any("shader" in c for c in cats):
            fallback_sym = ""
        elif "mod" in pt or any("mod" in c for c in cats):
            fallback_sym = ""
        else:
            fallback_sym = ""

        self.icon_lbl = QLabel(fallback_sym, self)
        self.icon_lbl.setWindowFlags(Qt.Widget)
        self.icon_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.icon_lbl.setFixedSize(40, 40)
        self.icon_lbl.setStyleSheet("background-color: rgba(139, 92, 246, 0.14); border: 1px solid rgba(139, 92, 246, 0.28); border-radius: 8px; font-size: 18px;")
        self.icon_lbl.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(self.icon_lbl)
        
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_box.setAlignment(Qt.AlignVCenter)
        
        raw_title = data.get("title", tx("Untitled", "İsimsiz")) or ""
        self._raw_title = raw_title

        self.title = QLabel(raw_title, self)
        self.title.setWindowFlags(Qt.Widget)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.title.setObjectName("CardTitle")
        # Satırları elide_lines koyar (genişliğe göre); etiket kendi genişliğini dayatmasın.
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.title.installEventFilter(self)
        self.title.setStyleSheet("""
            font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
            font-size: 13px;
            font-weight: 700;
            color: #F8FAFC;
            background: transparent;
            border: none;
            line-height: 1.25;
        """)
        # Başlık fare olaylarına şeffaf; tam başlık kartın tooltip'inde.
        self.setToolTip(raw_title)
        self.title.ensurePolished()
        # 2 satırlık başlık glifleri alttan kesilmesin.
        self.title.setMaximumHeight(2 * self.title.fontMetrics().lineSpacing() + 2)
        title_box.addWidget(self.title)
        
        author = data.get("author") or ""
        self.author_lbl = QLabel(f"by {author}" if author else "", self)
        self.author_lbl.setWindowFlags(Qt.Widget)
        self.author_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.author_lbl.setStyleSheet("""
            font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
            font-size: 11px;
            color: #94A3B8;
            font-weight: 500;
            background: transparent;
            border: none;
        """)
        self.author_lbl.setVisible(bool(author))
        title_box.addWidget(self.author_lbl)
        
        header_layout.addLayout(title_box, 1)

        self.update_btn = QPushButton(tx("Update", "Güncelle"), self)
        self.update_btn.setWindowFlags(Qt.Widget)
        self.update_btn.setStyleSheet("background: #D97706; color: white; font-weight: 700; border: none; border-radius: 4px; padding: 2px 6px; font-size: 10px;")
        self.update_btn.setVisible(False)
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.clicked.connect(lambda checked=False: self.update_clicked.emit(self.data) if hasattr(self, 'update_clicked') else None)
        header_layout.addWidget(self.update_btn)

        layout.addLayout(header_layout)
        
        # Desc
        desc_text = (data.get("description") or "").strip()
        self.desc = QLabel(desc_text, self)
        self.desc.setWindowFlags(Qt.Widget)
        self.desc.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.desc.setObjectName("CardSubtitle")
        self.desc.setWordWrap(True)
        self._raw_desc = desc_text
        self.desc.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.desc.installEventFilter(self)
        self.desc.setStyleSheet("font-size: 11px; color: #94A3B8; line-height: 1.3; background: transparent; border: none;")
        self.desc.ensurePolished()
        # 2 satıra elide edilir; 3. satır yarım görünmesin.
        self.desc.setMaximumHeight(2 * self.desc.fontMetrics().lineSpacing() + 2)
        layout.addWidget(self.desc)
        
        # Meta Row (Bottom): ⬇ indirme · takipçi(>0) · sürüm · kategori
        stats_row = QHBoxLayout()
        stats_row.setSpacing(8)
        stats_row.setAlignment(Qt.AlignVCenter)

        def _meta_label(text, color="#94A3B8"):
            lbl = QLabel(text, self)
            lbl.setWindowFlags(Qt.Widget)
            lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            lbl.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 500; background: transparent; border: none;")
            return lbl

        downloads = data.get("downloads") or 0
        self.downloads_lbl = _meta_label(f"⬇ {format_number(downloads)}")
        self.downloads_lbl.setToolTip(tx("Downloads", "İndirme"))

        follows = data.get("follows") or 0
        self.follows_lbl = _meta_label(format_number(follows), "#FBBF24")
        self.follows_lbl.setToolTip(tx("Followers", "Takipçi"))

        versions = data.get("versions") or []
        self.version_lbl = _meta_label(str(versions[-1]) if versions else "")
        self.version_lbl.setToolTip(tx("Minecraft version", "Minecraft sürümü"))

        categories = data.get("categories") or []
        cat_name = ""
        for cat in categories:
            if cat.lower() not in ("modpack", "minecraft"):
                cat_name = cat.capitalize()
                break
        if not cat_name and data.get("client_side") == "required":
            cat_name = "Client"

        items = [self.downloads_lbl]
        if follows > 0:
            items.append(self.follows_lbl)
        else:
            self.follows_lbl.hide()
        if versions:
            items.append(self.version_lbl)
        else:
            self.version_lbl.hide()
        if cat_name:
            self.cat_pill = _meta_label(cat_name)
            self.cat_pills.append(self.cat_pill)
            items.append(self.cat_pill)

        self._meta_items = []  # (label, öncesindeki ayraç)
        for idx, item in enumerate(items):
            sep = None
            if idx:
                sep = QLabel("·", self)
                sep.setStyleSheet("color: #475569; font-size: 11px; background: transparent; border: none;")
                stats_row.addWidget(sep)
            stats_row.addWidget(item)
            self._meta_items.append((item, sep))
        self._meta_spacing = stats_row.spacing()
        stats_row.addStretch()
        layout.addLayout(stats_row)
        
        # Load Icon
        icon_url = data.get("icon_url")
        if icon_url:
            if icon_url in _PIXMAP_CACHE:
                self.set_icon(_PIXMAP_CACHE[icon_url])
            elif icon_url in _ICON_CACHE:
                self.set_icon(_ICON_CACHE[icon_url])
            elif icon_url in _IN_FLIGHT_REQUESTS:
                import weakref
                _IN_FLIGHT_REQUESTS[icon_url].append(weakref.ref(self))
            else:
                import weakref
                _IN_FLIGHT_REQUESTS[icon_url] = [weakref.ref(self)]
                _PENDING_ICON_QUEUE.append(icon_url)
                _process_icon_queue()
            
        self._update_style()

    def set_language(self, lang="tr"):
        self.lang = lang
        if hasattr(self, "update_btn"):
            self.update_btn.setText(tx("Update", "Güncelle", lang))
        if hasattr(self, "title") and not self.data.get("title"):
            self._raw_title = tx("Untitled", "İsimsiz", lang)
            self._relayout_title()

    def _relayout_title(self):
        self.title.setText(elide_lines(self._raw_title, self.title.fontMetrics(), self.title.width()))

    def _relayout_desc(self):
        width = self.desc.width()
        self.desc.setText(elide_lines(self._raw_desc, self.desc.fontMetrics(), width))
        # Meta satırı sığmazsa önce kategori, sonra takipçi gizlenir (indirme + sürüm kalır).
        optional = [m for m in self._meta_items if m[0] in (getattr(self, "cat_pill", None), self.follows_lbl)]
        for item, sep in optional:
            item.show()
            if sep:
                sep.show()
        def needed():
            ws = []
            for item, sep in self._meta_items:
                if item.isHidden():
                    continue
                ws.append(item.sizeHint().width())
                if sep:
                    ws.append(sep.sizeHint().width())
            return sum(ws) + self._meta_spacing * max(0, len(ws) - 1)
        for item, sep in reversed(optional):
            if needed() <= width:
                break
            item.hide()
            if sep:
                sep.hide()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "title", None) and event.type() == QEvent.Resize:
            self._relayout_title()
        elif obj is getattr(self, "desc", None) and event.type() == QEvent.Resize:
            self._relayout_desc()
        return super().eventFilter(obj, event)

    def _update_style(self):
        if self.is_selected:
            base = """
                #ModpackCard {
                    background-color: #2B1D42;
                    border: 2px solid #C084FC;
                    border-radius: 8px;
                }
                #ModpackCard:hover {
                    background-color: #2B1D42;
                    border: 2px solid #C084FC;
                }
                QLabel {
                    background: transparent;
                    border: none;
                }
            """
        else:
            base = """
                #ModpackCard {
                    background-color: #1A1A1E;
                    border: 1px solid #282830;
                    border-top: 1px solid #34343E;
                    border-bottom: 2px solid #141416;
                    border-radius: 8px;
                }
                #ModpackCard:hover {
                    background-color: #212128;
                    border: 1px solid #3C3C48;
                    border-top: 1px solid #484856;
                    border-bottom: 2px solid #141416;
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
        try:
            import theme_manager
            t = theme_manager.get_theme(theme_key)
            r, g, b = t["rgb"]
            glow = t["glow"]
            prim_light = t["primary_light"]
            if hasattr(self, "icon_lbl") and self.icon_lbl:
                self.icon_lbl.setStyleSheet(f"background-color: rgba({r}, {g}, {b}, 0.15); border: 1px solid rgba({r}, {g}, {b}, 0.25); border-radius: 10px;")
            if hasattr(self, "cat_pills") and self.cat_pills:
                for pill in self.cat_pills:
                    pill.setStyleSheet(f"color: {prim_light}; font-size: 10px; font-weight: 600; background: rgba({r}, {g}, {b}, 0.15); border: 1px solid rgba({r}, {g}, {b}, 0.25); border-radius: 5px; padding: 1px 5px;")
        except Exception:
            pass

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
            if hasattr(self, 'icon_lbl') and self.icon_lbl:
                if isinstance(data_or_pixmap, QPixmap):
                    self.icon_lbl.setPixmap(data_or_pixmap)
                elif isinstance(data_or_pixmap, (bytes, bytearray)):
                    pixmap = QPixmap()
                    pixmap.loadFromData(data_or_pixmap)
                    scaled = pixmap.scaled(self.icon_lbl.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    self.icon_lbl.setPixmap(scaled)
                    url = (getattr(self, "data", {}) or {}).get("icon_url")
                    if url:
                        if len(_PIXMAP_CACHE) >= _MAX_CACHE_SIZE:
                            first_k = next(iter(_PIXMAP_CACHE), None)
                            if first_k:
                                _PIXMAP_CACHE.pop(first_k, None)
                        _PIXMAP_CACHE[url] = scaled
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
