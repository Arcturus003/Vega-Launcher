from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget)
from PySide6.QtCore import Qt, Signal, QThread
from PySide6.QtGui import QFont
import os
import re

from PySide6.QtCore import QSize
from ui_components import safe_open_path, _ensure_minecraft_fonts, ui_icon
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


def _set_style_prop(widget, name, value):
    """Switch a QSS [property] state; re-polishes only on change (far cheaper than setStyleSheet)."""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


# Row styles live on the list once; a per-row setStyleSheet made every row re-parse QSS.
MOD_ROW_QSS = """
            #ModUpdateBadge {
                background: rgba(6, 182, 212, 0.16); color: #67E8F9; border-radius: 5px; padding: 1px 6px;
                font-size: 8pt; font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
            }
            #ModNameLbl[state="unknown"] { color: #94A3B8; }
            #ModNameLbl[state="off"] { color: #64748B; }
            #ModSubLbl[mono="true"] { font-family: 'JetBrains Mono', Consolas, monospace; }
            #ModTypeBox {
                background: rgba(139, 92, 246, 0.12);
                border: 1px solid rgba(139, 92, 246, 0.25);
                border-radius: 8px;
            }
            #ModTypeLbl {
                font-size: 10px;
                font-weight: 700;
                color: #C084FC;
                background: transparent;
            }
            #ModNameLbl {
                font-size: 13px;
                font-weight: bold;
                color: #F8FAFC;
                background: transparent;
            }
            #ModSubLbl {
                font-size: 11px;
                color: #94A3B8;
                background: transparent;
            }
            #ModDelBtn {
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 0px;
            }
            QPushButton#ModDelBtn:hover {
                background-color: rgba(239, 68, 68, 0.2);
                border: 1px solid #EF4444;
            }
        """


class ModItemWidget(QWidget):
    def __init__(self, filepath, parent_list, lang="tr"):
        super().__init__()
        _ensure_minecraft_fonts()
        self.filepath = filepath
        self.parent_list = parent_list
        self.lang = lang
        self.is_disabled = self.filepath.lower().endswith(".disabled")
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignVCenter)
        self.setFixedHeight(54)
        
        filename = os.path.basename(self.filepath)
        display_fn = filename[:-9] if self.is_disabled else filename
        from mod_metadata import fast_display_name
        self.title_text, self.subtitle_text, self.unknown = fast_display_name(display_fn)
        
        # Subtle file type icon box
        self.icon_box = QFrame()
        self.icon_box.setObjectName("ModTypeBox")
        self.icon_box.setFixedSize(32, 32)
        icon_lay = QVBoxLayout(self.icon_box)
        icon_lay.setContentsMargins(0, 0, 0, 0)
        icon_lbl = QLabel("PAK" if display_fn.lower().endswith(".pak") else "JAR")
        icon_lbl.setObjectName("ModTypeLbl")
        icon_lbl.setAlignment(Qt.AlignCenter)
        icon_lay.addWidget(icon_lbl)
        layout.addWidget(self.icon_box)

        # Title & Subtitle vertical layout
        text_layout = QVBoxLayout()
        text_layout.setSpacing(2)
        text_layout.setAlignment(Qt.AlignVCenter)
        
        self.name_lbl = QLabel(self.title_text)
        self.name_lbl.setObjectName("ModNameLbl")
        self.name_lbl.setToolTip(f"{self.title_text}\n{filename}")
        self.name_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        name_row.addWidget(self.name_lbl, 1)
        self.update_badge = QLabel("")
        self.update_badge.setObjectName("ModUpdateBadge")
        self.update_badge.hide()
        name_row.addWidget(self.update_badge, 0)
        text_layout.addLayout(name_row)
        
        self.sub_lbl = QLabel(self.subtitle_text)
        self.sub_lbl.setObjectName("ModSubLbl")
        text_layout.addWidget(self.sub_lbl)
        
        layout.addLayout(text_layout, 1)
        
        self.toggle_btn = QPushButton()
        self.toggle_btn.setFixedSize(72, 26)
        self.toggle_btn.setFont(QFont("Monocraft", 10, QFont.Bold))
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.clicked.connect(lambda x=None: self.toggle_mod())
        layout.addWidget(self.toggle_btn)
        
        self.del_btn = QPushButton()
        self.del_btn.setObjectName("ModDelBtn")
        self.del_btn.setIcon(ui_icon("actions", "trash"))
        self.del_btn.setIconSize(QSize(16, 16))
        self.del_btn.setFixedSize(30, 30)
        self.del_btn.setCursor(Qt.PointingHandCursor)
        self.del_btn.setToolTip(tx("Delete Mod", "Modu Sil"))
        self.del_btn.clicked.connect(lambda x=None: self.delete_mod())
        layout.addWidget(self.del_btn)

        self.apply_display_name(self.title_text, self.subtitle_text, self.unknown)  # also sets toggle style

    def apply_display_name(self, title, subtitle, unknown):
        self.title_text, self.subtitle_text, self.unknown = title, subtitle, unknown
        self.name_lbl.setText(title)
        self.name_lbl.setToolTip(f"{title}\n{os.path.basename(self.filepath)}")
        self.sub_lbl.setText(subtitle)
        # Unknown mods show their raw file name in mono so it reads as a file, not a title.
        _set_style_prop(self.sub_lbl, "mono", "true" if unknown else "false")
        self.update_toggle_style()

    def set_update_badge(self, version):
        self.update_badge.setText(f"↑ {version}" if version else "")
        self.update_badge.setToolTip(tx(f"Update available: {version}", f"Güncelleme var: {version}") if version else "")
        self.update_badge.setVisible(bool(version))

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(100, 54)
        
    def update_toggle_style(self):
        if hasattr(self.parent_list, "_get_toggle_styles"):
            on_style, off_style = self.parent_list._get_toggle_styles()
        else:
            on_style, off_style = "", ""

        if self.is_disabled:
            self.toggle_btn.setText(tx("OFF", "KAPALI"))
            self.toggle_btn.setToolTip(tx("Enable Mod", "Modu Etkinleştir"))
            if off_style and self.toggle_btn.styleSheet() != off_style:
                self.toggle_btn.setStyleSheet(off_style)
            _set_style_prop(self.name_lbl, "state", "off")
        else:
            self.toggle_btn.setText(tx("ON", "AÇIK"))
            self.toggle_btn.setToolTip(tx("Disable Mod", "Modu Devre Dışı Bırak"))
            if on_style and self.toggle_btn.styleSheet() != on_style:
                self.toggle_btn.setStyleSheet(on_style)
            _set_style_prop(self.name_lbl, "state", "unknown" if getattr(self, "unknown", False) else "on")

    def set_language(self, lang="tr"):
        self.lang = lang
        self.update_toggle_style()
        if hasattr(self, "del_btn"):
            self.del_btn.setToolTip(tx("Delete Mod", "Modu Sil"))
            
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
            self.update_toggle_style()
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

class InstalledModsPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("InstalledModsPanel")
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
        self._cached_toggle_styles_theme = None
        self._cached_on_style = ""
        self._cached_off_style = ""
        self._world_scanner_thread = None
        
        from PySide6.QtWidgets import QStackedWidget, QPlainTextEdit
        from PySide6.QtCore import QSize
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)
        
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 4)
        self.title = QLabel("KURULU MODLAR")
        self.title.setStyleSheet("font-family: 'Minecraft Five', 'Segoe UI', sans-serif; font-size: 15px; font-weight: bold; color: #F8FAFC; letter-spacing: 0.5px; background: transparent;")
        header_layout.addWidget(self.title)
        header_layout.addStretch()

        self.install_engine_btn = QPushButton("Motor Kur (Forge/Fabric)")
        self.install_engine_btn.setObjectName("InstallEngineBtn")
        self.install_engine_btn.setCursor(Qt.PointingHandCursor)
        self.install_engine_btn.clicked.connect(lambda checked=False: self.open_engine_installer())
        header_layout.addWidget(self.install_engine_btn)

        layout.addLayout(header_layout)

        # Sub-tab bar: [MODLAR] [DÜNYALAR] [EKRAN GÖRÜNTÜLERİ] [LOG / ÇÖKME]
        sub_tab_row = QHBoxLayout()
        sub_tab_row.setSpacing(6)
        self.sub_tab_btns = []
        tab_labels = ["MODLAR", "DÜNYALAR", "EKRAN GÖRÜNTÜLERİ", "LOG / ÇÖKME"]
        for idx, t_lbl in enumerate(tab_labels):
            btn = QPushButton(t_lbl)
            btn.setObjectName("SubTabButton")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(32)
            btn.clicked.connect(lambda checked=False, i=idx: self.switch_sub_tab(i, play_sound=True))
            sub_tab_row.addWidget(btn)
            self.sub_tab_btns.append(btn)
        layout.addLayout(sub_tab_row)

        self.sub_stack = QStackedWidget()
        layout.addWidget(self.sub_stack, 1)

        list_style = "QListWidget { background-color: #111322; border: 1px solid rgba(139, 92, 246, 0.2); border-radius: 8px; outline: none; } QListWidget::item { border-bottom: 1px solid rgba(139, 92, 246, 0.12); padding: 8px; color: #F8FAFC; } QListWidget::item:selected { background-color: #1E1A34; color: #FFFFFF; border: 1.5px solid #8B5CF6; }"
        btn_style = "QPushButton { background-color: #16192C; color: #CBD5E1; border: 1px solid rgba(139, 92, 246, 0.22); border-top: 1.5px solid rgba(139, 92, 246, 0.35); border-bottom: 2.5px solid #08090F; border-radius: 6px; padding: 6px 12px; font-size: 11px; font-weight: 600; } QPushButton:hover { background-color: #201D38; border: 1px solid #A855F7; color: #FFFFFF; } QPushButton:pressed { background-color: #121022; }"

        # Page 0: Mods
        mods_page = QWidget()
        m_lay = QVBoxLayout(mods_page)
        m_lay.setContentsMargins(0, 0, 0, 0)
        m_lay.setSpacing(6)

        search_bar_layout = QHBoxLayout()
        search_bar_layout.setContentsMargins(0, 2, 0, 0)
        search_bar_layout.setSpacing(8)

        self.mod_search_input = QLineEdit()
        self.mod_search_input.setPlaceholderText(tx("Search installed mods...", "Modlarda ara..."))
        self.mod_search_input.setClearButtonEnabled(True)
        self.mod_search_input.setStyleSheet("""
            QLineEdit {
                background-color: #111322;
                color: #F8FAFC;
                border: 1px solid rgba(139, 92, 246, 0.25);
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
            }
            QLineEdit:hover {
                border-color: rgba(139, 92, 246, 0.55);
            }
            QLineEdit:focus {
                border: 1px solid #8B5CF6;
                background-color: #16192C;
            }
        """)
        self.mod_search_input.textChanged.connect(self._filter_mods)
        search_bar_layout.addWidget(self.mod_search_input, 1)

        self.mod_count_lbl = QLabel("")
        self.mod_count_lbl.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600; background: transparent; border: none; padding-right: 4px;")
        search_bar_layout.addWidget(self.mod_count_lbl, 0)

        m_lay.addLayout(search_bar_layout)

        # Filter chips: TÜMÜ / KAPALI / GÜNCELLEME VAR (the last appears once an update check returns results)
        self.mod_filter = "all"
        self._updates = {}
        self._update_files = {}
        chips_lay = QHBoxLayout()
        chips_lay.setContentsMargins(0, 0, 0, 0)
        chips_lay.setSpacing(6)
        self.filter_chips = {}
        for key in ("all", "disabled", "updates"):
            chip = QPushButton()
            chip.setCheckable(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setObjectName("ModFilterChip")
            chip.clicked.connect(lambda checked=False, k=key: self._set_mod_filter(k))
            self.filter_chips[key] = chip
            chips_lay.addWidget(chip)
        chips_lay.addStretch()
        self.update_all_btn = QPushButton()
        self.update_all_btn.setCursor(Qt.PointingHandCursor)
        self.update_all_btn.setObjectName("ModUpdateAllBtn")
        self.update_all_btn.clicked.connect(lambda checked=False: self._update_all_mods())
        self.update_all_btn.hide()
        chips_lay.addWidget(self.update_all_btn)
        self.filter_chips["all"].setChecked(True)
        self.filter_chips["updates"].hide()
        self._style_filter_chips()
        m_lay.addLayout(chips_lay)

        self.mod_list = QListWidget()
        self.mod_list.setStyleSheet("QListWidget { background-color: #111322; border: 1px solid rgba(139, 92, 246, 0.2); border-radius: 8px; outline: none; } QListWidget::item { border-bottom: 1px solid rgba(139, 92, 246, 0.12); padding: 0px; } QListWidget::item:selected { background-color: #1E1A34; border: 1.5px solid #8B5CF6; }" + MOD_ROW_QSS)
        m_lay.addWidget(self.mod_list, 1)
        self.sub_stack.addWidget(mods_page)

        # Page 1: Worlds (Saves)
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
        del_btn_style = "QPushButton { background-color: #16192C; color: #FCA5A5; border: 1px solid #7F1D1D; border-top: 1.5px solid #DC2626; border-bottom: 2.5px solid #7F1D1D; border-radius: 6px; padding: 6px 12px; font-size: 11px; font-weight: bold; } QPushButton:hover { background-color: rgba(239, 68, 68, 0.2); border-color: #EF4444; }"
        self.btn_world_del = QPushButton("Sil")
        self.btn_world_del.setCursor(Qt.PointingHandCursor)
        self.btn_world_del.setStyleSheet(del_btn_style)
        self.btn_world_del.clicked.connect(lambda checked=False: self.delete_selected_world())
        w_btn_row.addWidget(self.btn_world_backup)
        w_btn_row.addWidget(self.btn_world_folder)
        w_btn_row.addWidget(self.btn_world_del)
        w_lay.addLayout(w_btn_row)
        self.sub_stack.addWidget(worlds_page)

        # Page 2: Screenshots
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

        # Page 3: Logs / Crash Analyzer
        logs_page = QWidget()
        l_lay = QVBoxLayout(logs_page)
        l_lay.setContentsMargins(0, 0, 0, 0)
        l_lay.setSpacing(8)
        self.lbl_crash_diagnosis = QLabel("")
        self.lbl_crash_diagnosis.setWordWrap(True)
        self.lbl_crash_diagnosis.setStyleSheet("background-color: #111322; border: 1px solid rgba(139, 92, 246, 0.25); border-radius: 8px; padding: 12px; font-size: 12px; color: #F8FAFC;")
        l_lay.addWidget(self.lbl_crash_diagnosis)
        self.log_viewer = QPlainTextEdit()
        self.log_viewer.setReadOnly(True)
        self.log_viewer.setMaximumBlockCount(3000)
        self.log_viewer.setStyleSheet("background-color: #0A0B13; color: #E2E8F0; font-family: Consolas, monospace; font-size: 11px; border: 1px solid rgba(139, 92, 246, 0.2); border-radius: 6px; padding: 6px;")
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

        self.switch_sub_tab(0)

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
        en = is_en()
        titles = (
            ["Installed Mods", "Saved Worlds", "Screenshots", "Logs & Crash Analyzer"]
            if en else
            ["Kurulu Modlar", "Kayıtlı Dünyalar", "Ekran Görüntüleri", "Log & Çökme Analizi"]
        )
        if 0 <= index < len(titles):
            self.title.setText(titles[index])
        if hasattr(self, "install_engine_btn"):
            self.install_engine_btn.setVisible(index == 0)
        theme_key = getattr(self, "_active_theme", None)
        if not theme_key:
            try:
                win = self.window()
                if win and hasattr(win, "settings") and isinstance(win.settings, dict):
                    theme_key = win.settings.get("theme", "electric_amethyst")
            except Exception:
                theme_key = "electric_amethyst"
        if not theme_key:
            theme_key = "electric_amethyst"

        try:
            import theme_manager
            t = theme_manager.get_theme(theme_key)
            r, g, b = t["rgb"]
            prim_light = t["primary_light"]
            bevel_bottom = t.get("bevel_bottom", "#4C1D95")
        except Exception:
            r, g, b = (139, 92, 246)
            prim_light = "#A855F7"
            bevel_bottom = "#4C1D95"

        for i, btn in enumerate(self.sub_tab_btns):
            is_active = (i == index)
            btn.setProperty("active", "true" if is_active else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            if is_active:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: #1E1A34;
                        color: #FFFFFF;
                        border: 1px solid {prim_light};
                        border-top: 1.5px solid {prim_light};
                        border-bottom: 2.5px solid {bevel_bottom};
                        border-radius: 6px;
                        font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                        font-size: 11px;
                        font-weight: bold;
                        padding: 6px 14px;
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: #111322;
                        color: #94A3B8;
                        border: 1px solid rgba({r}, {g}, {b}, 0.18);
                        border-top: 1px solid rgba({r}, {g}, {b}, 0.28);
                        border-bottom: 2px solid #08090F;
                        border-radius: 6px;
                        font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                        font-size: 11px;
                        font-weight: bold;
                        padding: 6px 14px;
                    }}
                    QPushButton:hover {{
                        background-color: #16192C;
                        color: #F8FAFC;
                        border: 1px solid rgba({r}, {g}, {b}, 0.45);
                    }}
                """)
        if index == 0:
            self.refresh_list()
        elif index == 1:
            self.refresh_worlds()
        elif index == 2:
            self.refresh_screenshots()
        elif index == 3:
            self.refresh_logs()

    def _get_toggle_styles(self):
        theme_key = getattr(self, "_active_theme", None) or "electric_amethyst"
        if getattr(self, "_cached_toggle_styles_theme", None) == theme_key and self._cached_on_style:
            return self._cached_on_style, self._cached_off_style

        try:
            import theme_manager
            t = theme_manager.get_theme(theme_key)
            primary = t.get("primary", "#8B5CF6")
            pressed = t.get("pressed", "#6D28D9")
            glow = t.get("glow", "#C084FC")
        except Exception:
            primary = "#8B5CF6"
            pressed = "#6D28D9"
            glow = "#C084FC"

        self._cached_on_style = f"""
            QPushButton {{
                background-color: transparent;
                color: {glow};
                border: 1px solid {primary};
                border-radius: 6px;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: 700;
                font-size: 9pt;
                letter-spacing: 0.5px;
                padding: 0px;
            }}
            QPushButton:hover {{
                background-color: rgba(139, 92, 246, 0.14);
                color: #FFFFFF;
            }}
            QPushButton:pressed {{
                background-color: {pressed};
            }}
        """
        # Outlined, not filled: the only filled accent on the profile screen is OYNA.
        self._cached_off_style = """
            QPushButton {
                background-color: transparent;
                color: #64748B;
                border: 1px solid #334155;
                border-radius: 6px;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: 700;
                font-size: 9pt;
                letter-spacing: 0.5px;
                padding: 0px;
            }
            QPushButton:hover {
                background-color: #16192C;
                color: #CBD5E1;
                border: 1px solid rgba(168, 85, 247, 0.45);
            }
            QPushButton:pressed {
                background-color: #121022;
            }
        """
        self._cached_toggle_styles_theme = theme_key
        return self._cached_on_style, self._cached_off_style

    def set_theme(self, theme_key: str):
        self._active_theme = theme_key
        if hasattr(self, "filter_chips"):
            self._style_filter_chips()  # recolors the update-all button
        self._cached_toggle_styles_theme = None
        self._cached_on_style = ""
        self._cached_off_style = ""
        try:
            import theme_manager
            t = theme_manager.get_theme(theme_key)
            r, g, b = t["rgb"]
            prim_light = t["primary_light"]
            bevel_bottom = t.get("bevel_bottom", "#4C1D95")
            tint = t.get("text_tint", "#FFFFFF")

            list_style = f"QListWidget {{ background-color: #111322; border: 1px solid rgba({r}, {g}, {b}, 0.25); border-radius: 8px; outline: none; }} QListWidget::item {{ border-bottom: 1px solid rgba({r}, {g}, {b}, 0.12); padding: 8px; color: #F8FAFC; }} QListWidget::item:selected {{ background-color: #1E1A34; color: {tint}; border: 1.5px solid {prim_light}; }}"
            btn_style = f"QPushButton {{ background-color: #16192C; color: #CBD5E1; border: 1px solid rgba({r}, {g}, {b}, 0.25); border-top: 1.5px solid rgba({r}, {g}, {b}, 0.38); border-bottom: 2.5px solid #08090F; border-radius: 6px; padding: 6px 12px; font-size: 11px; font-weight: 600; }} QPushButton:hover {{ border: 1px solid {prim_light}; background-color: #201D38; color: #FFFFFF; }}"
            del_btn_style = "QPushButton { background-color: #16192C; color: #FCA5A5; border: 1px solid #7F1D1D; border-top: 1.5px solid #DC2626; border-bottom: 2.5px solid #7F1D1D; border-radius: 6px; padding: 6px 12px; font-size: 11px; font-weight: bold; } QPushButton:hover { background-color: rgba(239, 68, 68, 0.2); border-color: #EF4444; }"

            if hasattr(self, "world_list"): self.world_list.setStyleSheet(list_style)
            if hasattr(self, "shot_list"): self.shot_list.setStyleSheet(list_style)
            if hasattr(self, "mod_list"): self.mod_list.setStyleSheet(f"QListWidget {{ background-color: #111322; border: 1px solid rgba({r}, {g}, {b}, 0.25); border-radius: 8px; outline: none; }} QListWidget::item {{ border-bottom: 1px solid rgba({r}, {g}, {b}, 0.12); padding: 0px; }} QListWidget::item:selected {{ background-color: #1E1A34; border: 1.5px solid {prim_light}; }}" + MOD_ROW_QSS)
            for b in [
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

            if hasattr(self, "mod_search_input"):
                self.mod_search_input.setStyleSheet(f"""
                    QLineEdit {{
                        background-color: #111322;
                        color: #F8FAFC;
                        border: 1px solid rgba({r}, {g}, {b}, 0.25);
                        border-radius: 6px;
                        padding: 6px 12px;
                        font-size: 12px;
                        font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                    }}
                    QLineEdit:hover {{
                        border-color: rgba({r}, {g}, {b}, 0.55);
                    }}
                    QLineEdit:focus {{
                        border: 1px solid {prim_light};
                        background-color: #16192C;
                    }}
                """)

            if hasattr(self, "lbl_crash_diagnosis") and not ("Diagnosis:" in self.lbl_crash_diagnosis.text() or "Teşhis:" in self.lbl_crash_diagnosis.text() or "Crash" in self.lbl_crash_diagnosis.text() or "hata ile kapandı" in self.lbl_crash_diagnosis.text()):
                self.lbl_crash_diagnosis.setStyleSheet(f"background-color: #111322; border: 1px solid rgba({r}, {g}, {b}, 0.35); border-radius: 8px; padding: 12px; font-size: 12px; color: #F8FAFC;")
            if hasattr(self, "mod_list"):
                for i in range(self.mod_list.count()):
                    w = self.mod_list.itemWidget(self.mod_list.item(i))
                    if w and hasattr(w, "update_toggle_style"):
                        w.update_toggle_style()
            cur_idx = self.sub_stack.currentIndex()
            for i, btn in enumerate(self.sub_tab_btns):
                is_active = (i == cur_idx)
                btn.setProperty("active", "true" if is_active else "false")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
                if is_active:
                    btn.setStyleSheet(f"""
                        QPushButton {{
                            background-color: #1E1A34;
                            color: #FFFFFF;
                            border: 1px solid {prim_light};
                            border-top: 1.5px solid {prim_light};
                            border-bottom: 2.5px solid {bevel_bottom};
                            border-radius: 6px;
                            font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                            font-size: 11px;
                            font-weight: bold;
                            padding: 6px 14px;
                        }}
                    """)
                else:
                    btn.setStyleSheet(f"""
                        QPushButton {{
                            background-color: #111322;
                            color: #94A3B8;
                            border: 1px solid rgba({r}, {g}, {b}, 0.18);
                            border-top: 1px solid rgba({r}, {g}, {b}, 0.28);
                            border-bottom: 2px solid #08090F;
                            border-radius: 6px;
                            font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                            font-size: 11px;
                            font-weight: bold;
                            padding: 6px 14px;
                        }}
                        QPushButton:hover {{
                            background-color: #16192C;
                            color: #F8FAFC;
                            border: 1px solid rgba({r}, {g}, {b}, 0.45);
                        }}
                    """)
        except Exception:
            pass


    def set_language(self, lang="tr"):
        self.lang = lang
        en = is_en(lang)
        if hasattr(self, "mod_list"):
            self._filter_mods()  # re-labels the filter chips
        tab_labels = (
            ["MODS", "WORLDS", "SCREENSHOTS", "LOGS / CRASH"]
            if en else
            ["MODLAR", "DÜNYALAR", "EKRAN GÖRÜNTÜLERİ", "LOG / ÇÖKME"]
        )
        for i, lbl in enumerate(tab_labels):
            self.sub_tab_btns[i].setText(lbl)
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
            
        self.switch_sub_tab(self.sub_stack.currentIndex())

    def _set_mod_filter(self, key):
        self.mod_filter = key
        for k, chip in self.filter_chips.items():
            chip.setChecked(k == key)
        self._filter_mods()

    def _style_filter_chips(self):
        try:
            import theme_manager
            primary = theme_manager.get_theme(getattr(self, "_active_theme", None) or "electric_amethyst").get("primary", "#8B5CF6")
        except Exception:
            primary = "#8B5CF6"
        if hasattr(self, "update_all_btn"):
            self.update_all_btn.setStyleSheet(
                f"QPushButton#ModUpdateAllBtn {{ background: {primary}; color: #FFFFFF; border: none; border-radius: 11px;"
                " padding: 4px 14px; font-size: 9pt; font-family: 'Minecraft Five', 'Segoe UI', sans-serif; }"
                " QPushButton#ModUpdateAllBtn:disabled { background: #334155; color: #94A3B8; }"
            )
        for chip in self.filter_chips.values():
            chip.setStyleSheet(
                "QPushButton#ModFilterChip { background: transparent; color: #94A3B8; border: 1px solid rgba(139, 92, 246, 0.22);"
                " border-radius: 11px; padding: 4px 12px; font-size: 9pt; font-family: 'Minecraft Five', 'Segoe UI', sans-serif; }"
                " QPushButton#ModFilterChip:checked { background: rgba(139, 92, 246, 0.22); color: #F8FAFC; border-color: transparent; }"
                " QPushButton#ModFilterChip:hover { color: #F8FAFC; }"
            )

    def _refresh_filter_counts(self, total, disabled, updates):
        if not hasattr(self, "filter_chips"):
            return
        self.filter_chips["all"].setText(f"{tx('ALL', 'TÜMÜ')} {total}")
        self.filter_chips["disabled"].setText(f"{tx('DISABLED', 'KAPALI')} {disabled}")
        self.filter_chips["updates"].setText(f"{tx('UPDATES', 'GÜNCELLEME VAR')} {updates}")
        self.filter_chips["updates"].setVisible(bool(self._updates))
        if not self._updates and self.mod_filter == "updates":
            self._set_mod_filter("all")  # the chip just vanished; don't strand the user on an empty list
            return
        if hasattr(self, "update_all_btn"):
            busy = _thread_alive(getattr(self, "_apply_thread", None))
            self.update_all_btn.setVisible(busy or (self.mod_filter == "updates" and bool(self._update_files)))
            if not busy:
                self.update_all_btn.setEnabled(True)
                self.update_all_btn.setText(f"{tx('UPDATE ALL', 'HEPSİNİ GÜNCELLE')} ({len(self._update_files)})")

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
        self.update_all_btn.setText(f"{tx('UPDATING', 'GÜNCELLENİYOR')} {done}/{total}")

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
            w = self.mod_list.itemWidget(item)
            is_disabled = bool(w and getattr(w, "is_disabled", False))
            has_update = bool(w and _mod_key(os.path.basename(w.filepath)) in updates)
            disabled_count += is_disabled
            update_count += has_update
            search_str = item.data(Qt.UserRole)
            if not search_str:
                if w and hasattr(w, "title_text"):
                    search_str = f"{w.title_text} {getattr(w, 'subtitle_text', '')} {os.path.basename(getattr(w, 'filepath', ''))}".lower()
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

    def _update_mod_count_label(self, visible_count: int, total_count: int):
        if not hasattr(self, "mod_count_lbl"):
            return
        suffix = tx("mods", "mod")
        query = self.mod_search_input.text().strip() if hasattr(self, "mod_search_input") else ""
        if query:
            self.mod_count_lbl.setText(f"{visible_count} / {total_count} {suffix}")
        else:
            self.mod_count_lbl.setText(f"{total_count} {suffix}")
        
    def refresh_list(self):
        self._mod_load_gen = getattr(self, "_mod_load_gen", 0) + 1
        gen = self._mod_load_gen
        self.mod_list.clear()
        empty_txt = tx("No mods installed in this profile.", "Bu profilde henüz mod yok.")
        if not self.current_dir or not os.path.exists(self.current_dir):
            self._last_loaded_count = 0
            self._is_batch_loading = False
            self._pending_mods = []
            item = QListWidgetItem(empty_txt)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.mod_list.addItem(item)
            self._update_mod_count_label(0, 0)
            return
            
        mods = [f for f in os.listdir(self.current_dir) if f.lower().endswith((".jar", ".jar.disabled", ".pak", ".pak.disabled"))]
        
        if not mods:
            self._last_loaded_count = 0
            self._is_batch_loading = False
            self._pending_mods = []
            item = QListWidgetItem(empty_txt)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.NoItemFlags)
            self.mod_list.addItem(item)
            self._update_mod_count_label(0, 0)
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

    def _on_names_ready(self, gen, names):
        if gen != getattr(self, "_mod_load_gen", 0):
            return  # results for a list that has since been reloaded
        self._names = names
        for i in range(self.mod_list.count()):
            self._apply_name_to_item(self.mod_list.item(i))
        self._filter_mods()

    def _apply_name_to_item(self, item):
        w = self.mod_list.itemWidget(item)
        if not w or not hasattr(w, "apply_display_name"):
            return
        key = _mod_key(os.path.basename(w.filepath))
        w.set_update_badge(getattr(self, "_updates", {}).get(key))
        name = getattr(self, "_names", {}).get(key)
        if name:
            w.apply_display_name(*name)
            item.setData(Qt.UserRole, f"{name[0]} {name[1]} {os.path.basename(w.filepath)}".lower())

    def _load_mod_batch(self, gen, initial=False):
        if getattr(self, "_mod_load_gen", 0) != gen:
            return
        import time as _time
        deadline = _time.perf_counter() + 0.025  # keep each UI frame short, whatever the jar count
        min_rows = 15 if initial else 1  # first screenful appears at once
        end_idx = len(self._pending_mods)
        query = self.mod_search_input.text().strip().lower() if hasattr(self, "mod_search_input") else ""
        
        from PySide6.QtCore import QSize, QTimer
        self.mod_list.setUpdatesEnabled(False)
        self.mod_list.blockSignals(True)
        try:
            for i in range(self._pending_idx, len(self._pending_mods)):
                if i >= self._pending_idx + min_rows and _time.perf_counter() > deadline:
                    end_idx = i
                    break
                mod = self._pending_mods[i]
                path = os.path.join(self.current_dir, mod)
                item = QListWidgetItem(self.mod_list)
                widget = ModItemWidget(path, self, lang=self.lang)
                item.setSizeHint(QSize(100, 54))
                search_str = f"{widget.title_text} {widget.subtitle_text} {mod}".lower()
                item.setData(Qt.UserRole, search_str)
                self.mod_list.setItemWidget(item, widget)
                self._apply_name_to_item(item)  # metadata may already be in from the background thread
                if query and query not in (item.data(Qt.UserRole) or ""):
                    item.setHidden(True)
        finally:
            self.mod_list.blockSignals(False)
            self.mod_list.setUpdatesEnabled(True)
            
        self._pending_idx = end_idx
        total = len(self._pending_mods)
        self._last_loaded_count = total
        self._is_batch_loading = self._pending_idx < total
        if self._pending_idx < total:
            self._update_mod_count_label(self.mod_list.count(), total)
            QTimer.singleShot(0, lambda: self._load_mod_batch(gen))
        else:
            self._filter_mods()  # one pass: search + chip filter, counts (per-batch passes were O(n^2))
            self._start_mod_workers(self._pending_mods, gen)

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
        for fname, fpath, mtime in valid_entries[:60]:
            dt_str = datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
            item = QListWidgetItem(f"{fname}   •   {dt_str}")
            cache_key = (fpath, mtime)
            cached_icon = _SCREENSHOT_ICON_CACHE.get(cache_key)
            if cached_icon is not None:
                item.setIcon(cached_icon)
            else:
                from PySide6.QtGui import QImageReader
                reader = QImageReader(fpath)
                orig_size = reader.size()
                if orig_size.isValid() and not orig_size.isEmpty():
                    reader.setScaledSize(orig_size.scaled(72, 42, Qt.KeepAspectRatio))
                img = reader.read()
                if not img.isNull():
                    scaled_icon = QIcon(QPixmap.fromImage(img))
                    if len(_SCREENSHOT_ICON_CACHE) >= 200:
                        _SCREENSHOT_ICON_CACHE.pop(next(iter(_SCREENSHOT_ICON_CACHE)), None)
                    _SCREENSHOT_ICON_CACHE[cache_key] = scaled_icon
                    item.setIcon(scaled_icon)
            item.setData(Qt.UserRole, fpath)
            self.shot_list.addItem(item)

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
            return
        img = QImage(fpath)
        if not img.isNull():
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
        self.switch_sub_tab(3)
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
