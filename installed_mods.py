from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget)
from PySide6.QtCore import Qt, Signal, QThread, QSize
from PySide6.QtGui import QImage
import os
import re

from ui_components import safe_open_path, ui_icon
from i18n import tx, is_en

_RE_LOADER = re.compile(r'(?:[-_+](fabric|forge|neoforge|quilt)(?:[-_+]|$))', re.IGNORECASE)
_RE_FABRIC_API = re.compile(r'^fabric[-_]api', re.IGNORECASE)
_RE_MC_VER = re.compile(r'(?:mc[-_+]?)?(1\.(?:1[2-9]|2[0-9]|3[0-9])(?:\.\d+)?)', re.IGNORECASE)
_RE_MOD_VER = re.compile(r'(?:[-_+]v?|v)(\d+\.\d+(?:\.\d+)*(?:-[a-zA-Z0-9.]+)?)(?:[-_+.]|$)')
_RE_NAME_MATCH = re.compile(r'[-_+](?:fabric|forge|neoforge|quilt|mc\d|v?\d+\.\d+)', re.IGNORECASE)
_RE_TOKENS = re.compile(r'[-_+]')
_RE_CAMEL = re.compile(r'(?<=[a-z0-9])(?=[A-Z])')
_RE_API = re.compile(r'\bApi\b', re.IGNORECASE)

_FORMAT_NAME_CACHE = {}

def _format_mod_display_name(filename: str):
    cached = _FORMAT_NAME_CACHE.get(filename)
    if cached is not None:
        return cached

    stem = filename
    for ext in ('.disabled', '.jar', '.pak', '.zip'):
        if stem.lower().endswith(ext):
            stem = stem[:-len(ext)]
            
    # Detect loader
    loader = ''
    l_m = _RE_LOADER.search(stem)
    if l_m and not _RE_FABRIC_API.match(stem):
        loader = l_m.group(1).capitalize()

    # Detect MC version
    mc_ver = ''
    m_m = _RE_MC_VER.search(stem)
    if m_m:
        mc_ver = m_m.group(1)

    # Detect Mod Version
    mod_ver = ''
    v_m = _RE_MOD_VER.search(stem)
    if v_m:
        cand = v_m.group(1)
        if cand != mc_ver:
            mod_ver = f"v{cand}"

    name_match = _RE_NAME_MATCH.split(stem, maxsplit=1)
    raw_name = name_match[0] if name_match else stem
    
    if not raw_name or len(raw_name) <= 1:
        tokens = _RE_TOKENS.split(stem)
        raw_name = tokens[0] if tokens else stem

    raw_name = raw_name.replace('-', ' ').replace('_', ' ').strip()
    title = _RE_CAMEL.sub(' ', raw_name).strip()
    if title.islower():
        title = title.title()
    title = _RE_API.sub('API', title)
    if not title:
        title = filename

    sub_parts = []
    if mod_ver:
        sub_parts.append(mod_ver)
    if loader:
        sub_parts.append(loader)
    if mc_ver:
        sub_parts.append(f"MC {mc_ver}")
    if not sub_parts:
        fn_low = filename.lower()
        ext_clean = "Pak" if fn_low.endswith(".pak") or ".pak." in fn_low else "Mod"
        sub_parts.append(ext_clean)
    res = (title, " · ".join(sub_parts))
    _FORMAT_NAME_CACHE[filename] = res
    return res

class WorldBackupThread(QThread):
    backup_finished = Signal(bool, str)

    def __init__(self, base_zip, w_path, parent=None):
        super().__init__(parent)
        self.base_zip = base_zip
        self.w_path = w_path

    def run(self):
        try:
            from backup_manager import BackupManager
            archive_path = BackupManager.create_world_archive(self.base_zip, self.w_path)
            self.backup_finished.emit(True, archive_path)
        except Exception as e:
            self.backup_finished.emit(False, str(e))

class ScreenshotThumbThread(QThread):
    """Decodes screenshot thumbnails off the GUI thread; QImage is safe to build here, QPixmap is not."""
    thumb_ready = Signal(str, float, QImage)

    def __init__(self, entries, parent=None):
        super().__init__(parent)
        self.entries = entries  # [(path, mtime)]

    def run(self):
        from PySide6.QtGui import QImageReader
        for fpath, mtime in self.entries:
            if self.isInterruptionRequested():
                return
            reader = QImageReader(fpath)
            size = reader.size()
            if size.isValid() and not size.isEmpty():
                reader.setScaledSize(size.scaled(72, 42, Qt.KeepAspectRatio))
            img = reader.read()
            if not img.isNull():
                self.thumb_ready.emit(fpath, mtime, img)


class WorldScannerThread(QThread):
    worlds_scanned = Signal(list)

    def __init__(self, saves_dir: str, parent=None):
        super().__init__(parent)
        self.saves_dir = saves_dir

    def run(self):
        import datetime
        results = []
        try:
            if not os.path.exists(self.saves_dir):
                self.worlds_scanned.emit([])
                return
            worlds = [d for d in os.listdir(self.saves_dir) if os.path.isdir(os.path.join(self.saves_dir, d))]
            for w in sorted(worlds):
                if self.isInterruptionRequested():
                    return
                w_path = os.path.join(self.saves_dir, w)
                total_bytes = 0
                level_dat = os.path.join(w_path, "level.dat")
                latest_mtime = os.path.getmtime(level_dat) if os.path.exists(level_dat) else os.path.getmtime(w_path)
                file_count = 0
                for r, _, files in os.walk(w_path):
                    for f in files:
                        fp = os.path.join(r, f)
                        try:
                            total_bytes += os.path.getsize(fp)
                        except OSError:
                            pass
                        file_count += 1
                        if file_count > 2500:
                            break
                    if file_count > 2500:
                        break
                size_mb = total_bytes / (1024 * 1024)
                dt_str = datetime.datetime.fromtimestamp(latest_mtime).strftime("%Y-%m-%d %H:%M")
                results.append((w, w_path, size_mb, dt_str))
        except Exception:
            pass
        self.worlds_scanned.emit(results)


_META_CACHE: dict = {}


def _thread_alive(t) -> bool:
    """False once deleteLater has destroyed the C++ QThread."""
    import shiboken6
    return t is not None and shiboken6.isValid(t)


def _mod_key(filename: str) -> str:
    return filename[:-len(".disabled")] if filename.lower().endswith(".disabled") else filename


class ModMetadataThread(QThread):
    """Reads jar metadata off the UI thread; emits {real_filename: (title, subtitle, unknown)}."""
    names_ready = Signal(int, dict)

    def __init__(self, mods_dir, filenames, gen, parent=None):
        super().__init__(parent)
        self.mods_dir, self.filenames, self.gen = mods_dir, list(filenames), gen

    def run(self):
        import mod_metadata
        out = {}
        for fn in self.filenames:
            if self.isInterruptionRequested():
                return
            path = os.path.join(self.mods_dir, fn)
            try:
                st = os.stat(path)
            except OSError:
                continue
            key = (path, st.st_mtime, st.st_size)
            if key not in _META_CACHE:
                try:
                    _META_CACHE[key] = mod_metadata.display_name_for(path)
                except Exception:  # encrypted/odd jars (RuntimeError, zlib.error…) must not stop the other rows
                    _META_CACHE[key] = mod_metadata.fast_display_name(fn)
            out[_mod_key(fn)] = _META_CACHE[key]
        self.names_ready.emit(self.gen, out)


class ModUpdateCheckThread(QThread):
    """SHA-1 lookup against Modrinth off the UI thread; emits nothing on network/API errors."""
    updates_ready = Signal(int, dict)

    def __init__(self, mods_dir, filenames, loader, mc_version, gen, parent=None):
        super().__init__(parent)
        self.mods_dir, self.filenames = mods_dir, list(filenames)
        self.loader, self.mc_version, self.gen = loader, mc_version, gen

    def run(self):
        from mod_manager import find_mod_update_files
        try:
            result = find_mod_update_files(self.mods_dir, self.filenames, self.loader, self.mc_version,
                                      is_cancelled=self.isInterruptionRequested)
        except Exception:
            return  # offline or API error: the chip simply stays hidden
        if not self.isInterruptionRequested():
            self.updates_ready.emit(self.gen, result)


_UPDATE_CACHE: dict = {}


class ModUpdateApplyThread(QThread):
    """Downloads and swaps mod jars off the UI thread (mod_manager.apply_mod_updates)."""
    progress = Signal(int, int)
    updates_applied = Signal(str, list, list)

    def __init__(self, mods_dir, updates, parent=None):
        super().__init__(parent)
        self.mods_dir, self.updates = mods_dir, dict(updates)

    def run(self):
        from mod_manager import ModrinthAPI, apply_mod_updates
        done, failed = apply_mod_updates(self.mods_dir, self.updates, download=ModrinthAPI.download_file,
                                         on_progress=self.progress.emit, is_cancelled=self.isInterruptionRequested)
        self.updates_applied.emit(self.mods_dir, done, failed)


MOD_PATH_ROLE = Qt.UserRole + 1  # each mod item carries its file path; the row widget is built only on screen

_COL_VER_W = 110
_COL_STATUS_W = 146
_COL_ACTIVE_W = 48
_COL_DEL_W = 28
_MOD_ROW_HEIGHT = 44

CONFLICTING_MOD_PAIRS = (
    ("embeddium", "rubidium"),
    ("sodium", "embeddium"),
    ("sodium", "rubidium"),
    ("optifine", "sodium"),
    ("optifine", "embeddium"),
    ("optifine", "rubidium"),
    ("iris", "oculus"),
    ("lithium", "radium"),
    ("phosphor", "starlight"),
)

_CANONICAL_MOD_NAMES = {
    "embeddium": "Embeddium",
    "rubidium": "Rubidium",
    "sodium": "Sodium",
    "optifine": "OptiFine",
    "iris": "Iris",
    "oculus": "Oculus",
    "lithium": "Lithium",
    "radium": "Radium",
    "phosphor": "Phosphor",
    "starlight": "Starlight",
}

_CONFLICT_ADJ = {}
for _a, _b in CONFLICTING_MOD_PAIRS:
    _CONFLICT_ADJ.setdefault(_a, set()).add(_b)
    _CONFLICT_ADJ.setdefault(_b, set()).add(_a)

_RE_LEADING_TAGS = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+")
_RE_CONFLICT_SUFFIX = re.compile(
    r"^(?:v?\d|mc\d|fabric|forge|neoforge|quilt|hd|beta|alpha|rc\d|snapshot|universal|client|mod|reforged|shaders?)(?:[-_+. ]|$)",
    re.IGNORECASE,
)


def _match_canonical_mod_id(mod_id: str = "", filename: str = "", name: str = "") -> str | None:
    mid = (mod_id or "").strip().lower()
    if mid in _CONFLICT_ADJ:
        return mid
    for raw in (filename or "", name or ""):
        stem = _RE_LEADING_TAGS.sub("", raw.strip()).lower()
        for ext in (".disabled", ".jar", ".pak", ".zip"):
            if stem.endswith(ext):
                stem = stem[:-len(ext)]
        if stem in _CONFLICT_ADJ:
            return stem
        for cid in _CONFLICT_ADJ:
            if stem.startswith(cid) and len(stem) > len(cid) and stem[len(cid)] in "-_+ .":
                rest = stem[len(cid) + 1:].lstrip("-_+ .")
                if not rest or _RE_CONFLICT_SUFFIX.match(rest):
                    return cid
    return None


def find_conflicts(mod_entries) -> dict:
    """Pure conflict detector for known mutually exclusive active mods.

    Each entry is a dict with keys:
      - key: unique mod key (defaults to filename or mod_id)
      - filename: optional jar/pak filename
      - mod_id: optional mod id
      - name: optional display name
      - enabled: optional bool (defaults to not filename.lower().endswith('.disabled'))
    Returns {key: [conflicting_display_name, ...]} only when both sides are active.
    """
    by_canonical: dict[str, list[tuple[str, str]]] = {}
    for entry in mod_entries:
        fname = entry.get("filename") or ""
        enabled = entry.get("enabled")
        if enabled is None:
            enabled = not fname.lower().endswith(".disabled")
        if not enabled:
            continue
        mod_id = entry.get("mod_id") or ""
        name = entry.get("name") or ""
        cid = _match_canonical_mod_id(mod_id=mod_id, filename=fname, name=name)
        if not cid:
            continue
        key = entry.get("key") or fname or mod_id
        disp = name.strip() or _CANONICAL_MOD_NAMES.get(cid, cid.capitalize())
        by_canonical.setdefault(cid, []).append((key, disp))

    conflicts: dict[str, list[str]] = {}
    for cid, items in by_canonical.items():
        for other_cid in sorted(_CONFLICT_ADJ[cid]):
            others = by_canonical.get(other_cid)
            if not others:
                continue
            for key, _disp in items:
                bucket = conflicts.setdefault(key, [])
                for _okey, odisp in others:
                    if odisp not in bucket:
                        bucket.append(odisp)
    return conflicts


def _parse_resource_packs_value(raw_val: str) -> list[str]:
    import json
    try:
        parsed = json.loads(raw_val.strip())
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except Exception:
        pass
    return []


def read_enabled_resource_packs(options_path: str) -> set[str]:
    """Read enabled 'file/<name>' entries from Minecraft's options.txt resourcePacks:[...] line."""
    if not options_path or not os.path.isfile(options_path):
        return set()
    try:
        with open(options_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("resourcePacks:"):
                    packs = _parse_resource_packs_value(line.split(":", 1)[1])
                    return {p[5:] for p in packs if p.startswith("file/")}
    except OSError:
        pass
    return set()


def set_resource_pack_enabled(options_path: str, pack_name: str, enabled: bool) -> list[str]:
    """Atomically add/remove 'file/<pack_name>' in options.txt without touching other lines."""
    import json
    import tempfile

    token = f"file/{pack_name}"
    lines: list[str] = []
    if os.path.isfile(options_path):
        with open(options_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines(keepends=True)
    elif not enabled:
        return []

    found_idx = -1
    packs: list[str] = []
    for idx, line in enumerate(lines):
        if line.startswith("resourcePacks:"):
            found_idx = idx
            packs = _parse_resource_packs_value(line.split(":", 1)[1])
            break

    if found_idx == -1:
        packs = ["vanilla"]

    if enabled:
        if token not in packs:
            packs.append(token)
    else:
        packs = [p for p in packs if p != token]

    encoded = f"resourcePacks:{json.dumps(packs, ensure_ascii=False, separators=(',', ':'))}"
    if found_idx >= 0:
        eol = "\r\n" if lines[found_idx].endswith("\r\n") else ("\n" if lines[found_idx].endswith("\n") else "")
        lines[found_idx] = encoded + eol
    else:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += "\n"
        lines.append(encoded + "\n")

    parent_dir = os.path.dirname(os.path.abspath(options_path))
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=parent_dir, prefix=".options_", suffix=".tmp", delete=False, newline=""
        ) as tf:
            tmp_path = tf.name
            tf.write("".join(lines))
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, options_path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return packs


_INACTIVE_SHADER_VALUES = {"", "off", "(off)", "(internal)"}


def _parse_kv_file(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path or not os.path.isfile(path):
        return values
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if not stripped or stripped.startswith(("#", "!")) or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip()
    except OSError:
        pass
    return values


def _update_kv_file(path: str, updates: dict[str, str], prefix: str = ".shader_") -> None:
    import tempfile

    lines: list[str] = []
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines(keepends=True)

    seen: set[str] = set()
    for idx, line in enumerate(lines):
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("#", "!")) or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            eol = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
            lines[idx] = f"{key}={updates[key]}{eol}"
            seen.add(key)

    for key, val in updates.items():
        if key not in seen:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += "\n"
            lines.append(f"{key}={val}\n")

    parent_dir = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=parent_dir, prefix=prefix, suffix=".tmp", delete=False, newline=""
        ) as tf:
            tmp_path = tf.name
            tf.write("".join(lines))
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def read_active_shader(profile_root: str) -> str | None:
    """Read active shader pack from config/iris.properties (Iris/Oculus) or optionsshaders.txt (OptiFine)."""
    if not profile_root:
        return None
    iris_path = os.path.join(profile_root, "config", "iris.properties")
    if os.path.isfile(iris_path):
        props = _parse_kv_file(iris_path)
        if props.get("enableShaders", "").lower() != "true":
            return None
        pack = props.get("shaderPack", "").strip()
        return pack if pack.lower() not in _INACTIVE_SHADER_VALUES else None

    optifine_path = os.path.join(profile_root, "optionsshaders.txt")
    if os.path.isfile(optifine_path):
        props = _parse_kv_file(optifine_path)
        pack = props.get("shaderPack", "").strip()
        return pack if pack.lower() not in _INACTIVE_SHADER_VALUES else None

    return None


def set_active_shader(profile_root: str, shader_name: str | None) -> str:
    """Atomically enable/disable a shader in config/iris.properties (Iris/Oculus) or optionsshaders.txt (OptiFine)."""
    iris_path = os.path.join(profile_root, "config", "iris.properties")
    optifine_path = os.path.join(profile_root, "optionsshaders.txt")
    if os.path.isfile(optifine_path) and not os.path.isfile(iris_path):
        _update_kv_file(optifine_path, {"shaderPack": shader_name or "OFF"}, prefix=".optionsshaders_")
        return optifine_path
    if shader_name:
        _update_kv_file(iris_path, {"shaderPack": shader_name, "enableShaders": "true"}, prefix=".iris_")
    else:
        _update_kv_file(iris_path, {"enableShaders": "false"}, prefix=".iris_")
    return iris_path


def _format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    kb = num_bytes / 1024.0
    if kb < 1024.0:
        return f"{kb:.0f} KB" if kb >= 10 else f"{kb:.1f} KB"
    mb = kb / 1024.0
    if mb < 1024.0:
        return f"{mb:.1f} MB"
    return f"{mb / 1024.0:.2f} GB"

_TRASH_ICON_CACHE = None


def _hex_to_rgb(hex_color: str, default=(168, 85, 247)):
    h = (hex_color or "").lstrip("#")
    if len(h) == 6:
        try:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except ValueError:
            pass
    return default


def _theme_tokens(theme_key: str) -> dict:
    try:
        import theme_manager
        t = theme_manager.get_theme(theme_key or "electric_amethyst")
    except Exception:
        t = {}
    r, g, b = t.get("rgb", (139, 92, 246))
    prim_light = t.get("primary_light", "#A855F7")
    lr, lg, lb = _hex_to_rgb(prim_light)
    return {
        "r": r, "g": g, "b": b,
        "lr": lr, "lg": lg, "lb": lb,
        "primary": t.get("primary", "#8B5CF6"),
        "primary_light": prim_light,
        "pressed": t.get("pressed", "#6D28D9"),
        "glow": t.get("glow", "#C084FC"),
        "tint": t.get("text_tint", "#FFFFFF"),
    }


def _trash_icon():
    """Muted trash icon at rest (#64748B), #EF4444 on hover (QIcon.Active)."""
    global _TRASH_ICON_CACHE
    if _TRASH_ICON_CACHE is not None:
        return _TRASH_ICON_CACHE
    from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
    base = ui_icon("actions", "trash")
    src = base.pixmap(QSize(16, 16))
    if src.isNull():
        return base

    def _tinted(hex_color: str) -> QPixmap:
        pm = QPixmap(src.size())
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.drawPixmap(0, 0, src)
        p.setCompositionMode(QPainter.CompositionMode_SourceIn)
        p.fillRect(pm.rect(), QColor(hex_color))
        p.end()
        return pm

    icon = QIcon()
    icon.addPixmap(_tinted("#64748B"), QIcon.Normal, QIcon.Off)
    icon.addPixmap(_tinted("#EF4444"), QIcon.Active, QIcon.Off)
    icon.addPixmap(_tinted("#EF4444"), QIcon.Selected, QIcon.Off)
    _TRASH_ICON_CACHE = icon
    return icon


def _extract_version_text(subtitle: str, unknown: bool) -> str:
    if unknown or not subtitle:
        return "—"
    if " · " in subtitle:
        for part in subtitle.split(" · "):
            part = part.strip()
            if part and (part[0] in ("v", "V") or part[0].isdigit()):
                return part
        return "—"
    clean = subtitle.strip()
    return "—" if not clean or clean in ("Mod", "Pak") else clean


def _set_style_prop(widget, name, value):
    """Switch a QSS [property] state; re-polishes only on change (far cheaper than setStyleSheet)."""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


# Row styles live on the list once; a per-row setStyleSheet made every row re-parse QSS.
MOD_ROW_QSS = """
            #ModItemRow {
                background-color: transparent;
            }
            #ModItemRow:hover {
                background-color: #16192C;
            }
            #ModNameLbl {
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 700;
                color: #F1F5F9;
                background: transparent;
            }
            #ModNameLbl[state="off"] {
                color: #8391A7;
            }
            #ModSubLbl {
                font-family: 'JetBrains Mono', Consolas, monospace;
                font-size: 11px;
                color: #8391A7;
                background: transparent;
            }
            #ModVerLbl {
                font-family: Consolas, 'JetBrains Mono', monospace;
                font-size: 12px;
                color: #94A3B8;
                background: transparent;
            }
            #ModVerLbl[state="off"] {
                color: #64748B;
            }
            #ModStatusLbl {
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                color: #8391A7;
                background: transparent;
            }
            #ModStatusLbl[state="off"] {
                color: #64748B;
            }
            #ModUpdateBadge {
                background-color: rgba(6, 182, 212, 0.14);
                color: #22D3EE;
                border: 1px solid rgba(6, 182, 212, 0.35);
                border-radius: 6px;
                padding: 2px 8px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 11px;
                font-weight: 600;
            }
            #ModConflictBadge {
                background-color: rgba(245, 158, 11, 0.15);
                color: #FBBF24;
                border: 1px solid rgba(245, 158, 11, 0.35);
                border-radius: 6px;
                padding: 2px 7px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 11px;
                font-weight: 600;
            }
            #ShaderActiveBadge {
                background-color: rgba(16, 185, 129, 0.15);
                color: #34D399;
                border: 1px solid rgba(16, 185, 129, 0.35);
                border-radius: 6px;
                padding: 2px 8px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 11px;
                font-weight: 600;
            }
            #ModDelBtn {
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 0px;
            }
            QPushButton#ModDelBtn:hover {
                background-color: rgba(239, 68, 68, 0.14);
                border: 1px solid rgba(239, 68, 68, 0.45);
            }
        """


def mod_list_theme_qss(theme_key: str) -> str:
    """Theme-coloured mod list rules. The main window appends these to its own stylesheet so a theme
    switch restyles the 300+ mod rows once; a per-list or per-row setStyleSheet restyled them again."""
    tok = _theme_tokens(theme_key)
    r, g, b = tok["r"], tok["g"], tok["b"]
    prim_light = tok["primary_light"]
    primary = tok["primary"]
    pressed = tok["pressed"]
    glow = tok["glow"]
    lst1 = "QListWidget#InstalledModList"
    lst2 = "QListWidget#ResourcePackList"
    lst3 = "QListWidget#ShaderPackList"
    btn1 = f"{lst1} QPushButton#ModToggleBtn"
    btn2 = f"{lst2} QPushButton#ModToggleBtn"
    btn3 = f"{lst3} QPushButton#ModToggleBtn"
    toggle_base = ("border-radius: 5px; padding: 0px; font-weight: 700; "
                   "font-size: 11px; font-family: 'Segoe UI', sans-serif;")
    return f"""
{lst1}, {lst2}, {lst3} {{ background-color: transparent; border: none; border-radius: 0px; outline: none; color: #8391A7; font-family: 'Segoe UI', sans-serif; font-size: 12px; }}
{lst1}::item, {lst2}::item, {lst3}::item {{ background-color: transparent; border: none; border-bottom: 1px solid rgba(255, 255, 255, 0.05); padding: 0px; }}
{lst1}::item:hover, {lst2}::item:hover, {lst3}::item:hover {{ background-color: #16192C; }}
{lst1}::item:selected, {lst2}::item:selected, {lst3}::item:selected {{ background-color: rgba({r}, {g}, {b}, 0.12); border: none; border-bottom: 1px solid rgba(255, 255, 255, 0.05); }}
{btn1}[state="on"], {btn2}[state="on"], {btn3}[state="on"] {{ {toggle_base} background-color: {prim_light}; color: #FFFFFF; border: 1px solid {prim_light}; }}
{btn1}[state="on"]:hover, {btn2}[state="on"]:hover, {btn3}[state="on"]:hover {{ background-color: {primary}; border: 1px solid {glow}; color: #FFFFFF; }}
{btn1}[state="on"]:pressed, {btn2}[state="on"]:pressed, {btn3}[state="on"]:pressed {{ background-color: {pressed}; border: 1px solid {pressed}; }}
{btn1}[state="off"], {btn2}[state="off"], {btn3}[state="off"] {{ {toggle_base} background-color: #0D0E18; color: transparent; border: 1.5px solid rgba(255, 255, 255, 0.22); }}
{btn1}[state="off"]:hover, {btn2}[state="off"]:hover, {btn3}[state="off"]:hover {{ background-color: rgba({r}, {g}, {b}, 0.12); border: 1.5px solid {prim_light}; }}
{btn1}[state="off"]:pressed, {btn2}[state="off"]:pressed, {btn3}[state="off"]:pressed {{ background-color: #121022; }}
"""


class ModItemWidget(QWidget):
    def __init__(self, filepath, parent_list, lang="tr"):
        super().__init__()
        self.setObjectName("ModItemRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.filepath = filepath
        self.parent_list = parent_list
        self.lang = lang
        self.is_disabled = self.filepath.lower().endswith(".disabled")
        self._update_version = None
        self._conflict_names = []

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignVCenter)
        self.setFixedHeight(_MOD_ROW_HEIGHT)

        filename = os.path.basename(self.filepath)
        display_fn = filename[:-9] if self.is_disabled else filename
        from mod_metadata import fast_display_name
        self.title_text, self.subtitle_text, self.unknown = fast_display_name(display_fn)

        # MOD column: title (+ monospace filename below for unknown mods)
        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)
        text_layout.setAlignment(Qt.AlignVCenter)

        self.name_lbl = QLabel(self.title_text)
        self.name_lbl.setObjectName("ModNameLbl")
        self.name_lbl.setToolTip(f"{self.title_text}\n{filename}")
        self.name_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        text_layout.addWidget(self.name_lbl)

        self.sub_lbl = QLabel(self.subtitle_text)
        self.sub_lbl.setObjectName("ModSubLbl")
        self.sub_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.sub_lbl.hide()
        text_layout.addWidget(self.sub_lbl)

        layout.addLayout(text_layout, 1)

        # SÜRÜM column: monospace 12px
        self.ver_lbl = QLabel("—")
        self.ver_lbl.setObjectName("ModVerLbl")
        self.ver_lbl.setFixedWidth(_COL_VER_W)
        self.ver_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        layout.addWidget(self.ver_lbl, 0)

        # DURUM column: cyan update chip or muted status text
        status_wrap = QWidget()
        status_wrap.setFixedWidth(_COL_STATUS_W)
        status_lay = QHBoxLayout(status_wrap)
        status_lay.setContentsMargins(0, 0, 0, 0)
        status_lay.setSpacing(0)
        status_lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self.conflict_badge = QLabel("")
        self.conflict_badge.setObjectName("ModConflictBadge")
        self.conflict_badge.hide()
        status_lay.addWidget(self.conflict_badge)

        self.update_badge = QLabel("")
        self.update_badge.setObjectName("ModUpdateBadge")
        self.update_badge.hide()
        status_lay.addWidget(self.update_badge)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("ModStatusLbl")
        status_lay.addWidget(self.status_lbl)
        status_lay.addStretch(1)
        layout.addWidget(status_wrap, 0)

        # AKTİF column: centered 18x18 checkbox-style toggle
        active_wrap = QWidget()
        active_wrap.setFixedWidth(_COL_ACTIVE_W)
        active_lay = QHBoxLayout(active_wrap)
        active_lay.setContentsMargins(0, 0, 0, 0)
        active_lay.setAlignment(Qt.AlignCenter)

        self.toggle_btn = QPushButton()
        self.toggle_btn.setObjectName("ModToggleBtn")
        self.toggle_btn.setFixedSize(18, 18)
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.clicked.connect(lambda checked=False: self.toggle_mod())
        active_lay.addWidget(self.toggle_btn)
        layout.addWidget(active_wrap, 0)

        # Delete button at end of row
        del_wrap = QWidget()
        del_wrap.setFixedWidth(_COL_DEL_W)
        del_lay = QHBoxLayout(del_wrap)
        del_lay.setContentsMargins(0, 0, 0, 0)
        del_lay.setAlignment(Qt.AlignCenter)

        self.del_btn = QPushButton()
        self.del_btn.setObjectName("ModDelBtn")
        self.del_btn.setIcon(_trash_icon())
        self.del_btn.setIconSize(QSize(14, 14))
        self.del_btn.setFixedSize(26, 26)
        self.del_btn.setCursor(Qt.PointingHandCursor)
        self.del_btn.setToolTip(tx("Delete Mod", "Modu Sil", self.lang))
        self.del_btn.clicked.connect(lambda checked=False: self.delete_mod())
        del_lay.addWidget(self.del_btn)
        layout.addWidget(del_wrap, 0)

        self.apply_display_name(self.title_text, self.subtitle_text, self.unknown)  # also sets toggle & status

    def apply_display_name(self, title, subtitle, unknown):
        self.title_text, self.subtitle_text, self.unknown = title, subtitle, unknown
        self.name_lbl.setText(title)
        self.name_lbl.setToolTip(f"{title}\n{os.path.basename(self.filepath)}")
        # Unknown mods show their raw file name underneath in monospace.
        self.sub_lbl.setText(subtitle if unknown else "")
        self.sub_lbl.setVisible(bool(unknown and subtitle))
        ver = _extract_version_text(subtitle, unknown)
        self.ver_lbl.setText(ver)
        self.ver_lbl.setToolTip(ver if ver != "—" else "")
        self.update_toggle_style()

    def set_update_badge(self, version):
        self._update_version = version or None
        self._refresh_status_column()

    def set_conflict(self, conflict_names):
        self._conflict_names = list(conflict_names) if conflict_names else []
        self._refresh_status_column()

    def _refresh_status_column(self):
        conflicts = getattr(self, "_conflict_names", None) or []
        version = getattr(self, "_update_version", None)
        if conflicts and not self.is_disabled:
            other = conflicts[0]
            all_others = ", ".join(conflicts)
            self.conflict_badge.setText(tx(f"Conflict: {other}", f"Çakışma: {other}", self.lang))
            self.conflict_badge.setToolTip(tx(
                f"Incompatible with active mod: {all_others}. Running both together may crash the game; disable one of them.",
                f"Şu aktif mod ile uyumsuz: {all_others}. İkisini birlikte etkinleştirmek oyunun çökmesine yol açabilir; birini devre dışı bırakın.",
                self.lang,
            ))
            self.conflict_badge.show()
            self.update_badge.hide()
            self.status_lbl.hide()
        elif version:
            self.conflict_badge.hide()
            self.update_badge.setText(tx("Update available", "Güncelleme var", self.lang))
            self.update_badge.setToolTip(tx(f"New version: {version}", f"Yeni sürüm: {version}", self.lang))
            self.update_badge.show()
            self.status_lbl.hide()
        else:
            self.conflict_badge.hide()
            self.update_badge.setText("")
            self.update_badge.setToolTip("")
            self.update_badge.hide()
            if self.is_disabled:
                self.status_lbl.setText(tx("Disabled", "Devre dışı", self.lang))
                _set_style_prop(self.status_lbl, "state", "off")
            else:
                self.status_lbl.setText(tx("Up to date", "Güncel", self.lang))
                _set_style_prop(self.status_lbl, "state", "on")
            self.status_lbl.show()

    def sizeHint(self):
        return QSize(100, _MOD_ROW_HEIGHT)

    def update_toggle_style(self):
        if self.is_disabled:
            self.toggle_btn.setText("")
            self.toggle_btn.setToolTip(tx("Enable Mod", "Modu Etkinleştir", self.lang))
            _set_style_prop(self.toggle_btn, "state", "off")
            _set_style_prop(self.name_lbl, "state", "off")
            _set_style_prop(self.ver_lbl, "state", "off")
        else:
            self.toggle_btn.setText("✓")
            self.toggle_btn.setToolTip(tx("Disable Mod", "Modu Devre Dışı Bırak", self.lang))
            _set_style_prop(self.toggle_btn, "state", "on")
            _set_style_prop(self.name_lbl, "state", "unknown" if getattr(self, "unknown", False) else "on")
            _set_style_prop(self.ver_lbl, "state", "on")
        self._refresh_status_column()

    def set_language(self, lang="tr"):
        self.lang = lang
        self.update_toggle_style()
        if hasattr(self, "del_btn"):
            self.del_btn.setToolTip(tx("Delete Mod", "Modu Sil", lang))
            
    def toggle_mod(self):
        try:
            if self.is_disabled:
                if self.filepath.lower().endswith(".disabled"):
                    new_path = self.filepath[:-len(".disabled")]
                else:
                    new_path, _ = os.path.splitext(self.filepath)
                os.rename(self.filepath, new_path)
                self.filepath = new_path
                self.is_disabled = False
            else:
                new_path = self.filepath + ".disabled"
                os.rename(self.filepath, new_path)
                self.filepath = new_path
                self.is_disabled = True
            item = getattr(self, "list_item", None)
            if item is not None:
                item.setData(MOD_PATH_ROLE, self.filepath)
            self.update_toggle_style()
            if hasattr(self.parent_list, "_recompute_conflicts"):
                self.parent_list._recompute_conflicts()
            if hasattr(self.parent_list, "_filter_mods"):
                self.parent_list._filter_mods()  # KAPALI count and active chip filter follow the new state
            try:
                from sound_manager import SoundManager
                if self.is_disabled:
                    SoundManager.get_instance().play_lever_off()
                else:
                    SoundManager.get_instance().play_lever_on()
            except Exception:
                pass
        except Exception as e:
            err_msg = tx(f"Could not change mod state:\n{e}", f"Mod durumu değiştirilemedi:\n{e}")
            QMessageBox.warning(self, tx("Error", "Hata"), err_msg)
            
    def delete_mod(self):
        title = tx("Confirm", "Onay")
        msg = tx("Are you sure you want to delete this mod?", "Bu modu silmek istediğinize emin misiniz?")
        reply = QMessageBox.question(self, title, msg, QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_break()
            except Exception:
                pass
            try:
                os.remove(self.filepath)
                self.parent_list.refresh_list()
            except Exception as e:
                try:
                    from sound_manager import SoundManager
                    SoundManager.get_instance().play_error()
                except Exception:
                    pass
                err_msg = tx(f"Could not delete mod:\n{e}", f"Mod silinemedi:\n{e}")
                QMessageBox.warning(self, tx("Error", "Hata"), err_msg)

_SCREENSHOT_ICON_CACHE = {}


class ResourcePackItemWidget(QWidget):
    def __init__(self, pack_path, pack_name, size_text, enabled, options_path, parent_panel, lang="tr"):
        super().__init__()
        self.setObjectName("ModItemRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.pack_path = pack_path
        self.pack_name = pack_name
        self.size_text = size_text
        self.is_enabled = bool(enabled)
        self.options_path = options_path
        self.parent_panel = parent_panel
        self.lang = lang

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignVCenter)
        self.setFixedHeight(_MOD_ROW_HEIGHT)

        # AD column
        self.name_lbl = QLabel(pack_name)
        self.name_lbl.setObjectName("ModNameLbl")
        self.name_lbl.setToolTip(pack_path)
        self.name_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.name_lbl, 1)

        # BOYUT column
        self.size_lbl = QLabel(size_text)
        self.size_lbl.setObjectName("ModVerLbl")
        self.size_lbl.setFixedWidth(_COL_VER_W)
        self.size_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        layout.addWidget(self.size_lbl, 0)

        # DURUM column
        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("ModStatusLbl")
        self.status_lbl.setFixedWidth(_COL_STATUS_W)
        self.status_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        layout.addWidget(self.status_lbl, 0)

        # AKTİF column: centered 18x18 checkbox-style toggle
        active_wrap = QWidget()
        active_wrap.setFixedWidth(_COL_ACTIVE_W)
        active_lay = QHBoxLayout(active_wrap)
        active_lay.setContentsMargins(0, 0, 0, 0)
        active_lay.setAlignment(Qt.AlignCenter)

        self.toggle_btn = QPushButton()
        self.toggle_btn.setObjectName("ModToggleBtn")
        self.toggle_btn.setFixedSize(18, 18)
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.clicked.connect(lambda checked=False: self.toggle_pack())
        active_lay.addWidget(self.toggle_btn)
        layout.addWidget(active_wrap, 0)

        # Delete button at end of row
        del_wrap = QWidget()
        del_wrap.setFixedWidth(_COL_DEL_W)
        del_lay = QHBoxLayout(del_wrap)
        del_lay.setContentsMargins(0, 0, 0, 0)
        del_lay.setAlignment(Qt.AlignCenter)

        self.del_btn = QPushButton()
        self.del_btn.setObjectName("ModDelBtn")
        self.del_btn.setIcon(_trash_icon())
        self.del_btn.setIconSize(QSize(14, 14))
        self.del_btn.setFixedSize(26, 26)
        self.del_btn.setCursor(Qt.PointingHandCursor)
        self.del_btn.setToolTip(tx("Delete Resource Pack", "Kaynak Paketini Sil", self.lang))
        self.del_btn.clicked.connect(lambda checked=False: self.delete_pack())
        del_lay.addWidget(self.del_btn)
        layout.addWidget(del_wrap, 0)

        self.update_toggle_style()

    def sizeHint(self):
        return QSize(100, _MOD_ROW_HEIGHT)

    def update_toggle_style(self):
        if self.is_enabled:
            self.toggle_btn.setText("✓")
            self.toggle_btn.setToolTip(tx("Disable Resource Pack", "Kaynak Paketini Devre Dışı Bırak", self.lang))
            self.status_lbl.setText(tx("Enabled", "Etkin", self.lang))
            _set_style_prop(self.toggle_btn, "state", "on")
            _set_style_prop(self.name_lbl, "state", "on")
            _set_style_prop(self.size_lbl, "state", "on")
            _set_style_prop(self.status_lbl, "state", "on")
        else:
            self.toggle_btn.setText("")
            self.toggle_btn.setToolTip(tx("Enable Resource Pack", "Kaynak Paketini Etkinleştir", self.lang))
            self.status_lbl.setText(tx("Inactive", "Pasif", self.lang))
            _set_style_prop(self.toggle_btn, "state", "off")
            _set_style_prop(self.name_lbl, "state", "off")
            _set_style_prop(self.size_lbl, "state", "off")
            _set_style_prop(self.status_lbl, "state", "off")

    def set_language(self, lang="tr"):
        self.lang = lang
        self.update_toggle_style()
        if hasattr(self, "del_btn"):
            self.del_btn.setToolTip(tx("Delete Resource Pack", "Kaynak Paketini Sil", lang))

    def toggle_pack(self):
        if not self.options_path:
            return
        new_state = not self.is_enabled
        try:
            set_resource_pack_enabled(self.options_path, self.pack_name, new_state)
            self.is_enabled = new_state
            self.update_toggle_style()
            try:
                from sound_manager import SoundManager
                if self.is_enabled:
                    SoundManager.get_instance().play_lever_on()
                else:
                    SoundManager.get_instance().play_lever_off()
            except Exception:
                pass
        except Exception as e:
            err_msg = tx(f"Could not update resource pack state:\n{e}", f"Kaynak paketi durumu değiştirilemedi:\n{e}", self.lang)
            QMessageBox.warning(self, tx("Error", "Hata", self.lang), err_msg)

    def delete_pack(self):
        import shutil
        title = tx("Confirm", "Onay", self.lang)
        msg = tx(
            f"Are you sure you want to delete resource pack '{self.pack_name}'?",
            f"'{self.pack_name}' kaynak paketini silmek istediğinize emin misiniz?",
            self.lang,
        )
        if QMessageBox.question(self, title, msg, QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            from sound_manager import SoundManager
            SoundManager.get_instance().play_break()
        except Exception:
            pass
        try:
            root = self.parent_panel._get_profile_root()
            rp_root = os.path.realpath(os.path.join(root, "resourcepacks")) if root else ""
            target_real = os.path.realpath(self.pack_path)
            if not rp_root or not target_real.startswith(rp_root + os.sep):
                return
            if os.path.isdir(target_real):
                shutil.rmtree(target_real)
            else:
                os.remove(target_real)
            if self.is_enabled and self.options_path and os.path.isfile(self.options_path):
                try:
                    set_resource_pack_enabled(self.options_path, self.pack_name, False)
                except OSError:
                    pass
            self.parent_panel.refresh_resource_packs()
        except Exception as e:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            err_msg = tx(f"Could not delete resource pack:\n{e}", f"Kaynak paketi silinemedi:\n{e}", self.lang)
            QMessageBox.warning(self, tx("Error", "Hata", self.lang), err_msg)


class ShaderPackItemWidget(QWidget):
    def __init__(self, shader_path, shader_name, size_text, active, parent_panel, lang="tr"):
        super().__init__()
        self.setObjectName("ModItemRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.shader_path = shader_path
        self.shader_name = shader_name
        self.size_text = size_text
        self.is_active = bool(active)
        self.parent_panel = parent_panel
        self.lang = lang

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignVCenter)
        self.setFixedHeight(_MOD_ROW_HEIGHT)

        # AD column
        self.name_lbl = QLabel(shader_name)
        self.name_lbl.setObjectName("ModNameLbl")
        self.name_lbl.setToolTip(shader_path)
        self.name_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.name_lbl, 1)

        # BOYUT column
        self.size_lbl = QLabel(size_text)
        self.size_lbl.setObjectName("ModVerLbl")
        self.size_lbl.setFixedWidth(_COL_VER_W)
        self.size_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        layout.addWidget(self.size_lbl, 0)

        # DURUM column: green "Aktif" badge or muted inactive label
        status_wrap = QWidget()
        status_wrap.setFixedWidth(_COL_STATUS_W)
        status_lay = QHBoxLayout(status_wrap)
        status_lay.setContentsMargins(0, 0, 0, 0)
        status_lay.setSpacing(0)
        status_lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self.active_badge = QLabel("")
        self.active_badge.setObjectName("ShaderActiveBadge")
        self.active_badge.hide()
        status_lay.addWidget(self.active_badge)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("ModStatusLbl")
        status_lay.addWidget(self.status_lbl)
        status_lay.addStretch(1)
        layout.addWidget(status_wrap, 0)

        # AKTİF column: centered 18x18 checkbox-style toggle
        active_wrap = QWidget()
        active_wrap.setFixedWidth(_COL_ACTIVE_W)
        active_lay = QHBoxLayout(active_wrap)
        active_lay.setContentsMargins(0, 0, 0, 0)
        active_lay.setAlignment(Qt.AlignCenter)

        self.toggle_btn = QPushButton()
        self.toggle_btn.setObjectName("ModToggleBtn")
        self.toggle_btn.setFixedSize(18, 18)
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.clicked.connect(lambda checked=False: self.toggle_shader())
        active_lay.addWidget(self.toggle_btn)
        layout.addWidget(active_wrap, 0)

        # Delete button at end of row
        del_wrap = QWidget()
        del_wrap.setFixedWidth(_COL_DEL_W)
        del_lay = QHBoxLayout(del_wrap)
        del_lay.setContentsMargins(0, 0, 0, 0)
        del_lay.setAlignment(Qt.AlignCenter)

        self.del_btn = QPushButton()
        self.del_btn.setObjectName("ModDelBtn")
        self.del_btn.setIcon(_trash_icon())
        self.del_btn.setIconSize(QSize(14, 14))
        self.del_btn.setFixedSize(26, 26)
        self.del_btn.setCursor(Qt.PointingHandCursor)
        self.del_btn.setToolTip(tx("Delete Shader", "Shaderı Sil", self.lang))
        self.del_btn.clicked.connect(lambda checked=False: self.delete_shader())
        del_lay.addWidget(self.del_btn)
        layout.addWidget(del_wrap, 0)

        self.update_toggle_style()

    def sizeHint(self):
        return QSize(100, _MOD_ROW_HEIGHT)

    def set_active(self, active: bool):
        self.is_active = bool(active)
        self.update_toggle_style()

    def update_toggle_style(self):
        if self.is_active:
            self.toggle_btn.setText("✓")
            self.toggle_btn.setToolTip(tx("Disable Shader", "Shaderı Kapat", self.lang))
            self.active_badge.setText(tx("Active", "Aktif", self.lang))
            self.active_badge.show()
            self.status_lbl.hide()
            _set_style_prop(self.toggle_btn, "state", "on")
            _set_style_prop(self.name_lbl, "state", "on")
            _set_style_prop(self.size_lbl, "state", "on")
            _set_style_prop(self.status_lbl, "state", "on")
        else:
            self.toggle_btn.setText("")
            self.toggle_btn.setToolTip(tx("Enable Shader", "Shaderı Etkinleştir", self.lang))
            self.active_badge.hide()
            self.status_lbl.setText(tx("Inactive", "Pasif", self.lang))
            self.status_lbl.show()
            _set_style_prop(self.toggle_btn, "state", "off")
            _set_style_prop(self.name_lbl, "state", "off")
            _set_style_prop(self.size_lbl, "state", "off")
            _set_style_prop(self.status_lbl, "state", "off")

    def set_language(self, lang="tr"):
        self.lang = lang
        self.update_toggle_style()
        if hasattr(self, "del_btn"):
            self.del_btn.setToolTip(tx("Delete Shader", "Shaderı Sil", lang))

    def toggle_shader(self):
        root = self.parent_panel._get_profile_root()
        if not root:
            return
        target = None if self.is_active else self.shader_name
        try:
            set_active_shader(root, target)
            self.parent_panel._sync_active_shader_rows(target)
            try:
                from sound_manager import SoundManager
                if target:
                    SoundManager.get_instance().play_lever_on()
                else:
                    SoundManager.get_instance().play_lever_off()
            except Exception:
                pass
        except Exception as e:
            err_msg = tx(f"Could not update shader state:\n{e}", f"Shader durumu değiştirilemedi:\n{e}", self.lang)
            QMessageBox.warning(self, tx("Error", "Hata", self.lang), err_msg)

    def delete_shader(self):
        import shutil
        title = tx("Confirm", "Onay", self.lang)
        msg = tx(
            f"Are you sure you want to delete shader '{self.shader_name}'?",
            f"'{self.shader_name}' shaderını silmek istediğinize emin misiniz?",
            self.lang,
        )
        if QMessageBox.question(self, title, msg, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            from sound_manager import SoundManager
            SoundManager.get_instance().play_break()
        except Exception:
            pass
        try:
            root = self.parent_panel._get_profile_root()
            sp_root = os.path.realpath(os.path.join(root, "shaderpacks")) if root else ""
            target_real = os.path.realpath(self.shader_path)
            if not sp_root or not os.path.normcase(target_real).startswith(os.path.normcase(sp_root) + os.sep):
                return
            if os.path.isdir(target_real):
                shutil.rmtree(target_real)
            else:
                os.remove(target_real)
            if self.is_active or read_active_shader(root) == self.shader_name:
                try:
                    set_active_shader(root, None)
                except OSError:
                    pass
            self.parent_panel.refresh_shaders()
        except Exception as e:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            err_msg = tx(f"Could not delete shader:\n{e}", f"Shader silinemedi:\n{e}", self.lang)
            QMessageBox.warning(self, tx("Error", "Hata", self.lang), err_msg)


class _CountTabButton(QPushButton):
    """Segmented tab pill with an inline muted count badge (e.g. 'Modlar 12')."""
    def __init__(self, label: str, parent=None):
        super().__init__("", parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 8, 0)
        lay.setSpacing(5)
        self._title_lbl = QLabel(label)
        self._title_lbl.setObjectName("SubTabText")
        self._title_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("SubTabCount")
        self.count_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.count_lbl.hide()
        lay.addWidget(self._title_lbl)
        lay.addWidget(self.count_lbl)

    def setText(self, text: str):
        self._title_lbl.setText(text)
        self.updateGeometry()

    def text(self) -> str:
        return self._title_lbl.text()

    def set_count_text(self, text: str):
        self.count_lbl.setText(text)
        self.count_lbl.setVisible(bool(text))
        self.updateGeometry()

    def set_active(self, active: bool):
        val = "true" if active else "false"
        _set_style_prop(self, "active", val)
        _set_style_prop(self._title_lbl, "active", val)

    def sizeHint(self):
        return QSize(max(1, self.layout().sizeHint().width()), 30)

    def minimumSizeHint(self):
        return self.sizeHint()


class InstalledModsPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("InstalledModsPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("""
            QWidget#InstalledModsPanel {
                background-color: #111322;
                border: 1px solid rgba(255, 255, 255, 0.07);
                border-radius: 12px;
                font-family: 'Segoe UI', sans-serif;
            }
        """)
        self.current_dir = None
        from PySide6.QtWidgets import QApplication
        if QApplication.instance():
            QApplication.instance().aboutToQuit.connect(self.stop_background_threads)
        self.pdata = None
        self.pid = None
        self.main_window = None
        self.lang = "tr"
        self._mod_load_gen = 0
        self._pending_mods = []
        self._pending_idx = 0
        self._last_dir_mtime = -1
        self._last_loaded_count = -1
        self._is_batch_loading = False
        self._world_scanner_thread = None

        from PySide6.QtWidgets import QStackedWidget, QPlainTextEdit
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        # Top row: segmented tab pills on the left, neutral engine installer button on the right
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(10)

        self.sub_tab_group = QFrame()
        self.sub_tab_group.setObjectName("SubTabGroup")
        self.sub_tab_group.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        sub_tab_lay = QHBoxLayout(self.sub_tab_group)
        sub_tab_lay.setContentsMargins(3, 3, 3, 3)
        sub_tab_lay.setSpacing(2)

        self.sub_tab_btns = []
        tab_labels = ["Modlar", "Kaynak Paketleri", "Shaderlar", "Dünyalar", "Ekran Görüntüleri", "Log·Çökme"]
        for idx, t_lbl in enumerate(tab_labels):
            btn = _CountTabButton(t_lbl) if idx in (0, 1, 2) else QPushButton(t_lbl)
            btn.setObjectName("SubTabButton")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(30)
            btn.clicked.connect(lambda checked=False, i=idx: self.switch_sub_tab(i, play_sound=True))
            sub_tab_lay.addWidget(btn)
            self.sub_tab_btns.append(btn)
        self.mod_count_lbl = self.sub_tab_btns[0].count_lbl
        self.rp_count_lbl = self.sub_tab_btns[1].count_lbl
        self.shader_count_lbl = self.sub_tab_btns[2].count_lbl
        top_row.addWidget(self.sub_tab_group)
        top_row.addStretch(1)

        self.install_engine_btn = QPushButton("Motor Kur (Forge/Fabric)")
        self.install_engine_btn.setObjectName("InstallEngineBtn")
        self.install_engine_btn.setCursor(Qt.PointingHandCursor)
        self.install_engine_btn.setFixedHeight(30)
        self.install_engine_btn.setStyleSheet("""
            QPushButton#InstallEngineBtn {
                background-color: #171A2B;
                color: #CBD5E1;
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 8px;
                padding: 0px 10px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton#InstallEngineBtn:hover {
                background-color: #1E2235;
                color: #F1F5F9;
                border: 1px solid rgba(255, 255, 255, 0.22);
            }
            QPushButton#InstallEngineBtn:pressed {
                background-color: #121422;
                border: 1px solid rgba(255, 255, 255, 0.14);
                padding: 0px 10px;
            }
        """)
        self.install_engine_btn.clicked.connect(lambda checked=False: self.open_engine_installer())
        top_row.addWidget(self.install_engine_btn)
        layout.addLayout(top_row)

        self.sub_stack = QStackedWidget()
        layout.addWidget(self.sub_stack, 1)

        list_style = "QListWidget { background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.07); border-radius: 8px; outline: none; font-family: 'Segoe UI', sans-serif; } QListWidget::item { border-bottom: 1px solid rgba(255, 255, 255, 0.05); padding: 8px; color: #F1F5F9; } QListWidget::item:selected { background-color: #171A2B; color: #FFFFFF; border: 1px solid #A855F7; }"
        btn_style = "QPushButton { background-color: #171A2B; color: #CBD5E1; border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 8px; padding: 6px 12px; font-family: 'Segoe UI', sans-serif; font-size: 11px; font-weight: 600; } QPushButton:hover { background-color: #1E2235; border: 1px solid rgba(168, 85, 247, 0.45); color: #FFFFFF; } QPushButton:pressed { background-color: #121422; }"

        # Page 0: Mods
        mods_page = QWidget()
        m_lay = QVBoxLayout(mods_page)
        m_lay.setContentsMargins(0, 0, 0, 0)
        m_lay.setSpacing(8)

        # Second row: search box + filter chips + update-all button
        toolbar_row = QHBoxLayout()
        toolbar_row.setContentsMargins(0, 0, 0, 0)
        toolbar_row.setSpacing(6)

        self.mod_search_input = QLineEdit()
        self.mod_search_input.setFixedHeight(36)
        self.mod_search_input.setPlaceholderText(tx("Search installed mods...", "Modlarda ara..."))
        self.mod_search_input.setClearButtonEnabled(True)
        self.mod_search_input.textChanged.connect(self._filter_mods)
        toolbar_row.addWidget(self.mod_search_input, 1)

        # Filter chips: Tümü N / Kapalı N / Güncelleme var N (the last appears once updates are found)
        self.mod_filter = "all"
        self._updates = {}
        self._update_files = {}
        self._conflicts = {}
        self.filter_chips = {}
        for key in ("all", "disabled", "updates"):
            chip = QPushButton()
            chip.setCheckable(True)
            chip.setFixedHeight(32)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setObjectName("ModFilterChip")
            chip.clicked.connect(lambda checked=False, k=key: self._set_mod_filter(k))
            self.filter_chips[key] = chip
            toolbar_row.addWidget(chip)

        self.update_all_btn = QPushButton()
        self.update_all_btn.setFixedHeight(32)
        self.update_all_btn.setCursor(Qt.PointingHandCursor)
        self.update_all_btn.setObjectName("ModUpdateAllBtn")
        self.update_all_btn.clicked.connect(lambda checked=False: self._update_all_mods())
        self.update_all_btn.hide()
        toolbar_row.addWidget(self.update_all_btn)

        self.btn_mods_folder = QPushButton(tx("Folder", "Klasör", self.lang))
        self.btn_mods_folder.setFixedHeight(32)
        self.btn_mods_folder.setCursor(Qt.PointingHandCursor)
        self.btn_mods_folder.setObjectName("ModFilterChip")
        self.btn_mods_folder.setToolTip(tx("Open the profile's mods folder", "Profilin mods klasörünü aç", self.lang))
        self.btn_mods_folder.clicked.connect(lambda checked=False: self.open_mods_folder())
        toolbar_row.addWidget(self.btn_mods_folder)

        self.filter_chips["all"].setChecked(True)
        self.filter_chips["updates"].hide()
        m_lay.addLayout(toolbar_row)

        # Table header row: MOD | SÜRÜM | DURUM | AKTİF
        self.mod_table_header = QFrame()
        self.mod_table_header.setObjectName("ModTableHeader")
        self.mod_table_header.setStyleSheet("""
            QFrame#ModTableHeader {
                background: transparent;
                border: none;
                border-bottom: 1px solid rgba(255, 255, 255, 0.07);
            }
            QFrame#ModTableHeader QLabel#ModColHdr {
                color: #8391A7;
                font-family: 'Segoe UI', sans-serif;
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 1px;
                background: transparent;
                border: none;
            }
        """)
        hdr_lay = QHBoxLayout(self.mod_table_header)
        hdr_lay.setContentsMargins(10, 4, 16, 6)
        hdr_lay.setSpacing(10)

        self._hdr_mod = QLabel("MOD")
        self._hdr_mod.setObjectName("ModColHdr")
        hdr_lay.addWidget(self._hdr_mod, 1)

        self._hdr_ver = QLabel("SÜRÜM")
        self._hdr_ver.setObjectName("ModColHdr")
        self._hdr_ver.setFixedWidth(_COL_VER_W)
        hdr_lay.addWidget(self._hdr_ver, 0)

        self._hdr_status = QLabel("DURUM")
        self._hdr_status.setObjectName("ModColHdr")
        self._hdr_status.setFixedWidth(_COL_STATUS_W)
        hdr_lay.addWidget(self._hdr_status, 0)

        self._hdr_active = QLabel("AKTİF")
        self._hdr_active.setObjectName("ModColHdr")
        self._hdr_active.setFixedWidth(_COL_ACTIVE_W)
        self._hdr_active.setAlignment(Qt.AlignCenter)
        hdr_lay.addWidget(self._hdr_active, 0)

        hdr_del_spacer = QWidget()
        hdr_del_spacer.setFixedWidth(_COL_DEL_W)
        hdr_lay.addWidget(hdr_del_spacer, 0)

        table_wrap = QVBoxLayout()
        table_wrap.setContentsMargins(0, 0, 0, 0)
        table_wrap.setSpacing(0)
        table_wrap.addWidget(self.mod_table_header)

        self.mod_list = QListWidget()
        self.mod_list.setObjectName("InstalledModList")  # themed by mod_list_theme_qss on the main window
        self.mod_list.setStyleSheet(MOD_ROW_QSS)
        self.mod_list.verticalScrollBar().valueChanged.connect(lambda _v=0: self._schedule_materialize())
        self.mod_list.viewport().installEventFilter(self)
        table_wrap.addWidget(self.mod_list, 1)
        m_lay.addLayout(table_wrap, 1)
        self.sub_stack.addWidget(mods_page)

        # Page 1: Resource Packs
        rp_page = QWidget()
        rp_lay = QVBoxLayout(rp_page)
        rp_lay.setContentsMargins(0, 0, 0, 0)
        rp_lay.setSpacing(8)

        self.rp_table_header = QFrame()
        self.rp_table_header.setObjectName("ModTableHeader")
        self.rp_table_header.setStyleSheet(self.mod_table_header.styleSheet())
        rp_hdr_lay = QHBoxLayout(self.rp_table_header)
        rp_hdr_lay.setContentsMargins(10, 4, 16, 6)
        rp_hdr_lay.setSpacing(10)

        self._rp_hdr_name = QLabel("AD")
        self._rp_hdr_name.setObjectName("ModColHdr")
        rp_hdr_lay.addWidget(self._rp_hdr_name, 1)

        self._rp_hdr_size = QLabel("BOYUT")
        self._rp_hdr_size.setObjectName("ModColHdr")
        self._rp_hdr_size.setFixedWidth(_COL_VER_W)
        rp_hdr_lay.addWidget(self._rp_hdr_size, 0)

        self._rp_hdr_status = QLabel("DURUM")
        self._rp_hdr_status.setObjectName("ModColHdr")
        self._rp_hdr_status.setFixedWidth(_COL_STATUS_W)
        rp_hdr_lay.addWidget(self._rp_hdr_status, 0)

        self._rp_hdr_active = QLabel("AKTİF")
        self._rp_hdr_active.setObjectName("ModColHdr")
        self._rp_hdr_active.setFixedWidth(_COL_ACTIVE_W)
        self._rp_hdr_active.setAlignment(Qt.AlignCenter)
        rp_hdr_lay.addWidget(self._rp_hdr_active, 0)

        rp_hdr_del_spacer = QWidget()
        rp_hdr_del_spacer.setFixedWidth(_COL_DEL_W)
        rp_hdr_lay.addWidget(rp_hdr_del_spacer, 0)

        rp_table_wrap = QVBoxLayout()
        rp_table_wrap.setContentsMargins(0, 0, 0, 0)
        rp_table_wrap.setSpacing(0)
        rp_table_wrap.addWidget(self.rp_table_header)

        self.rp_list = QListWidget()
        self.rp_list.setObjectName("ResourcePackList")
        self.rp_list.setStyleSheet(MOD_ROW_QSS)
        rp_table_wrap.addWidget(self.rp_list, 1)
        rp_lay.addLayout(rp_table_wrap, 1)

        rp_btn_row = QHBoxLayout()
        rp_btn_row.addStretch(1)
        self.btn_rp_folder = QPushButton("Klasörü Aç")
        self.btn_rp_folder.setCursor(Qt.PointingHandCursor)
        self.btn_rp_folder.setStyleSheet(btn_style)
        self.btn_rp_folder.clicked.connect(lambda checked=False: self.open_resource_packs_folder())
        rp_btn_row.addWidget(self.btn_rp_folder)
        rp_lay.addLayout(rp_btn_row)
        self.sub_stack.addWidget(rp_page)

        # Page 2: Shaders
        shader_page = QWidget()
        shader_lay = QVBoxLayout(shader_page)
        shader_lay.setContentsMargins(0, 0, 0, 0)
        shader_lay.setSpacing(8)

        self.shader_table_header = QFrame()
        self.shader_table_header.setObjectName("ModTableHeader")
        self.shader_table_header.setStyleSheet(self.mod_table_header.styleSheet())
        shader_hdr_lay = QHBoxLayout(self.shader_table_header)
        shader_hdr_lay.setContentsMargins(10, 4, 16, 6)
        shader_hdr_lay.setSpacing(10)

        self._shader_hdr_name = QLabel("AD")
        self._shader_hdr_name.setObjectName("ModColHdr")
        shader_hdr_lay.addWidget(self._shader_hdr_name, 1)

        self._shader_hdr_size = QLabel("BOYUT")
        self._shader_hdr_size.setObjectName("ModColHdr")
        self._shader_hdr_size.setFixedWidth(_COL_VER_W)
        shader_hdr_lay.addWidget(self._shader_hdr_size, 0)

        self._shader_hdr_status = QLabel("DURUM")
        self._shader_hdr_status.setObjectName("ModColHdr")
        self._shader_hdr_status.setFixedWidth(_COL_STATUS_W)
        shader_hdr_lay.addWidget(self._shader_hdr_status, 0)

        self._shader_hdr_active = QLabel("AKTİF")
        self._shader_hdr_active.setObjectName("ModColHdr")
        self._shader_hdr_active.setFixedWidth(_COL_ACTIVE_W)
        self._shader_hdr_active.setAlignment(Qt.AlignCenter)
        shader_hdr_lay.addWidget(self._shader_hdr_active, 0)

        shader_hdr_del_spacer = QWidget()
        shader_hdr_del_spacer.setFixedWidth(_COL_DEL_W)
        shader_hdr_lay.addWidget(shader_hdr_del_spacer, 0)

        shader_table_wrap = QVBoxLayout()
        shader_table_wrap.setContentsMargins(0, 0, 0, 0)
        shader_table_wrap.setSpacing(0)
        shader_table_wrap.addWidget(self.shader_table_header)

        self.shader_list = QListWidget()
        self.shader_list.setObjectName("ShaderPackList")
        self.shader_list.setStyleSheet(MOD_ROW_QSS)
        shader_table_wrap.addWidget(self.shader_list, 1)
        shader_lay.addLayout(shader_table_wrap, 1)

        shader_btn_row = QHBoxLayout()
        shader_btn_row.addStretch(1)
        self.btn_shader_folder = QPushButton("Klasörü Aç")
        self.btn_shader_folder.setCursor(Qt.PointingHandCursor)
        self.btn_shader_folder.setStyleSheet(btn_style)
        self.btn_shader_folder.clicked.connect(lambda checked=False: self.open_shaders_folder())
        shader_btn_row.addWidget(self.btn_shader_folder)
        shader_lay.addLayout(shader_btn_row)
        self.sub_stack.addWidget(shader_page)

        # Page 3: Worlds (Saves)
        worlds_page = QWidget()
        w_lay = QVBoxLayout(worlds_page)
        w_lay.setContentsMargins(0, 0, 0, 0)
        w_lay.setSpacing(8)
        self.world_list = QListWidget()
        self.world_list.setStyleSheet(list_style)
        w_lay.addWidget(self.world_list, 1)
        w_btn_row = QHBoxLayout()
        self.btn_world_backup = QPushButton(".zip Yedekle")
        self.btn_world_backup.setCursor(Qt.PointingHandCursor)
        self.btn_world_backup.setStyleSheet(btn_style)
        self.btn_world_backup.clicked.connect(lambda checked=False: self.backup_selected_world())
        self.btn_world_folder = QPushButton("Klasörü Aç")
        self.btn_world_folder.setCursor(Qt.PointingHandCursor)
        self.btn_world_folder.setStyleSheet(btn_style)
        self.btn_world_folder.clicked.connect(lambda checked=False: self.open_worlds_folder())
        del_btn_style = "QPushButton { background-color: #171A2B; color: #FCA5A5; border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 8px; padding: 6px 12px; font-family: 'Segoe UI', sans-serif; font-size: 11px; font-weight: 600; } QPushButton:hover { background-color: rgba(239, 68, 68, 0.18); border-color: #EF4444; }"
        self.btn_world_del = QPushButton("Sil")
        self.btn_world_del.setCursor(Qt.PointingHandCursor)
        self.btn_world_del.setStyleSheet(del_btn_style)
        self.btn_world_del.clicked.connect(lambda checked=False: self.delete_selected_world())
        w_btn_row.addWidget(self.btn_world_backup)
        w_btn_row.addWidget(self.btn_world_folder)
        w_btn_row.addWidget(self.btn_world_del)
        w_lay.addLayout(w_btn_row)
        self.sub_stack.addWidget(worlds_page)

        # Page 4: Screenshots
        shots_page = QWidget()
        s_lay = QVBoxLayout(shots_page)
        s_lay.setContentsMargins(0, 0, 0, 0)
        s_lay.setSpacing(8)
        self.shot_list = QListWidget()
        self.shot_list.setIconSize(QSize(72, 42))
        self.shot_list.setStyleSheet(list_style)
        self.shot_list.itemDoubleClicked.connect(lambda item=None: self.open_selected_screenshot())
        s_lay.addWidget(self.shot_list, 1)
        s_btn_row = QHBoxLayout()
        self.btn_shot_copy = QPushButton("Panoya Kopyala")
        self.btn_shot_copy.setCursor(Qt.PointingHandCursor)
        self.btn_shot_copy.setStyleSheet(btn_style)
        self.btn_shot_copy.clicked.connect(lambda checked=False: self.copy_selected_screenshot())
        self.btn_shot_folder = QPushButton("Klasörü Aç")
        self.btn_shot_folder.setCursor(Qt.PointingHandCursor)
        self.btn_shot_folder.setStyleSheet(btn_style)
        self.btn_shot_folder.clicked.connect(lambda checked=False: self.open_screenshots_folder())
        self.btn_shot_del = QPushButton("Sil")
        self.btn_shot_del.setCursor(Qt.PointingHandCursor)
        self.btn_shot_del.setStyleSheet(del_btn_style)
        self.btn_shot_del.clicked.connect(lambda checked=False: self.delete_selected_screenshot())
        s_btn_row.addWidget(self.btn_shot_copy)
        s_btn_row.addWidget(self.btn_shot_folder)
        s_btn_row.addWidget(self.btn_shot_del)
        s_lay.addLayout(s_btn_row)
        self.sub_stack.addWidget(shots_page)

        # Page 5: Logs / Crash Analyzer
        logs_page = QWidget()
        l_lay = QVBoxLayout(logs_page)
        l_lay.setContentsMargins(0, 0, 0, 0)
        l_lay.setSpacing(8)
        self.lbl_crash_diagnosis = QLabel("")
        self.lbl_crash_diagnosis.setWordWrap(True)
        self.lbl_crash_diagnosis.setStyleSheet("background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; padding: 12px; font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #F1F5F9;")
        l_lay.addWidget(self.lbl_crash_diagnosis)
        self.log_viewer = QPlainTextEdit()
        self.log_viewer.setReadOnly(True)
        self.log_viewer.setMaximumBlockCount(3000)
        self.log_viewer.setStyleSheet("background-color: #0A0B13; color: #E2E8F0; font-family: Consolas, monospace; font-size: 11px; border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; padding: 6px;")
        l_lay.addWidget(self.log_viewer, 1)
        l_btn_row = QHBoxLayout()
        self.btn_log_refresh = QPushButton("Yenile")
        self.btn_log_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_log_refresh.setStyleSheet(btn_style)
        self.btn_log_refresh.clicked.connect(lambda checked=False: self.refresh_logs())
        self.btn_log_copy = QPushButton("Raporu Kopyala")
        self.btn_log_copy.setCursor(Qt.PointingHandCursor)
        self.btn_log_copy.setStyleSheet(btn_style)
        self.btn_log_copy.clicked.connect(lambda checked=False: self.copy_log_report())
        self.btn_log_folder = QPushButton("Log Klasörü")
        self.btn_log_folder.setCursor(Qt.PointingHandCursor)
        self.btn_log_folder.setStyleSheet(btn_style)
        self.btn_log_folder.clicked.connect(lambda checked=False: self.open_logs_folder())
        l_btn_row.addWidget(self.btn_log_refresh)
        l_btn_row.addWidget(self.btn_log_copy)
        l_btn_row.addWidget(self.btn_log_folder)
        l_lay.addLayout(l_btn_row)
        self.sub_stack.addWidget(logs_page)

        self._style_search_and_chips()
        self._style_sub_tabs()
        self.switch_sub_tab(0)

    def _resolve_theme_key(self) -> str:
        theme_key = getattr(self, "_active_theme", None)
        if not theme_key:
            try:
                win = self.window()
                if win and hasattr(win, "settings") and isinstance(win.settings, dict):
                    theme_key = win.settings.get("theme", "electric_amethyst")
            except Exception:
                theme_key = "electric_amethyst"
        return theme_key or "electric_amethyst"

    def _style_sub_tabs(self, theme_key=None):
        tok = _theme_tokens(theme_key or self._resolve_theme_key())
        lr, lg, lb = tok["lr"], tok["lg"], tok["lb"]
        self.sub_tab_group.setStyleSheet(f"""
            QFrame#SubTabGroup {{
                background-color: #0D0E18;
                border: none;
                border-radius: 10px;
            }}
            QFrame#SubTabGroup QPushButton#SubTabButton {{
                background-color: transparent;
                color: #94A3B8;
                border: 1px solid transparent;
                border-radius: 7px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 600;
                padding: 0px 8px;
            }}
            QFrame#SubTabGroup QPushButton#SubTabButton:hover {{
                background-color: rgba(255, 255, 255, 0.04);
                color: #F1F5F9;
                border: 1px solid transparent;
            }}
            QFrame#SubTabGroup QPushButton#SubTabButton[active="true"] {{
                background-color: #171A2B;
                color: #F1F5F9;
                border: 1px solid rgba({lr}, {lg}, {lb}, 0.45);
                font-weight: 600;
            }}
            QFrame#SubTabGroup QPushButton#SubTabButton[active="true"]:hover {{
                background-color: #171A2B;
                color: #FFFFFF;
                border: 1px solid rgba({lr}, {lg}, {lb}, 0.60);
            }}
            QFrame#SubTabGroup QLabel#SubTabText {{
                color: #94A3B8;
                background: transparent;
                border: none;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 600;
            }}
            QFrame#SubTabGroup QLabel#SubTabText[active="true"],
            QFrame#SubTabGroup QPushButton#SubTabButton:hover QLabel#SubTabText {{
                color: #F1F5F9;
            }}
            QFrame#SubTabGroup QLabel#SubTabCount {{
                color: #8391A7;
                background: transparent;
                border: none;
                font-family: 'Segoe UI', sans-serif;
                font-size: 11px;
                font-weight: 600;
            }}
        """)

    def _style_search_and_chips(self, theme_key=None):
        tok = _theme_tokens(theme_key or self._resolve_theme_key())
        prim_light = tok["primary_light"]
        if hasattr(self, "mod_search_input"):
            self.mod_search_input.setStyleSheet(f"""
                QLineEdit {{
                    background-color: #0D0E18;
                    color: #F1F5F9;
                    border: 1px solid rgba(255, 255, 255, 0.08);
                    border-radius: 8px;
                    padding: 0px 10px;
                    font-size: 12px;
                    font-family: 'Segoe UI', sans-serif;
                }}
                QLineEdit:hover {{
                    border-color: rgba(255, 255, 255, 0.16);
                }}
                QLineEdit:focus {{
                    border: 1px solid {prim_light};
                    background-color: #0D0E18;
                }}
            """)
        self._style_filter_chips()

    def _get_profile_root(self):
        if self.pdata and self.pdata.get("path"):
            return self.pdata["path"]
        if self.current_dir:
            return os.path.dirname(self.current_dir.rstrip("\\/"))
        return None

    def switch_sub_tab(self, index, play_sound=False):
        if play_sound and getattr(self, "sub_stack", None) and self.sub_stack.currentIndex() == index:
            return
        if play_sound and getattr(self, "sub_stack", None) and self.sub_stack.currentIndex() != index:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_bookshelf_insert()
            except Exception:
                pass
        self.sub_stack.setCurrentIndex(index)
        if hasattr(self, "install_engine_btn"):
            self.install_engine_btn.setVisible(index == 0)

        for i, btn in enumerate(self.sub_tab_btns):
            is_active = (i == index)
            if isinstance(btn, _CountTabButton):
                btn.set_active(is_active)
            else:
                _set_style_prop(btn, "active", "true" if is_active else "false")

        if index == 0:
            self.refresh_list()
        elif index == 1:
            self.refresh_resource_packs()
        elif index == 2:
            self.refresh_shaders()
        elif index == 3:
            self.refresh_worlds()
        elif index == 4:
            self.refresh_screenshots()
        elif index == 5:
            self.refresh_logs()

    def set_theme(self, theme_key: str):
        self._active_theme = theme_key
        self._style_sub_tabs(theme_key)
        self._style_search_and_chips(theme_key)
        try:
            tok = _theme_tokens(theme_key)
            lr, lg, lb = tok["lr"], tok["lg"], tok["lb"]
            prim_light = tok["primary_light"]
            tint = tok["tint"]

            list_style = f"QListWidget {{ background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.07); border-radius: 8px; outline: none; font-family: 'Segoe UI', sans-serif; }} QListWidget::item {{ border-bottom: 1px solid rgba(255, 255, 255, 0.05); padding: 8px; color: #F1F5F9; }} QListWidget::item:selected {{ background-color: #171A2B; color: {tint}; border: 1px solid {prim_light}; }}"
            btn_style = f"QPushButton {{ background-color: #171A2B; color: #CBD5E1; border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 8px; padding: 6px 12px; font-family: 'Segoe UI', sans-serif; font-size: 11px; font-weight: 600; }} QPushButton:hover {{ border: 1px solid rgba({lr}, {lg}, {lb}, 0.45); background-color: #1E2235; color: #FFFFFF; }} QPushButton:pressed {{ background-color: #121422; }}"
            del_btn_style = "QPushButton { background-color: #171A2B; color: #FCA5A5; border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 8px; padding: 6px 12px; font-family: 'Segoe UI', sans-serif; font-size: 11px; font-weight: 600; } QPushButton:hover { background-color: rgba(239, 68, 68, 0.18); border-color: #EF4444; }"

            if hasattr(self, "world_list"): self.world_list.setStyleSheet(list_style)
            if hasattr(self, "shot_list"): self.shot_list.setStyleSheet(list_style)
            for b in [
                getattr(self, "btn_rp_folder", None),
                getattr(self, "btn_shader_folder", None),
                getattr(self, "btn_world_backup", None),
                getattr(self, "btn_world_folder", None),
                getattr(self, "btn_shot_copy", None),
                getattr(self, "btn_shot_folder", None),
                getattr(self, "btn_log_refresh", None),
                getattr(self, "btn_log_copy", None),
                getattr(self, "btn_log_folder", None),
            ]:
                if b: b.setStyleSheet(btn_style)
            if hasattr(self, "btn_world_del") and self.btn_world_del: self.btn_world_del.setStyleSheet(del_btn_style)
            if hasattr(self, "btn_shot_del") and self.btn_shot_del: self.btn_shot_del.setStyleSheet(del_btn_style)

            if hasattr(self, "lbl_crash_diagnosis") and not ("Diagnosis:" in self.lbl_crash_diagnosis.text() or "Teşhis:" in self.lbl_crash_diagnosis.text() or "Crash" in self.lbl_crash_diagnosis.text() or "hata ile kapandı" in self.lbl_crash_diagnosis.text()):
                self.lbl_crash_diagnosis.setStyleSheet("background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; padding: 12px; font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #F1F5F9;")
        except Exception:
            pass

    def set_language(self, lang="tr"):
        self.lang = lang
        en = is_en(lang)
        tab_labels = (
            ["Mods", "Resource Packs", "Shaders", "Worlds", "Screenshots", "Logs·Crash"]
            if en else
            ["Modlar", "Kaynak Paketleri", "Shaderlar", "Dünyalar", "Ekran Görüntüleri", "Log·Çökme"]
        )
        for i, lbl in enumerate(tab_labels):
            self.sub_tab_btns[i].setText(lbl)
        if hasattr(self, "_hdr_mod"):
            self._hdr_mod.setText("MOD")
            self._hdr_ver.setText(tx("VERSION", "SÜRÜM", lang))
            self._hdr_status.setText(tx("STATUS", "DURUM", lang))
            self._hdr_active.setText(tx("ACTIVE", "AKTİF", lang))
        if hasattr(self, "_rp_hdr_name"):
            self._rp_hdr_name.setText(tx("NAME", "AD", lang))
            self._rp_hdr_size.setText(tx("SIZE", "BOYUT", lang))
            self._rp_hdr_status.setText(tx("STATUS", "DURUM", lang))
            self._rp_hdr_active.setText(tx("ACTIVE", "AKTİF", lang))
        if hasattr(self, "btn_rp_folder"):
            self.btn_rp_folder.setText(tx("Open Folder", "Klasörü Aç", lang))
        if hasattr(self, "_shader_hdr_name"):
            self._shader_hdr_name.setText(tx("NAME", "AD", lang))
            self._shader_hdr_size.setText(tx("SIZE", "BOYUT", lang))
            self._shader_hdr_status.setText(tx("STATUS", "DURUM", lang))
            self._shader_hdr_active.setText(tx("ACTIVE", "AKTİF", lang))
        if hasattr(self, "btn_shader_folder"):
            self.btn_shader_folder.setText(tx("Open Folder", "Klasörü Aç", lang))
        if hasattr(self, "shader_list"):
            if self.shader_list.count() == 1:
                only_item = self.shader_list.item(0)
                if self.shader_list.itemWidget(only_item) is None and only_item.flags() == Qt.NoItemFlags:
                    only_item.setText(tx("No shaders found in this profile.", "Bu profilde henüz shader yok.", lang))
            for i in range(self.shader_list.count()):
                w = self.shader_list.itemWidget(self.shader_list.item(i))
                if w and hasattr(w, "set_language"):
                    w.set_language(lang)
        if hasattr(self, "btn_mods_folder"):
            self.btn_mods_folder.setText(tx("Folder", "Klasör", lang))
            self.btn_mods_folder.setToolTip(tx("Open the profile's mods folder", "Profilin mods klasörünü aç", lang))
        if hasattr(self, "rp_list"):
            for i in range(self.rp_list.count()):
                w = self.rp_list.itemWidget(self.rp_list.item(i))
                if w and hasattr(w, "set_language"):
                    w.set_language(lang)
        if hasattr(self, "install_engine_btn"):
            self.install_engine_btn.setText(tx("Install Loader", "Motor Kur (Forge/Fabric)", lang))
        if hasattr(self, "mod_search_input"):
            self.mod_search_input.setPlaceholderText(tx("Search installed mods...", "Modlarda ara...", lang))
        if hasattr(self, "mod_search_input") and hasattr(self, "_filter_mods"):
            self._filter_mods(self.mod_search_input.text())
        if hasattr(self, "mod_list"):
            for i in range(self.mod_list.count()):
                w = self.mod_list.itemWidget(self.mod_list.item(i))
                if w and hasattr(w, "set_language"):
                    w.set_language(lang)
        self.btn_world_backup.setText(tx("Backup .zip", ".zip Yedekle", lang))
        self.btn_world_folder.setText(tx("Open Folder", "Klasörü Aç", lang))
        self.btn_world_del.setText(tx("Delete", "Sil", lang))
        self.btn_shot_copy.setText(tx("Copy Image", "Panoya Kopyala", lang))
        self.btn_shot_folder.setText(tx("Open Folder", "Klasörü Aç", lang))
        self.btn_shot_del.setText(tx("Delete", "Sil", lang))
        self.btn_log_refresh.setText(tx("Refresh", "Yenile", lang))
        self.btn_log_copy.setText(tx("Copy Report", "Raporu Kopyala", lang))
        self.btn_log_folder.setText(tx("Logs Folder", "Log Klasörü", lang))

    def open_engine_installer(self):
        if not self.pdata or not self.pid or not self.main_window:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                self,
                tx("Info", "Bilgi"),
                tx("Please select a profile first.", "Lütfen önce bir profil seçin.")
            )
            return
        from engine_installer import EngineInstallDialog
        dlg = EngineInstallDialog(self.pdata, self.pid, self.main_window, parent=self)
        dlg.exec()
        
    def load_mods(self, mods_dir, pdata=None, pid=None, main_window=None):
        dir_mtime = os.path.getmtime(mods_dir) if mods_dir and os.path.exists(mods_dir) else 0
        loaded_count = getattr(self, "_last_loaded_count", -1)
        loaded_matches = (
            getattr(self, "_is_batch_loading", False)
            or (loaded_count == 0 and self.mod_list.count() == 1)
            or (loaded_count > 0 and loaded_count == self.mod_list.count())
        )
        if (
            getattr(self, "current_dir", None) == mods_dir
            and getattr(self, "pid", None) == pid
            and getattr(self, "_last_dir_mtime", -1) == dir_mtime
            and loaded_matches
        ):
            if pdata is not None:
                self.pdata = pdata  # runtime change swaps the dict; keep version/loader current
            return

        self._mod_load_gen = getattr(self, "_mod_load_gen", 0) + 1
        self._is_batch_loading = False
        self._last_loaded_count = -1
        self.current_dir = mods_dir
        self.pdata = pdata
        self.pid = pid
        self._last_dir_mtime = dir_mtime
        self.main_window = main_window
        if hasattr(self, "mod_search_input"):
            self.mod_search_input.blockSignals(True)
            self.mod_search_input.clear()
            self.mod_search_input.blockSignals(False)
        if hasattr(self, "filter_chips"):
            self.mod_filter = "all"
            for k, chip in self.filter_chips.items():
                chip.setChecked(k == "all")
        if main_window and hasattr(main_window, "settings"):
            new_lang = (main_window.settings or {}).get("language", "tr")
            if getattr(self, "lang", None) != new_lang:
                self.set_language(new_lang)
            
        self._update_rp_count_badge()
        self._update_shader_count_badge()
        self.switch_sub_tab(self.sub_stack.currentIndex())

    def _set_mod_filter(self, key):
        self.mod_filter = key
        for k, chip in self.filter_chips.items():
            chip.setChecked(k == key)
        self._filter_mods()

    def _style_filter_chips(self):
        tok = _theme_tokens(self._resolve_theme_key())
        prim_light = tok["primary_light"]
        if hasattr(self, "update_all_btn"):
            self.update_all_btn.setStyleSheet(
                "QPushButton#ModUpdateAllBtn { background-color: transparent; color: #22D3EE;"
                " border: 1px solid rgba(6, 182, 212, 0.45); border-radius: 8px; padding: 0px 10px;"
                " font-size: 12px; font-weight: 600; font-family: 'Segoe UI', sans-serif; }"
                " QPushButton#ModUpdateAllBtn:hover { background-color: rgba(6, 182, 212, 0.14); color: #67E8F9; }"
                " QPushButton#ModUpdateAllBtn:disabled { background-color: transparent; color: #64748B; border-color: rgba(255, 255, 255, 0.10); }"
            )
        chip_qss = (
            "QPushButton#ModFilterChip { background-color: #171A2B; color: #94A3B8;"
            " border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; padding: 0px 10px;"
            " font-size: 12px; font-weight: 600; font-family: 'Segoe UI', sans-serif; }"
            f" QPushButton#ModFilterChip:checked {{ background-color: #171A2B; color: #F1F5F9; border: 1px solid {prim_light}; }}"
            " QPushButton#ModFilterChip:hover { color: #F1F5F9; border-color: rgba(255, 255, 255, 0.18); }"
            f" QPushButton#ModFilterChip:checked:hover {{ border-color: {prim_light}; }}"
        )
        for chip in self.filter_chips.values():
            chip.setStyleSheet(chip_qss)
        if hasattr(self, "btn_mods_folder"):
            self.btn_mods_folder.setStyleSheet(chip_qss)

    def _refresh_filter_counts(self, total, disabled, updates):
        if not hasattr(self, "filter_chips"):
            return
        self.filter_chips["all"].setText(f"{tx('All', 'Tümü', self.lang)} {total}")
        self.filter_chips["disabled"].setText(f"{tx('Disabled', 'Kapalı', self.lang)} {disabled}")
        self.filter_chips["updates"].setText(f"{tx('Updates', 'Güncelleme var', self.lang)} {updates}")
        self.filter_chips["updates"].setVisible(bool(self._updates))
        if not self._updates and self.mod_filter == "updates":
            self._set_mod_filter("all")  # the chip just vanished; don't strand the user on an empty list
            return
        if hasattr(self, "update_all_btn"):
            busy = _thread_alive(getattr(self, "_apply_thread", None))
            self.update_all_btn.setVisible(busy or (self.mod_filter == "updates" and bool(self._update_files)))
            if not busy:
                self.update_all_btn.setEnabled(True)
                self.update_all_btn.setText(f"{tx('Update all', 'Tümünü güncelle', self.lang)} ({len(self._update_files)})")

    def _update_all_mods(self):
        files = dict(getattr(self, "_update_files", {}))
        if not files or not self.current_dir or _thread_alive(getattr(self, "_apply_thread", None)):
            return
        msg = tx(f"Download and install {len(files)} mod updates? Old files are replaced.",
                 f"{len(files)} mod güncellemesi indirilip kurulsun mu? Eski dosyaların yerini alacak.")
        if QMessageBox.question(self, tx("Update all", "Hepsini güncelle"), msg, QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.update_all_btn.setEnabled(False)
        self._on_update_progress(0, len(files))
        self._apply_thread = ModUpdateApplyThread(self.current_dir, files, parent=self)
        # Bound methods (not lambdas) so the slots run queued on the GUI thread.
        self._apply_thread.progress.connect(self._on_update_progress)
        self._apply_thread.updates_applied.connect(self._on_updates_applied)
        self._apply_thread.finished.connect(self._apply_thread.deleteLater)
        self._apply_threads = [t for t in getattr(self, "_apply_threads", []) if _thread_alive(t)] + [self._apply_thread]
        self._apply_thread.start()

    def _on_update_progress(self, done, total):
        self.update_all_btn.setText(f"{tx('Updating', 'Güncelleniyor', self.lang)} {done}/{total}")

    def _on_updates_applied(self, mods_dir, done, failed):
        for key in [k for k in _UPDATE_CACHE if k[0] == mods_dir]:
            del _UPDATE_CACHE[key]  # the folder changed; recheck instead of showing stale badges
        self._apply_thread = None
        if mods_dir == self.current_dir:
            self._set_mod_filter("all")
            self.refresh_list()
        if failed:
            QMessageBox.warning(self, tx("Update all", "Hepsini güncelle"), tx(
                f"{len(done)} updated, {len(failed)} failed (old files kept). Close the game and try again.",
                f"{len(done)} güncellendi, {len(failed)} başarısız (eski dosyalar korundu). Oyunu kapatıp tekrar dene."))

    def _filter_mods(self, query: str = None):
        if query is None:
            query = self.mod_search_input.text() if hasattr(self, "mod_search_input") else ""
        query = query.strip().lower()
        mode = getattr(self, "mod_filter", "all")
        updates = getattr(self, "_updates", {})
        visible_count = 0
        total_count = disabled_count = update_count = 0
        for i in range(self.mod_list.count()):
            item = self.mod_list.item(i)
            if item.flags() == Qt.NoItemFlags:
                continue
            total_count += 1
            fname = os.path.basename(item.data(MOD_PATH_ROLE) or "")
            is_disabled = fname.lower().endswith(".disabled")
            has_update = bool(fname) and _mod_key(fname) in updates
            disabled_count += is_disabled
            update_count += has_update
            search_str = item.data(Qt.UserRole)
            matches = (not query) or (query in (search_str or ""))
            if mode == "disabled":
                matches = matches and is_disabled
            elif mode == "updates":
                matches = matches and has_update
            item.setHidden(not matches)
            if matches:
                visible_count += 1
        total_expected = len(getattr(self, "_pending_mods", [])) if getattr(self, "_pending_mods", None) else total_count
        self._update_mod_count_label(visible_count, total_expected)
        self._refresh_filter_counts(total_expected, disabled_count, update_count)
        self._schedule_materialize()

    def _row_widget(self, item):
        """The row widget for a mod item, built on first need (only on-screen rows get one)."""
        w = self.mod_list.itemWidget(item)
        path = item.data(MOD_PATH_ROLE)
        if w is None and path:
            w = ModItemWidget(path, self, lang=self.lang)
            w.list_item = item
            self.mod_list.setItemWidget(item, w)
            self._apply_name_to_item(item)
        return w

    def _schedule_materialize(self):
        timer = getattr(self, "_materialize_timer", None)
        if timer is None:
            from PySide6.QtCore import QTimer
            timer = self._materialize_timer = QTimer(self)  # owned by the panel: never fires after it is gone
            timer.setSingleShot(True)
            timer.setInterval(0)
            timer.timeout.connect(self._materialize_visible)
        if not timer.isActive():
            timer.start()

    def _materialize_visible(self):
        lst = self.mod_list
        if not lst.isVisible():
            return  # built when the viewport is shown (eventFilter)
        from PySide6.QtCore import QPoint
        height = lst.viewport().height()
        start = lst.indexAt(QPoint(1, 1)).row()
        for i in range(max(start, 0), lst.count()):
            item = lst.item(i)
            if item.isHidden() or not item.data(MOD_PATH_ROLE):
                continue
            if lst.visualItemRect(item).top() > height:
                break
            self._row_widget(item)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if event.type() in (QEvent.Resize, QEvent.Show) and hasattr(self, "mod_list") and obj is self.mod_list.viewport():
            self._schedule_materialize()
        return super().eventFilter(obj, event)

    def _update_mod_count_label(self, visible_count: int, total_count: int):
        if not hasattr(self, "sub_tab_btns") or not self.sub_tab_btns:
            return
        query = self.mod_search_input.text().strip() if hasattr(self, "mod_search_input") else ""
        count_txt = f"{visible_count}/{total_count}" if query else str(total_count)
        first_tab = self.sub_tab_btns[0]
        if isinstance(first_tab, _CountTabButton):
            first_tab.set_count_text(count_txt)
        elif hasattr(self, "mod_count_lbl"):
            self.mod_count_lbl.setText(count_txt)
        
    def refresh_list(self):
        self._mod_load_gen = getattr(self, "_mod_load_gen", 0) + 1
        gen = self._mod_load_gen
        self.mod_list.clear()
        empty_txt = tx("No mods installed in this profile.", "Bu profilde henüz mod yok.", self.lang)
        if not self.current_dir or not os.path.exists(self.current_dir):
            self._last_loaded_count = 0
            self._is_batch_loading = False
            self._pending_mods = []
            self._updates = {}
            self._update_files = {}
            self._conflicts = {}
            item = QListWidgetItem(empty_txt)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.mod_list.addItem(item)
            self._update_mod_count_label(0, 0)
            self._refresh_filter_counts(0, 0, 0)
            return
            
        mods = [f for f in os.listdir(self.current_dir) if f.lower().endswith((".jar", ".jar.disabled", ".pak", ".pak.disabled"))]
        
        if not mods:
            self._last_loaded_count = 0
            self._is_batch_loading = False
            self._pending_mods = []
            self._updates = {}
            self._update_files = {}
            self._conflicts = {}
            item = QListWidgetItem(empty_txt)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.mod_list.addItem(item)
            self._update_mod_count_label(0, 0)
            self._refresh_filter_counts(0, 0, 0)
            return
            
        mods.sort()
        self._pending_mods = mods
        self._pending_idx = 0
        self._last_loaded_count = len(mods)
        self._is_batch_loading = True
        self._names = {}
        self._interrupt_workers()  # results of older runs are dropped by gen anyway; stop their disk/network work
        self._load_mod_batch(gen, initial=True)  # starts the workers once the last row is built

    def _start_mod_workers(self, mods, gen):
        # Started only after the rows exist: running them alongside row building made the GUI thread
        # wait on the GIL behind zip parsing / hashing (100-300 ms hitches on 300+ mod profiles).
        self._meta_thread = ModMetadataThread(self.current_dir, mods, gen, parent=self)
        self._meta_thread.names_ready.connect(self._on_names_ready)
        self._meta_thread.finished.connect(self._meta_thread.deleteLater)
        self._meta_threads = [t for t in getattr(self, "_meta_threads", []) if _thread_alive(t)] + [self._meta_thread]
        self._meta_thread.start()
        self._start_update_check(mods, gen)

    def _start_update_check(self, mods, gen):
        self._updates = {}
        self._update_files = {}
        pdata = getattr(self, "pdata", None)
        if not pdata:
            return  # Dungeons / no profile: nothing to check against Modrinth
        from mod_manager import detect_profile_loader
        from runtime_provisioner import RuntimeProvisioner
        loader = detect_profile_loader(pdata) or ""
        mc_version = pdata.get("game_version") or RuntimeProvisioner.extract_base_version(pdata.get("version"), default=None) or ""
        cache_key = (self.current_dir, getattr(self, "_last_dir_mtime", -1))
        if cache_key in _UPDATE_CACHE:
            self._update_cache_key = None
            self._on_updates_ready(gen, _UPDATE_CACHE[cache_key])
            return
        self._update_cache_key = cache_key
        self._update_thread = ModUpdateCheckThread(self.current_dir, mods, loader, mc_version, gen, parent=self)
        # Bound method (not a lambda) so the slot runs queued on the GUI thread.
        self._update_thread.updates_ready.connect(self._on_updates_ready)
        self._update_thread.finished.connect(self._update_thread.deleteLater)
        self._update_threads = [t for t in getattr(self, "_update_threads", []) if _thread_alive(t)] + [self._update_thread]
        self._update_thread.start()

    def _on_updates_ready(self, gen, updates):
        if gen != getattr(self, "_mod_load_gen", 0):
            return
        if getattr(self, "_update_cache_key", None):
            _UPDATE_CACHE[self._update_cache_key] = dict(updates)
        self._update_files = dict(updates)
        self._updates = {k: v["version"] for k, v in updates.items()}
        for i in range(self.mod_list.count()):
            self._apply_name_to_item(self.mod_list.item(i))
        self._filter_mods()

    def _interrupt_workers(self):
        for t in getattr(self, "_meta_threads", []) + getattr(self, "_update_threads", []):
            if _thread_alive(t):
                t.requestInterruption()

    def stop_background_threads(self):
        """Called on app quit: a QThread destroyed while running aborts the process.
        Workers check interruption per file and the HTTP call times out in ≤15 s, so an unbounded wait ends."""
        self._interrupt_workers()
        for t in getattr(self, "_apply_threads", []):
            if _thread_alive(t):
                t.requestInterruption()  # stops between files; each swap is atomic
        for t in getattr(self, "_meta_threads", []) + getattr(self, "_update_threads", []) + getattr(self, "_apply_threads", []):
            if _thread_alive(t):
                t.wait()
        for t in [getattr(self, "_thumb_thread", None)] + getattr(self, "_old_thumb_threads", []):
            if _thread_alive(t):
                t.requestInterruption()
                t.wait(3000)
        scanner = getattr(self, "_world_scanner_thread", None)
        if _thread_alive(scanner):
            scanner.requestInterruption()
            scanner.wait(3000)  # listdir-only scan; a running QThread on exit aborts the process

    def _recompute_conflicts(self):
        entries = []
        names_map = getattr(self, "_names", {})
        for i in range(self.mod_list.count()):
            item = self.mod_list.item(i)
            path = item.data(MOD_PATH_ROLE)
            if not path:
                continue
            fname = os.path.basename(path)
            key = _mod_key(fname)
            meta = names_map.get(key)
            disp_name = meta[0] if meta else ""
            entries.append({
                "key": key,
                "filename": fname,
                "name": disp_name,
                "enabled": not fname.lower().endswith(".disabled"),
            })
        self._conflicts = find_conflicts(entries)
        for i in range(self.mod_list.count()):
            item = self.mod_list.item(i)
            w = self.mod_list.itemWidget(item)
            if w is None:
                continue
            path = item.data(MOD_PATH_ROLE)
            if path:
                w.set_conflict(self._conflicts.get(_mod_key(os.path.basename(path))))

    def _on_names_ready(self, gen, names):
        if gen != getattr(self, "_mod_load_gen", 0):
            return  # results for a list that has since been reloaded
        self._names = names
        self._recompute_conflicts()
        for i in range(self.mod_list.count()):
            self._apply_name_to_item(self.mod_list.item(i))
        self._filter_mods()

    def _apply_name_to_item(self, item):
        path = item.data(MOD_PATH_ROLE)
        if not path:
            return
        w = self.mod_list.itemWidget(item)
        fname = os.path.basename(path)
        key = _mod_key(fname)
        name = getattr(self, "_names", {}).get(key)
        if name:
            item.setData(Qt.UserRole, f"{name[0]} {name[1]} {fname}".lower())
        if w is None:
            return
        w.set_conflict(getattr(self, "_conflicts", {}).get(key))
        w.set_update_badge(getattr(self, "_updates", {}).get(key))
        if name:
            w.apply_display_name(*name)

    def _load_mod_batch(self, gen, initial=False):
        if getattr(self, "_mod_load_gen", 0) != gen:
            return
        # Items are cheap; the heavy row widgets are built lazily for visible rows (_materialize_visible),
        # so the whole list is created in one pass whatever the jar count.
        from mod_metadata import fast_display_name
        self.mod_list.setUpdatesEnabled(False)
        self.mod_list.blockSignals(True)
        try:
            for mod in self._pending_mods[self._pending_idx:]:
                path = os.path.join(self.current_dir, mod)
                display_fn = mod[:-9] if mod.lower().endswith(".disabled") else mod
                title, subtitle, _unknown = fast_display_name(display_fn)
                item = QListWidgetItem(self.mod_list)
                item.setSizeHint(QSize(100, _MOD_ROW_HEIGHT))
                item.setData(MOD_PATH_ROLE, path)
                item.setData(Qt.UserRole, f"{title} {subtitle} {mod}".lower())
                self._apply_name_to_item(item)
        finally:
            self.mod_list.blockSignals(False)
            self.mod_list.setUpdatesEnabled(True)
        self._pending_idx = len(self._pending_mods)
        self._last_loaded_count = len(self._pending_mods)
        self._is_batch_loading = False
        self._recompute_conflicts()
        self._filter_mods()  # one pass: search + chip filter, counts; schedules the visible rows
        self._start_mod_workers(self._pending_mods, gen)

    def _scan_resource_packs(self):
        root = self._get_profile_root()
        if not root:
            return None, None, []
        rp_dir = os.path.join(root, "resourcepacks")
        options_path = os.path.join(root, "options.txt")
        if not os.path.isdir(rp_dir):
            return rp_dir, options_path, []
        entries = []
        try:
            with os.scandir(rp_dir) as it:
                for entry in it:
                    try:
                        if entry.is_dir():
                            entries.append((entry.name, entry.path, "—"))
                        elif entry.is_file() and entry.name.lower().endswith(".zip"):
                            entries.append((entry.name, entry.path, _format_size(entry.stat().st_size)))
                    except OSError:
                        continue
        except OSError:
            return rp_dir, options_path, []
        entries.sort(key=lambda e: e[0].lower())
        return rp_dir, options_path, entries

    def _update_rp_count_badge(self, count=None):
        if not hasattr(self, "sub_tab_btns") or len(self.sub_tab_btns) < 2:
            return
        if count is None:
            _, _, entries = self._scan_resource_packs()
            count = len(entries)
        rp_tab = self.sub_tab_btns[1]
        if isinstance(rp_tab, _CountTabButton):
            rp_tab.set_count_text(str(count))

    def refresh_resource_packs(self):
        self.rp_list.clear()
        rp_dir, options_path, entries = self._scan_resource_packs()
        self._update_rp_count_badge(len(entries))
        if not entries:
            empty_txt = tx(
                "No resource packs found in this profile.",
                "Bu profilde henüz kaynak paketi yok.",
                self.lang,
            )
            item = QListWidgetItem(empty_txt)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.rp_list.addItem(item)
            return
        enabled_set = read_enabled_resource_packs(options_path)
        for name, path, size_text in entries:
            item = QListWidgetItem(self.rp_list)
            item.setSizeHint(QSize(100, _MOD_ROW_HEIGHT))
            item.setData(Qt.UserRole, path)
            w = ResourcePackItemWidget(
                path, name, size_text, name in enabled_set, options_path, self, lang=self.lang
            )
            self.rp_list.setItemWidget(item, w)

    def open_mods_folder(self):
        root = self._get_profile_root()
        if not root:
            return
        mods_dir = self.current_dir or os.path.join(root, "mods")  # Dungeons uses Paks/~mods
        try:
            os.makedirs(mods_dir, exist_ok=True)
        except OSError:
            pass
        safe_open_path(mods_dir)

    def _warn_no_selection(self):
        QMessageBox.information(self, tx("Nothing selected", "Seçim yok"),
                                tx("Select an item in the list first.", "Önce listeden bir öğe seçin."))

    def open_resource_packs_folder(self):
        root = self._get_profile_root()
        if not root:
            return
        rp_dir = os.path.join(root, "resourcepacks")
        os.makedirs(rp_dir, exist_ok=True)
        safe_open_path(rp_dir)

    def _scan_shaders(self):
        root = self._get_profile_root()
        if not root:
            return None, []
        sp_dir = os.path.join(root, "shaderpacks")
        if not os.path.isdir(sp_dir):
            return sp_dir, []
        entries = []
        try:
            with os.scandir(sp_dir) as it:
                for entry in it:
                    try:
                        if entry.is_dir():
                            entries.append((entry.name, entry.path, "—"))
                        elif entry.is_file() and entry.name.lower().endswith(".zip"):
                            entries.append((entry.name, entry.path, _format_size(entry.stat().st_size)))
                    except OSError:
                        continue
        except OSError:
            return sp_dir, []
        entries.sort(key=lambda e: e[0].lower())
        return sp_dir, entries

    def _update_shader_count_badge(self, count=None):
        if not hasattr(self, "sub_tab_btns") or len(self.sub_tab_btns) < 3:
            return
        if count is None:
            _, entries = self._scan_shaders()
            count = len(entries)
        shader_tab = self.sub_tab_btns[2]
        if isinstance(shader_tab, _CountTabButton):
            shader_tab.set_count_text(str(count))

    def _sync_active_shader_rows(self, active_name):
        if not hasattr(self, "shader_list"):
            return
        for i in range(self.shader_list.count()):
            w = self.shader_list.itemWidget(self.shader_list.item(i))
            if w and hasattr(w, "set_active"):
                w.set_active(bool(active_name) and w.shader_name == active_name)

    def refresh_shaders(self):
        self.shader_list.clear()
        _sp_dir, entries = self._scan_shaders()
        self._update_shader_count_badge(len(entries))
        if not entries:
            empty_txt = tx(
                "No shaders found in this profile.",
                "Bu profilde henüz shader yok.",
                self.lang,
            )
            item = QListWidgetItem(empty_txt)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.shader_list.addItem(item)
            return
        active_name = read_active_shader(self._get_profile_root())
        for name, path, size_text in entries:
            item = QListWidgetItem(self.shader_list)
            item.setSizeHint(QSize(100, _MOD_ROW_HEIGHT))
            item.setData(Qt.UserRole, path)
            w = ShaderPackItemWidget(
                path, name, size_text, name == active_name, self, lang=self.lang
            )
            self.shader_list.setItemWidget(item, w)

    def open_shaders_folder(self):
        root = self._get_profile_root()
        if not root:
            return
        sp_dir = os.path.join(root, "shaderpacks")
        os.makedirs(sp_dir, exist_ok=True)
        safe_open_path(sp_dir)

    def refresh_worlds(self):
        import datetime
        self.world_list.clear()
        root = self._get_profile_root()
        saves_dir = os.path.join(root, "saves") if root else None
        if not saves_dir or not os.path.exists(saves_dir):
            item = QListWidgetItem(tx("No saved worlds found.", "Bu profilde henüz kayıtlı dünya yok."))
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.world_list.addItem(item)
            return
        worlds = [d for d in os.listdir(saves_dir) if os.path.isdir(os.path.join(saves_dir, d))]
        if not worlds:
            item = QListWidgetItem(tx("No saved worlds found.", "Bu profilde henüz kayıtlı dünya yok."))
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.world_list.addItem(item)
            return

        # Instant display with fast level.dat mtime (0ms UI freeze)
        for w in sorted(worlds):
            w_path = os.path.join(saves_dir, w)
            level_dat = os.path.join(w_path, "level.dat")
            latest_mtime = os.path.getmtime(level_dat) if os.path.exists(level_dat) else os.path.getmtime(w_path)
            dt_str = datetime.datetime.fromtimestamp(latest_mtime).strftime("%Y-%m-%d %H:%M")
            calc_txt = tx("calculating...", "hesaplanıyor...")
            item = QListWidgetItem(f"{w}   •   {calc_txt}   •   {dt_str}")
            item.setData(Qt.UserRole, w_path)
            self.world_list.addItem(item)

        # Background thread for deep disk size scanning without blocking GUI
        if getattr(self, "_world_scanner_thread", None) and self._world_scanner_thread.isRunning():
            if getattr(self._world_scanner_thread, "saves_dir", None) == saves_dir:
                return
            try:
                self._world_scanner_thread.worlds_scanned.disconnect()
            except Exception:
                pass
        self._world_scanner_thread = WorldScannerThread(saves_dir, parent=self)
        self._world_scanner_thread.worlds_scanned.connect(self._on_worlds_scanned)
        self._world_scanner_thread.start()

    def _on_worlds_scanned(self, results):
        if not results:
            return
        res_map = {path: (size_mb, dt_str, name) for name, path, size_mb, dt_str in results}
        for i in range(self.world_list.count()):
            item = self.world_list.item(i)
            w_path = item.data(Qt.UserRole)
            if w_path in res_map:
                size_mb, dt_str, name = res_map[w_path]
                item.setText(f"{name}   •   {size_mb:.1f} MB   •   {dt_str}")


    def backup_selected_world(self):
        import datetime
        item = self.world_list.currentItem()
        w_path = item.data(Qt.UserRole) if item else None
        if not w_path or not os.path.exists(w_path):
            QMessageBox.information(self, tx("Info", "Bilgi"), tx("Please select a world first.", "Lütfen önce listeden bir dünya seçin."))
            return

        if getattr(self, '_world_backup_thread', None) and self._world_backup_thread.isRunning():
            QMessageBox.warning(self, tx("Warning", "Uyarı"), tx("A backup is already in progress, please wait.", "Zaten devam eden bir yedekleme var, lütfen bekleyin."))
            return

        root = self._get_profile_root()
        backups_dir = os.path.join(root, "backups")
        os.makedirs(backups_dir, exist_ok=True)
        w_name = os.path.basename(w_path)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        base_zip = os.path.join(backups_dir, f"{w_name}_{stamp}")

        try:
            from sound_manager import SoundManager
            SoundManager.get_instance().play_click()
        except Exception:
            pass

        self.btn_world_backup.setEnabled(False)
        self.btn_world_backup.setText(tx("Archiving...", "Zipleniyor..."))

        self._world_backup_thread = WorldBackupThread(base_zip, w_path, parent=self)
        self._world_backup_thread.backup_finished.connect(self._on_world_backup_finished)
        self._world_backup_thread.start()

    def _on_world_backup_finished(self, success, result):
        self.btn_world_backup.setEnabled(True)
        self.btn_world_backup.setText(tx("Backup .zip", ".zip Yedekle"))
        if success:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_levelup()
            except Exception:
                pass
            QMessageBox.information(
                self,
                tx("Backup Created", "Yedek Alındı"),
                f"{tx('World backed up to:', 'Dünya başarıyla yedeklendi:')}\n{result}"
            )
        else:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            QMessageBox.warning(self, tx("Error", "Hata"), result)

    def open_worlds_folder(self):
        root = self._get_profile_root()
        if not root:
            return
        saves_dir = os.path.join(root, "saves")
        os.makedirs(saves_dir, exist_ok=True)
        safe_open_path(saves_dir)

    def delete_selected_world(self):
        import shutil
        item = self.world_list.currentItem()
        w_path = item.data(Qt.UserRole) if item else None
        if not w_path or not os.path.exists(w_path):
            self._warn_no_selection()
            return
        root = self._get_profile_root()
        if not root:
            return
        saves_real = os.path.realpath(os.path.join(root, "saves"))
        w_real = os.path.realpath(w_path)
        if not (w_real.startswith(saves_real + os.sep) and os.path.isdir(w_real)):
            return
        w_name = os.path.basename(w_real)
        msg = tx(f"Delete world '{w_name}' permanently?", f"'{w_name}' dünyasını kalıcı olarak silmek istediğinize emin misiniz?")
        if QMessageBox.question(self, tx("Confirm", "Onay"), msg, QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_break()
            except Exception:
                pass
            try:
                shutil.rmtree(w_real)
                self.refresh_worlds()
            except Exception as e:
                QMessageBox.warning(self, tx("Error", "Hata"), str(e))

    def refresh_screenshots(self):
        import datetime
        from PySide6.QtGui import QIcon, QPixmap
        self.shot_list.clear()
        self._shot_items = {}
        self._start_thumb_thread([])  # stop the previous profile's decoder even if this one has no shots
        root = self._get_profile_root()
        shots_dir = os.path.join(root, "screenshots") if root else None
        empty_txt = tx("No screenshots yet.", "Bu profilde henüz ekran görüntüsü yok.")
        if not shots_dir or not os.path.exists(shots_dir):
            item = QListWidgetItem(empty_txt)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.shot_list.addItem(item)
            return

        try:
            with os.scandir(shots_dir) as entries:
                valid_entries = [
                    (e.name, e.path, e.stat().st_mtime)
                    for e in entries
                    if e.is_file() and e.name.lower().endswith((".png", ".jpg", ".jpeg"))
                ]
        except Exception:
            valid_entries = []

        if not valid_entries:
            item = QListWidgetItem(empty_txt)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.shot_list.addItem(item)
            return

        valid_entries.sort(key=lambda item: item[2], reverse=True)
        self._shot_items = {}
        pending = []
        for fname, fpath, mtime in valid_entries:
            dt_str = datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
            item = QListWidgetItem(f"{fname}   •   {dt_str}")
            cached_icon = _SCREENSHOT_ICON_CACHE.get((fpath, mtime))
            if cached_icon is not None:
                item.setIcon(cached_icon)
            else:
                pending.append((fpath, mtime))
            item.setData(Qt.UserRole, fpath)
            self.shot_list.addItem(item)
            self._shot_items[fpath] = item
        self._start_thumb_thread(pending)

    def _start_thumb_thread(self, pending):
        old = getattr(self, "_thumb_thread", None)
        if _thread_alive(old) and old.isRunning():
            old.requestInterruption()
            try:
                old.thumb_ready.disconnect()
            except Exception:
                pass
            self._old_thumb_threads = [t for t in getattr(self, "_old_thumb_threads", []) if _thread_alive(t) and t.isRunning()] + [old]
        self._thumb_thread = None
        if not pending:
            return
        self._thumb_thread = ScreenshotThumbThread(pending, parent=self)
        self._thumb_thread.thumb_ready.connect(self._on_thumb_ready)
        self._thumb_thread.finished.connect(self._thumb_thread.deleteLater)
        self._thumb_thread.start()

    def _on_thumb_ready(self, fpath, mtime, img):
        from PySide6.QtGui import QIcon, QPixmap
        icon = QIcon(QPixmap.fromImage(img))
        if len(_SCREENSHOT_ICON_CACHE) >= 500:
            _SCREENSHOT_ICON_CACHE.pop(next(iter(_SCREENSHOT_ICON_CACHE)), None)
        _SCREENSHOT_ICON_CACHE[(fpath, mtime)] = icon
        item = getattr(self, "_shot_items", {}).get(fpath)
        if item is not None:
            try:
                item.setIcon(icon)
            except RuntimeError:
                pass  # list was cleared meanwhile

    def open_selected_screenshot(self):
        item = self.shot_list.currentItem()
        fpath = item.data(Qt.UserRole) if item else None
        if fpath and os.path.exists(fpath):
            safe_open_path(fpath)

    def copy_selected_screenshot(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QImage
        item = self.shot_list.currentItem()
        fpath = item.data(Qt.UserRole) if item else None
        if not fpath or not os.path.exists(fpath):
            self._warn_no_selection()
            return
        img = QImage(fpath)
        if img.isNull():
            QMessageBox.warning(self, tx("Copy failed", "Kopyalanamadı"),
                                tx("The image could not be read.", "Görsel okunamadı."))
        else:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_pop()
            except Exception:
                pass
            QApplication.clipboard().setImage(img)
            QMessageBox.information(self, tx("Copied", "Kopyalandı"), tx("Screenshot copied to clipboard!", "Ekran görüntüsü panoya kopyalandı!"))

    def open_screenshots_folder(self):
        root = self._get_profile_root()
        if not root:
            return
        shots_dir = os.path.join(root, "screenshots")
        os.makedirs(shots_dir, exist_ok=True)
        safe_open_path(shots_dir)

    def delete_selected_screenshot(self):
        item = self.shot_list.currentItem()
        fpath = item.data(Qt.UserRole) if item else None
        if not fpath or not os.path.exists(fpath):
            self._warn_no_selection()
            return
        root = self._get_profile_root()
        if not root:
            return
        shots_real = os.path.realpath(os.path.join(root, "screenshots"))
        f_real = os.path.realpath(fpath)
        if not (f_real.startswith(shots_real + os.sep) and os.path.isfile(f_real)):
            return
        if QMessageBox.question(self, tx("Confirm", "Onay"), tx("Delete this screenshot?", "Bu ekran görüntüsü silinsin mi?"), QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_break()
            except Exception:
                pass
            try:
                os.remove(f_real)
                self.refresh_screenshots()
            except Exception as e:
                QMessageBox.warning(self, tx("Error", "Hata"), str(e))

    def _diagnose_log_text(self, content, is_crash_report=False, exit_code=0):
        import re
        if not content.strip():
            return tx("No log data generated yet.", "Henüz log veya çökme kaydı oluşmadı.")
        if "OutOfMemoryError" in content or "Java heap space" in content:
            return (
                tx("Diagnosis: Out of Memory (RAM). Increase profile RAM in Settings or Profile Edit.", "Teşhis: Bellek (RAM) Yetersizliği (`OutOfMemoryError`). Profilin RAM miktarını artırın.")
            )
        if "UnsupportedClassVersionError" in content or "class file version" in content:
            return (
                tx("Diagnosis: Incompatible Java Version (`UnsupportedClassVersionError`). Reset custom Java path in Settings or install Java 17/21.", "Teşhis: Uyumsuz Java Sürümü (`UnsupportedClassVersionError`). Ayarlar'dan Özel Java Yolunu sıfırlayın veya uygun Java (17/21) sürümünü seçin.")
            )
        mod_match = re.search(r"(?:Mod ID:\s*'[^']+'|Missing or unsupported mandatory dependencies|missing mandatory dependencies|ModResolutionException|FormattedException|ModLoadingException|requires\s+[a-z0-9_]+\s+[0-9])[^\n]{0,120}", content, re.IGNORECASE)
        if mod_match or "Missing or unsupported mandatory dependencies" in content or "net.fabricmc.loader.impl.FormattedException" in content or "ModLoadingException" in content:
            snippet = mod_match.group(0).strip() if mod_match else ""
            return (
                tx(f"Diagnosis: Missing or incompatible Mod dependency! {snippet}", f"Teşhis: Eksik kütüphane modu veya uyumsuz mod çakışması! ({snippet})")
            )
        if "MixinApplyError" in content or "MixinTransformerError" in content or "MixinPrepareError" in content:
            return (
                tx("Diagnosis: Mixin Mod Conflict (`MixinApplyError`). Disable recently added mods in the Mods tab.", "Teşhis: Mixin Mod Çakışması (`MixinApplyError`). Son eklediğiniz modları Modlar sekmesinden devre dışı bırakıp deneyin.")
            )
        if is_crash_report or (exit_code and exit_code != 0):
            return (
                tx(f"Crash / Non-zero exit detected (Code: {exit_code}). Check stack trace below.", f"Oyun hata ile kapandı (Çıkış kodu: {exit_code}). Aşağıdaki hata dökümünü inceleyin.")
            )
        return tx("Latest session log looks healthy (no crash signature detected).", "Son oturum logu normal görünüyor (çökme imzası tespit edilmedi).")

    def refresh_logs(self, exit_code=0):
        root = self._get_profile_root()
        if not root or not os.path.exists(root):
            self.lbl_crash_diagnosis.setText(tx("Select a profile first.", "Lütfen önce bir profil seçin."))
            self.log_viewer.setPlainText("")
            return
        crash_dir = os.path.join(root, "crash-reports")
        latest_log = os.path.join(root, "logs", "latest.log")
        chosen_file = None
        is_crash = False
        if os.path.exists(crash_dir):
            c_files = [os.path.join(crash_dir, f) for f in os.listdir(crash_dir) if f.lower().endswith((".txt", ".log"))]
            if c_files:
                c_files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
                # Prefer crash report if newer than latest.log or if exit_code != 0
                if exit_code != 0 or not os.path.exists(latest_log) or os.path.getmtime(c_files[0]) >= os.path.getmtime(latest_log) - 10:
                    chosen_file = c_files[0]
                    is_crash = True
        if not chosen_file and os.path.exists(latest_log):
            chosen_file = latest_log
        if not chosen_file:
            self.lbl_crash_diagnosis.setText(tx("No logs or crash reports found in this profile yet.", "Bu profilde henüz log veya çökme raporu bulunmuyor."))
            self.log_viewer.setPlainText("")
            return
        try:
            file_size = os.path.getsize(chosen_file)
            buffer_size = min(file_size, 262144)
            with open(chosen_file, "rb") as f:
                if file_size > buffer_size:
                    f.seek(file_size - buffer_size)
                raw_bytes = f.read()
            text = raw_bytes.decode("utf-8", errors="replace")
            lines = text.splitlines(keepends=True)
            content = "".join(lines[-400:])
        except Exception as e:
            content = str(e)
        diag = self._diagnose_log_text(content, is_crash_report=is_crash, exit_code=exit_code)
        self.lbl_crash_diagnosis.setText(f"{diag}\n{os.path.basename(chosen_file)}")
        if "Diagnosis:" in diag or "Teşhis:" in diag or "Crash" in diag or "hata ile kapandı" in diag:
            self.lbl_crash_diagnosis.setStyleSheet("background-color: rgba(60, 20, 25, 0.95); border: 1px solid #FF5555; border-radius: 8px; padding: 10px; font-size: 12px; font-weight: bold; color: #FFD2D2;")
        else:
            self.lbl_crash_diagnosis.setStyleSheet("background-color: rgba(20, 42, 35, 0.95); border: 1px solid #10B981; border-radius: 8px; padding: 10px; font-size: 12px; font-weight: bold; color: #D1FAE5;")
        self.log_viewer.setPlainText(content)
        sb = self.log_viewer.verticalScrollBar()
        if sb:
            sb.setValue(sb.maximum())

    def show_crash_analysis(self, exit_code=1):
        self.switch_sub_tab(5)
        self.refresh_logs(exit_code=exit_code)

    def copy_log_report(self):
        from PySide6.QtWidgets import QApplication
        txt = self.lbl_crash_diagnosis.text() + "\n\n" + self.log_viewer.toPlainText()
        try:
            from sound_manager import SoundManager
            SoundManager.get_instance().play_pop()
        except Exception:
            pass
        QApplication.clipboard().setText(txt)
        QMessageBox.information(self, tx("Copied", "Kopyalandı"), tx("Crash/Log report copied to clipboard!", "Log ve teşhis raporu panoya kopyalandı!"))

    def open_logs_folder(self):
        root = self._get_profile_root()
        if not root:
            return
        crash_dir = os.path.join(root, "crash-reports")
        logs_dir = os.path.join(root, "logs")
        target = crash_dir if os.path.exists(crash_dir) and os.listdir(crash_dir) else logs_dir
        os.makedirs(target, exist_ok=True)
        safe_open_path(target)
