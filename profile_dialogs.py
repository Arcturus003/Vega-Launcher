import os
import sys

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QProgressBar, QPushButton,
                               QSizePolicy, QSpinBox, QTabWidget, QVBoxLayout, QWidget)
from PySide6.QtCore import Qt, QThread, Signal, QSize
from PySide6.QtGui import QColor, QFontDatabase

from runtime_provisioner import RuntimeProvisioner
from sound_manager import SoundManager
from auth_vault import AuthenticationVault
import theme_manager
import i18n
from i18n import tx, is_en
from prism_meta_provider import DEFAULT_META_PROVIDER, MetaFetchWorker
from prism_instance_importer import PrismInstanceImporter, InstanceImportWorkerThread, PrismInstanceInfo

# Workers whose dialog closed while they still ran. Qt aborts the app if a running QThread is
# destroyed, so they lose their parent and stay referenced here until they end.
_PARKED_THREADS = []


def _park_thread(thread):
    _PARKED_THREADS[:] = [t for t in _PARKED_THREADS if not t.isFinished()]
    thread.setParent(None)
    _PARKED_THREADS.append(thread)

class TokenValidationThread(QThread):
    validation_finished = Signal(dict)

    def __init__(self, ms_login, parent=None):
        super().__init__(parent)
        self.ms_login = ms_login

    def run(self):
        # Always answer: without the signal the launcher stays in "launching" and Play stays disabled.
        try:
            res = AuthenticationVault.validate_or_refresh_session(self.ms_login)
        except Exception as e:
            res = {"status": "error", "error_msg": str(e)}
        self.validation_finished.emit(res)

class EditProfileDialog(QDialog):
    def __init__(self, current_name, current_ram, current_icon="", current_banner="", parent=None):
        if isinstance(current_banner, QWidget):
            parent = current_banner
            current_banner = ""
        super().__init__(parent)
        self.delete_requested = False
        en = is_en()
        self.setWindowTitle(tx("Edit Profile", "Profili Düzenle"))
        self.resize(520, 640)
        self.setMinimumWidth(480)

        self.current_icon = (current_icon or "🎮").strip()
        self.current_banner = (current_banner or "").strip()
        self.preset_buttons = []
        self.preset_banner_buttons = []

        theme_key = "electric_amethyst"
        if parent and hasattr(parent, "settings") and isinstance(parent.settings, dict):
            theme_key = parent.settings.get("theme", "electric_amethyst")
        self.theme_key = theme_key
        t_data = theme_manager.get_theme(theme_key)
        r, g, b = t_data["rgb"]
        glow_color = t_data["glow"]
        prim_light = t_data["primary_light"]
        primary_color = t_data["primary"]


        base_dlg_qss = """

            QDialog {

                background-color: #12121A;

                border: 1px solid rgba(139, 92, 246, 0.45);

                border-radius: 14px;

            }

            QLabel {

                color: #F8FAFC;

                font-size: 13px;

                font-weight: 600;

            }

            QLineEdit, QSpinBox {

                background: #1A1A26;

                border: 1px solid rgba(139, 92, 246, 0.35);

                border-radius: 8px;

                padding: 6px 12px;

                color: #FFFFFF;

                font-size: 13px;

            }

            QLineEdit:focus, QSpinBox:focus {

                border-color: #A855F7;

                background: #202030;

            }

        """
        self.setStyleSheet(theme_manager.generate_theme_qss(base_dlg_qss, theme_key))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        title_lbl = QLabel(tx("Edit Profile Settings", "Profil Ayarlarını Düzenle"))
        title_lbl.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {glow_color};")
        layout.addWidget(title_lbl)

        form_layout = QFormLayout()
        form_layout.setSpacing(10)

        self.name_input = QLineEdit()
        self.name_input.setText(current_name)

        self.ram_input = QSpinBox()
        self.ram_input.setRange(1024, 32768)
        self.ram_input.setSingleStep(1024)
        self.ram_input.setValue(current_ram)
        self.ram_input.setSuffix(" MB")

        form_layout.addRow((tx("Profile Name:", "Profil Adı:")), self.name_input)
        form_layout.addRow((tx("RAM Amount:", "RAM Miktarı:")), self.ram_input)
        layout.addLayout(form_layout)

        # --- ICON SELECTOR SECTION ---
        icon_sec_lbl = QLabel(tx("Profile Icon / Emoji:", "Profil Simgesi / Emojisi:"))
        icon_sec_lbl.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {prim_light}; margin-top: 2px;")
        layout.addWidget(icon_sec_lbl)

        icon_row = QHBoxLayout()
        icon_row.setSpacing(12)

        self.preview_box = QFrame()
        self.preview_box.setFixedSize(50, 50)
        self.preview_box.setStyleSheet(f"""

            QFrame {{

                background: rgba({r}, {g}, {b}, 0.2);

                border: 2px solid {primary_color};

                border-radius: 12px;

            }}

        """)
        p_lay = QVBoxLayout(self.preview_box)
        p_lay.setContentsMargins(0, 0, 0, 0)
        self.preview_lbl = QLabel(self.current_icon or "🎮")
        self.preview_lbl.setAlignment(Qt.AlignCenter)
        self.preview_lbl.setStyleSheet("font-size: 26px; background: transparent; font-family: 'Segoe UI Emoji', 'Apple Color Emoji', 'Noto Color Emoji', sans-serif;")
        p_lay.addWidget(self.preview_lbl)
        icon_row.addWidget(self.preview_box)

        custom_vbox = QVBoxLayout()
        custom_vbox.setSpacing(4)
        hint_lbl = QLabel(tx("Type custom emoji (or choose below):", "Özel emoji girin (veya listeden seçin):"))
        hint_lbl.setStyleSheet("font-size: 11px; color: #94A3B8; font-weight: 500;")
        self.custom_icon_input = QLineEdit()
        self.custom_icon_input.setPlaceholderText(tx("E.g.: 🎮, ⚔️, ⛏️", "Örn: 🎮, ⚔️, ⛏️"))
        self.custom_icon_input.setStyleSheet("font-family: 'Segoe UI Emoji', 'Apple Color Emoji', 'Noto Color Emoji', 'Segoe UI', sans-serif; font-size: 18px; padding: 2px 8px;")
        self.custom_icon_input.setText(self.current_icon or "🎮")
        self.custom_icon_input.textChanged.connect(self._on_custom_icon_changed)
        custom_vbox.addWidget(hint_lbl)
        custom_vbox.addWidget(self.custom_icon_input)
        icon_row.addLayout(custom_vbox)
        layout.addLayout(icon_row)

        presets = [
            "🎮", "⚔️", "⛏️", "🛡️", "🧙", "🚀", "💎", "🐉",
            "⚙️", "🧪", "🏹", "🏰", "🧟", "🌱", "🌾", "📦"
        ]
        grid = QGridLayout()
        grid.setSpacing(6)
        cols = 8
        for i, sym in enumerate(presets):
            btn = QPushButton(sym)
            btn.setFixedSize(36, 36)
            btn.setCursor(Qt.PointingHandCursor)
            is_active = (sym == (self.current_icon or "🎮"))
            self._style_preset_btn(btn, is_active)
            btn.clicked.connect(lambda ch=False, s=sym, b=btn: self._select_preset_icon(s, b))
            self.preset_buttons.append((sym, btn))
            grid.addWidget(btn, i // cols, i % cols)
        layout.addLayout(grid)

        # --- BANNER SELECTOR SECTION ---
        banner_sec_lbl = QLabel(tx("Profile Showcase Banner:", "Profil Vitrin Bannerı:"))
        banner_sec_lbl.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {prim_light}; margin-top: 4px;")
        layout.addWidget(banner_sec_lbl)

        self.banner_preview = QFrame()
        self.banner_preview.setFixedHeight(48)
        self.banner_preview.setCursor(Qt.PointingHandCursor)
        bp_lay = QVBoxLayout(self.banner_preview)
        bp_lay.setContentsMargins(12, 0, 12, 0)
        self.banner_preview_lbl = QLabel("")
        self.banner_preview_lbl.setStyleSheet("color: white; font-weight: 700; font-size: 12px; background: transparent;")
        bp_lay.addWidget(self.banner_preview_lbl, alignment=Qt.AlignVCenter | Qt.AlignLeft)
        layout.addWidget(self.banner_preview)

        # Banner Presets
        banner_chips_lay = QHBoxLayout()
        banner_chips_lay.setSpacing(6)
        presets_info = theme_manager.get_banner_preset_names(i18n.current())
        for key, name in presets_info:
            b_btn = QPushButton(name)
            b_btn.setCursor(Qt.PointingHandCursor)
            b_btn.setStyleSheet(f"""

                QPushButton {{

                    background: rgba(255, 255, 255, 0.06);

                    color: #CBD5E1;

                    border: 1px solid rgba(255, 255, 255, 0.12);

                    border-radius: 6px;

                    padding: 4px 8px;

                    font-size: 11px;

                    font-weight: 600;

                }}

                QPushButton:hover {{

                    background: rgba({r}, {g}, {b}, 0.22);

                    border-color: {prim_light};

                    color: white;

                }}

            """)
            b_btn.clicked.connect(lambda ch=False, k=key: self._select_preset_banner(k))
            self.preset_banner_buttons.append((key, b_btn))
            banner_chips_lay.addWidget(b_btn)
        layout.addLayout(banner_chips_lay)

        # Custom Banner File Row
        custom_banner_row = QHBoxLayout()
        custom_banner_row.setSpacing(8)
        self.btn_choose_banner = QPushButton(tx("Choose Custom Image...", "Özel Görsel Seç..."))
        self.btn_choose_banner.setCursor(Qt.PointingHandCursor)
        self.btn_choose_banner.setStyleSheet(f"""

            QPushButton {{

                background: rgba({r}, {g}, {b}, 0.18);

                color: #EDE9FE;

                border: 1px solid rgba({r}, {g}, {b}, 0.4);

                border-radius: 6px;

                padding: 5px 12px;

                font-size: 11px;

                font-weight: 600;

            }}

            QPushButton:hover {{

                background: rgba({r}, {g}, {b}, 0.32);

                border-color: {glow_color};

            }}

        """)
        self.btn_choose_banner.clicked.connect(lambda checked=False: self._choose_custom_banner())

        self.btn_clear_banner = QPushButton(tx("Default", "Varsayılan"))
        self.btn_clear_banner.setCursor(Qt.PointingHandCursor)
        self.btn_clear_banner.setStyleSheet("""

            QPushButton {

                background: rgba(255, 255, 255, 0.06);

                color: #94A3B8;

                border: 1px solid rgba(255, 255, 255, 0.1);

                border-radius: 6px;

                padding: 5px 10px;

                font-size: 11px;

            }

            QPushButton:hover {

                color: white;

                background: rgba(255, 255, 255, 0.12);

            }

        """)
        self.btn_clear_banner.clicked.connect(lambda checked=False: self._select_preset_banner(""))

        custom_banner_row.addWidget(self.btn_choose_banner)
        custom_banner_row.addWidget(self.btn_clear_banner)
        custom_banner_row.addStretch()
        layout.addLayout(custom_banner_row)

        self._update_banner_preview()

        layout.addSpacing(4)

        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)

        del_btn = QPushButton(tx("Delete Profile", "Profili Sil"))
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.setStyleSheet("""

            QPushButton {

                background: rgba(239, 68, 68, 0.15);

                color: #F87171;

                border: 1px solid rgba(239, 68, 68, 0.4);

                border-radius: 8px;

                padding: 7px 14px;

                font-weight: 600;

                font-size: 12px;

            }

            QPushButton:hover {

                background: #DC2626;

                color: #FFFFFF;

                border-color: #EF4444;

            }

        """)
        del_btn.clicked.connect(lambda checked=False: self._on_delete_clicked(en))
        btn_layout.addWidget(del_btn)

        btn_layout.addStretch()

        cancel_btn = QPushButton(tx("Cancel", "İptal"))
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.setStyleSheet("""

            QPushButton {

                background: rgba(255, 255, 255, 0.06);

                color: #CBD5E1;

                border: 1px solid rgba(255, 255, 255, 0.12);

                border-radius: 8px;

                padding: 7px 16px;

                font-size: 12px;

                font-weight: 600;

            }

            QPushButton:hover {

                background: rgba(255, 255, 255, 0.12);

                color: white;

            }

        """)
        cancel_btn.clicked.connect(self._on_cancel_clicked)

        save_btn = QPushButton(tx("Save", "Kaydet"))
        save_btn.setCursor(Qt.PointingHandCursor)
        save_btn.setStyleSheet(f"""

            QPushButton {{

                background: {primary_color};

                color: white;

                font-weight: 700;

                border: none;

                border-radius: 8px;

                padding: 7px 20px;

                font-size: 12px;

            }}

            QPushButton:hover {{

                background: {prim_light};

            }}

        """)
        save_btn.clicked.connect(self._on_save_clicked)

        btn_layout.addWidget(cancel_btn)
        btn_layout.addWidget(save_btn)
        layout.addLayout(btn_layout)

    def _on_save_clicked(self):
        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass
        self.accept()

    def _on_cancel_clicked(self):
        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass
        self.reject()

    def _update_banner_preview(self):
        banner = self.current_banner
        theme_key = getattr(self, "theme_key", "electric_amethyst")
        t_data = theme_manager.get_theme(theme_key)
        r, g, b = t_data["rgb"]
        prim_light = t_data["primary_light"]
        if not banner:
            self.banner_preview.setStyleSheet(f"""

                QFrame {{

                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba({r}, {g}, {b}, 0.35), stop:1 rgba(18, 18, 26, 0.95));

                    border: 1px dashed {prim_light};

                    border-radius: 10px;

                }}

            """)
            self.banner_preview_lbl.setText(tx("Default Theme Banner", "Varsayılan Tema Vitrini"))
        elif banner in theme_manager.BANNER_PRESETS:
            preset = theme_manager.BANNER_PRESETS[banner]
            self.banner_preview.setStyleSheet(f"""

                QFrame {{

                    background: {preset['gradient']};

                    border: 1.5px solid {preset['accent']};

                    border-radius: 10px;

                }}

            """)
            self.banner_preview_lbl.setText(preset.get(tx("name_en", "name_tr"), banner))
        elif os.path.exists(banner):
            fwd = banner.replace("\\", "/")
            self.banner_preview.setStyleSheet(f"""

                QFrame {{

                    background-image: url('{fwd}');

                    background-position: center;

                    border: 1.5px solid {prim_light};

                    border-radius: 10px;

                }}

            """)
            self.banner_preview_lbl.setText(os.path.basename(banner))
        else:
            self.banner_preview.setStyleSheet("QFrame { background: #1A1A26; border-radius: 10px; }")
            self.banner_preview_lbl.setText(banner)

    def _select_preset_banner(self, preset_key: str):
        if getattr(self, "current_banner", None) == preset_key:
            return
        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass
        self.current_banner = preset_key
        self._update_banner_preview()

    def _choose_custom_banner(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            tx("Select Banner Image", "Banner Görseli Seç"),
            "",
            "Images (*.png *.jpg *.jpeg *.webp)"
        )
        if file_path:
            try:
                SoundManager.get_instance().play_click()
            except Exception:
                pass
            self.current_banner = file_path
            self._update_banner_preview()

    def _style_preset_btn(self, btn, is_active):
        theme_key = getattr(self, "theme_key", "electric_amethyst")
        t_data = theme_manager.get_theme(theme_key)
        r, g, b = t_data["rgb"]
        glow = t_data["glow"]
        prim = t_data["primary"]
        base = """

            QPushButton {

                padding: 0px;

                margin: 0px;

                font-size: 19px;

                font-family: 'Segoe UI Emoji', 'Apple Color Emoji', 'Noto Color Emoji', sans-serif;

                text-align: center;

        """
        if is_active:
            btn.setStyleSheet(base + f"""

                background: rgba({r}, {g}, {b}, 0.45);

                border: 2px solid {glow};

                border-radius: 8px;

            }}

            """)
        else:
            btn.setStyleSheet(base + f"""

                background: rgba(255, 255, 255, 0.05);

                border: 1px solid rgba(255, 255, 255, 0.1);

                border-radius: 8px;

            }}

            QPushButton:hover {{

                background: rgba({r}, {g}, {b}, 0.25);

                border-color: {prim};

            }}

            """)

    def _select_preset_icon(self, sym, active_btn):
        if getattr(self, "current_icon", None) == sym:
            return
        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass
        self.current_icon = sym
        self.preview_lbl.setText(sym)
        self.custom_icon_input.blockSignals(True)
        self.custom_icon_input.setText(sym)
        self.custom_icon_input.blockSignals(False)
        for s, b in self.preset_buttons:
            self._style_preset_btn(b, s == sym)

    def _on_custom_icon_changed(self, text):
        clean = text.strip()
        self.current_icon = clean or "🎮"
        self.preview_lbl.setText(self.current_icon)
        for s, b in self.preset_buttons:
            self._style_preset_btn(b, s == self.current_icon)

    def _on_delete_clicked(self, en):
        reply = QMessageBox.question(
            self,
            tx("Confirm Delete", "Silme Onayı"),
            tx(f"Are you sure you want to permanently delete profile '{self.name_input.text().strip()}'?\n(All mods and settings will be removed)", f"'{self.name_input.text().strip()}' profilini tamamen silmek istediğinize emin misiniz?\n(Tüm modlar ve ayarlar silinecektir)"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            self.delete_requested = True
            self.reject()

    def get_data(self):
        return self.name_input.text().strip(), self.ram_input.value(), (self.current_icon or "").strip(), (self.current_banner or "").strip()

class AddProfileDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        lang = "tr"
        if parent and hasattr(parent, "settings") and isinstance(parent.settings, dict):
            lang = parent.settings.get("language", "tr")
        self.lang = lang

        self.setWindowTitle(tx("Add New Profile", "Yeni Profil Ekle"))
        self.resize(480, 420)
        if parent:
            self.setStyleSheet(parent.styleSheet())
        layout = QVBoxLayout(self)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # Tab 1: Manual Create
        manual_widget = QWidget()
        manual_layout = QVBoxLayout(manual_widget)
        manual_layout.setContentsMargins(8, 8, 8, 8)

        form_layout = QFormLayout()
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText(tx("e.g.: Zombie Adventure", "Örn: Zombi Macerası"))

        self.version_input = QComboBox()
        self.engine_combo = QComboBox()

        filter_layout = QHBoxLayout()
        self.check_snapshots = QCheckBox(tx("Snapshots", "Snapshot'lar"))
        self.check_old_versions = QCheckBox(tx("Beta / Alpha", "Eski (Beta/Alpha)"))
        filter_layout.addWidget(self.check_snapshots)
        filter_layout.addWidget(self.check_old_versions)
        filter_layout.addStretch()

        self.load_versions()

        def_ram = 4096
        if parent and hasattr(parent, "settings") and isinstance(parent.settings, dict):
            def_ram = int(parent.settings.get("default_ram", 4096) or 4096)
        self.ram_input = QSpinBox()
        self.ram_input.setRange(1024, 32768)
        self.ram_input.setSingleStep(512)
        self.ram_input.setValue(def_ram)
        self.ram_input.setSuffix(" MB")

        form_layout.addRow(tx("Profile Name:", "Profil Adı:"), self.name_input)
        form_layout.addRow(tx("Version:", "Sürüm:"), self.version_input)
        form_layout.addRow(tx("", ""), filter_layout)
        form_layout.addRow(tx("Game Engine:", "Oyun Motoru:"), self.engine_combo)
        form_layout.addRow("RAM (MB):", self.ram_input)

        manual_layout.addLayout(form_layout)
        manual_layout.addStretch()
        self.tabs.addTab(manual_widget, tx("Manual Create", "Manuel Oluştur"))

        # Tab 2: Prism / MultiMC Import
        import_widget = QWidget()
        import_layout = QVBoxLayout(import_widget)
        import_layout.setContentsMargins(8, 8, 8, 8)

        import_desc = QLabel(
            tx("Detected Prism Launcher / MultiMC instances:", "Tespit edilen Prism Launcher / MultiMC profilleri:")
        )
        import_desc.setStyleSheet("color: #AAAAAA; font-size: 12px; margin-bottom: 2px;")
        import_layout.addWidget(import_desc)

        self.instance_list = QListWidget()
        self.instance_list.setSelectionMode(QListWidget.SingleSelection)
        self.instance_list.setStyleSheet("""

            QListWidget {

                background-color: #1A1A22;

                border: 1px solid #333342;

                border-radius: 6px;

                padding: 4px;

            }

            QListWidget::item {

                background-color: #232330;

                border: 1px solid #353545;

                border-radius: 4px;

                padding: 6px 10px;

                margin-bottom: 4px;

                color: #FFFFFF;

            }

            QListWidget::item:selected {

                background-color: #383850;

                border: 1px solid #6E44FF;

            }

            QListWidget::item:hover {

                background-color: #2B2B3B;

            }

        """)
        import_layout.addWidget(self.instance_list)

        self.import_status_lbl = QLabel("")
        self.import_status_lbl.setStyleSheet("color: #00E676; font-size: 11px;")
        self.import_status_lbl.setVisible(False)
        import_layout.addWidget(self.import_status_lbl)

        self.import_progress = QProgressBar()
        self.import_progress.setRange(0, 100)
        self.import_progress.setVisible(False)
        self.import_progress.setFixedHeight(12)
        import_layout.addWidget(self.import_progress)

        import_action_layout = QHBoxLayout()
        self.btn_refresh_instances = QPushButton(tx("Refresh", "Yenile"))
        self.btn_do_import = QPushButton(tx("Import Selected", "Seçileni İçe Aktar"))
        self.btn_do_import.setStyleSheet("background-color: #6E44FF; color: white; font-weight: bold; padding: 6px 14px;")
        self.btn_do_import.setEnabled(False)
        import_action_layout.addWidget(self.btn_refresh_instances)
        import_action_layout.addStretch()
        import_action_layout.addWidget(self.btn_do_import)
        import_layout.addLayout(import_action_layout)

        self.tabs.addTab(import_widget, tx("Import from Prism / MultiMC", "Prism / MultiMC'den İçe Aktar"))

        # Dialog bottom buttons
        button_layout = QHBoxLayout()
        self.save_btn = QPushButton(tx("Save", "Kaydet"))
        self.cancel_btn = QPushButton(tx("Cancel", "İptal"))
        self.cancel_btn.setStyleSheet("background-color: #B22222; border-color: #8B0000;")
        button_layout.addWidget(self.save_btn)
        button_layout.addWidget(self.cancel_btn)
        layout.addLayout(button_layout)

        # Tab events
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.save_btn.clicked.connect(self._on_save_clicked)
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)
        self.check_snapshots.stateChanged.connect(lambda checked=False: self.load_versions())
        self.check_old_versions.stateChanged.connect(lambda checked=False: self.load_versions())
        self.version_input.currentTextChanged.connect(self._update_compatible_loaders)

        self.btn_refresh_instances.clicked.connect(self.populate_instances)
        self.btn_do_import.clicked.connect(self._start_instance_import)
        self.instance_list.itemSelectionChanged.connect(self._on_instance_selection_changed)
        self.instance_list.itemDoubleClicked.connect(lambda _item: self._start_instance_import())

        # Workers & state
        self._meta_worker = None
        self._import_worker = None
        self.imported_data = None

    def _on_tab_changed(self, index: int):
        if index == 1:
            self.save_btn.setVisible(False)
            if self.instance_list.count() == 0:
                self.populate_instances()
        else:
            self.save_btn.setVisible(True)

    def populate_instances(self):
        self.instance_list.clear()
        try:
            instances = PrismInstanceImporter.discover_instances()
        except Exception:
            instances = []

        if not instances:
            empty_item = QListWidgetItem(tx("No Prism / MultiMC instances found.", "Prism veya MultiMC profili bulunamadı."))
            empty_item.setFlags(Qt.NoItemFlags)
            empty_item.setForeground(QColor("#888888"))
            self.instance_list.addItem(empty_item)
            self.btn_do_import.setEnabled(False)
            return

        for inst in instances:
            item = QListWidgetItem()
            mods_str = tx(f"{inst.mod_count} mods", f"{inst.mod_count} mod")
            worlds_str = tx(f"{inst.world_count} worlds", f"{inst.world_count} dünya")
            loader_cap = inst.loader.capitalize() if inst.loader else "Vanilla"
            item.setText(f"📦 {inst.name}\n   {inst.version} • {loader_cap} • {mods_str} • {worlds_str} • {inst.ram} MB")
            item.setData(Qt.UserRole, inst)
            self.instance_list.addItem(item)

        if self.instance_list.count() > 0:
            self.instance_list.setCurrentRow(0)
            self.btn_do_import.setEnabled(True)

    def _on_instance_selection_changed(self):
        item = self.instance_list.currentItem()
        valid = bool(item and item.data(Qt.UserRole))
        self.btn_do_import.setEnabled(valid)

    def _start_instance_import(self):
        if self._import_worker and self._import_worker.isRunning():
            return  # a double-click would start a second copy of the same instance
        item = self.instance_list.currentItem()
        if not item:
            return
        info = item.data(Qt.UserRole)
        if not info or not isinstance(info, PrismInstanceInfo):
            return

        parent = self.parent()
        if parent and hasattr(parent, "_get_profile_store"):
            target_dir = parent._get_profile_store().profiles_dir
        else:
            target_dir = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), ".vega_launcher", "profiles")
        os.makedirs(target_dir, exist_ok=True)

        self.btn_do_import.setEnabled(False)
        self.btn_refresh_instances.setEnabled(False)
        self.import_progress.setValue(0)
        self.import_progress.setVisible(True)
        self.import_status_lbl.setVisible(True)
        self.import_status_lbl.setText(tx("Starting import...", "İçe aktarma başlatılıyor..."))

        self._import_worker = InstanceImportWorkerThread(info, target_dir, parent=self)
        self._import_worker.progress.connect(self._on_import_progress)
        self._import_worker.finished_import.connect(self._on_import_finished)
        self._import_worker.start()

    def _on_import_progress(self, current: int, total: int, msg: str):
        pct = int((current / max(1, total)) * 100)
        self.import_progress.setValue(pct)
        self.import_status_lbl.setText(msg)

    def _on_import_finished(self, success: bool, profile_dict: object, err_msg: str):
        if success and isinstance(profile_dict, dict):
            self.imported_data = profile_dict
            self._cleanup_workers()
            try:
                SoundManager.get_instance().play_levelup()
            except Exception:
                pass
            self.accept()
        else:
            self.btn_do_import.setEnabled(True)
            self.btn_refresh_instances.setEnabled(True)
            self.import_status_lbl.setText(tx(f"Error: {err_msg}", f"Hata: {err_msg}"))
            self.import_status_lbl.setStyleSheet("color: #FF5252; font-size: 11px;")
            QMessageBox.warning(self, tx("Import Error", "İçe Aktarma Hatası"), err_msg)

    def showEvent(self, event):
        super().showEvent(event)
        if self._meta_worker is None:
            self._start_meta_fetch()

    def _start_meta_fetch(self):
        self._meta_worker = MetaFetchWorker(DEFAULT_META_PROVIDER, parent=self)
        self._meta_worker.versions_ready.connect(self._on_meta_versions_ready)
        self._meta_worker.start()

    def _on_meta_versions_ready(self, _versions):
        self.load_versions()

    def _cleanup_workers(self):
        """Detach both workers from this dialog. Neither runs an event loop, so quit() did nothing and
        wait(500) could return while an HTTP fetch or file copy was still going."""
        meta, imp = self._meta_worker, self._import_worker
        self._meta_worker = self._import_worker = None
        if meta and meta.isRunning():
            try:
                meta.versions_ready.disconnect()
            except Exception:
                pass
            _park_thread(meta)
        if imp and imp.isRunning():
            try:
                imp.progress.disconnect()
                imp.finished_import.disconnect()
            except Exception:
                pass
            imp.cancel()  # the importer removes its half-copied folder
            _park_thread(imp)

    def _on_save_clicked(self):
        self._cleanup_workers()
        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass
        self.accept()

    def _on_cancel_clicked(self):
        self._cleanup_workers()
        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass
        self.reject()

    def reject(self):
        self._cleanup_workers()
        super().reject()

    def closeEvent(self, event):
        self._cleanup_workers()
        super().closeEvent(event)

    def load_versions(self):
        curr = self.version_input.currentText().strip()
        self.version_input.blockSignals(True)
        self.version_input.clear()

        discovered = []
        mc_dir = getattr(self.parent(), "mc_dir", None) or os.path.join(os.getenv("APPDATA", ""), ".minecraft")
        versions_dir = os.path.join(mc_dir, "versions")
        if os.path.exists(versions_dir):
            for d in os.listdir(versions_dir):
                if os.path.isdir(os.path.join(versions_dir, d)):
                    base_v = RuntimeProvisioner.extract_base_version(d, default=None)
                    if base_v and base_v not in discovered:
                        discovered.append(base_v)

        show_snaps = getattr(self, "check_snapshots", None) and self.check_snapshots.isChecked()
        show_old = getattr(self, "check_old_versions", None) and self.check_old_versions.isChecked()

        versions = DEFAULT_META_PROVIDER.filter_versions(
            show_snapshots=bool(show_snaps),
            show_old=bool(show_old),
            local_versions=discovered,
        )

        self.version_input.addItems(versions)

        # Restore previous selection or default to 1.20.1
        if curr and self.version_input.findText(curr) >= 0:
            self.version_input.setCurrentIndex(self.version_input.findText(curr))
        else:
            idx = self.version_input.findText("1.20.1")
            if idx >= 0:
                self.version_input.setCurrentIndex(idx)

        self.version_input.setEditable(True)
        self.version_input.blockSignals(False)
        self._update_compatible_loaders()

    def _update_compatible_loaders(self, _text: str = ""):
        mc_ver = self.version_input.currentText().strip()
        curr_loader = self.engine_combo.currentData() or "fabric"
        self.engine_combo.blockSignals(True)
        self.engine_combo.clear()

        loaders = DEFAULT_META_PROVIDER.get_compatible_loaders(mc_ver, lang=getattr(self, "lang", "tr"))
        for label, val in loaders:
            self.engine_combo.addItem(label, val)

        idx = self.engine_combo.findData(curr_loader)
        if idx >= 0:
            self.engine_combo.setCurrentIndex(idx)
        else:
            self.engine_combo.setCurrentIndex(0)
        self.engine_combo.blockSignals(False)

    def get_data(self):
        if self.imported_data:
            return {
                "name": self.imported_data.get("name", ""),
                "version": self.imported_data.get("version", ""),
                "loader": self.imported_data.get("loader", "vanilla"),
                "ram": self.imported_data.get("ram", 4096),
                "imported_path": self.imported_data.get("path", "")
            }
        return {
            "name": self.name_input.text().strip(),
            "version": self.version_input.currentText().strip(),
            "loader": self.engine_combo.currentData() or "fabric",
            "ram": self.ram_input.value()
        }

class ProfileWidget(QWidget):
    update_clicked = Signal(str)

    def __init__(self, name, version, ram, profile_id, icon="", parent=None, lang="tr"):
        super().__init__(parent)
        self.profile_id = profile_id
        self.lang = lang
        self.setFixedHeight(72)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 7, 14, 13)
        layout.setSpacing(12)
        layout.setAlignment(Qt.AlignVCenter)

        self.icon_box = QFrame()
        self.icon_box.setFixedSize(46, 46)
        self.icon_box.setStyleSheet("""

            QFrame {

                background: rgba(139, 92, 246, 0.16);

                border: 1px solid rgba(139, 92, 246, 0.35);

                border-radius: 8px;

            }

        """)
        icon_box_lay = QVBoxLayout(self.icon_box)
        icon_box_lay.setContentsMargins(0, 0, 0, 0)
        disp_icon = icon or "🎮"
        self.icon_lbl = QLabel(disp_icon)
        self.icon_lbl.setAlignment(Qt.AlignCenter)
        is_emoji = any(ord(c) > 0x2000 for c in disp_icon)
        f_size = "22px" if is_emoji else "15px"
        self.icon_lbl.setStyleSheet(f"font-size: {f_size}; font-weight: bold; color: #EDE9FE; background: transparent; font-family: 'Segoe UI Emoji', 'Apple Color Emoji', 'Noto Color Emoji', 'Segoe UI', sans-serif;")
        icon_box_lay.addWidget(self.icon_lbl)
        layout.addWidget(self.icon_box)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(3)
        info_layout.setAlignment(Qt.AlignVCenter)
        name_lbl = QLabel(name)
        name_lbl.setStyleSheet("font-size: 15px; font-weight: 700; color: #F8FAFC; background: transparent;")
        name_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # uzun adlar pencereyi genişletmesin
        name_lbl.setToolTip(name)
        info_layout.addWidget(name_lbl)

        meta_layout = QHBoxLayout()
        meta_layout.setSpacing(6)
        meta_layout.setAlignment(Qt.AlignVCenter)
        disp_version = str(version).replace("fabric-loader-", "fabric-")
        self.v_badge = QLabel(f"v {disp_version}")
        self.v_badge.setStyleSheet("color: #A78BFA; font-size: 12px; font-weight: 600; background: transparent;")

        sep = QLabel("·")
        sep.setStyleSheet("color: #475569; font-weight: bold; font-size: 12px; background: transparent;")

        r_badge = QLabel(f"{ram} MB RAM")
        r_badge.setStyleSheet("color: #94A3B8; font-size: 12px; font-weight: 500; background: transparent;")

        meta_layout.addWidget(self.v_badge)
        meta_layout.addWidget(sep)
        meta_layout.addWidget(r_badge)

        self.update_btn = QPushButton(tx("Update", "Güncelle", lang))
        self.update_btn.setStyleSheet("background: #D97706; color: white; font-weight: 700; border-radius: 6px; padding: 2px 8px; font-size: 11px;")
        self.update_btn.setVisible(False)
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.clicked.connect(lambda checked=False: self.update_clicked.emit(self.profile_id))
        meta_layout.addWidget(self.update_btn)

        meta_layout.addStretch()

        info_layout.addLayout(meta_layout)
        layout.addLayout(info_layout)
        layout.addStretch()

        self.check_lbl = QLabel("✓")
        self.check_lbl.setStyleSheet("font-size: 18px; font-weight: 900; color: #C084FC; background: transparent; padding-right: 6px;")
        self.check_lbl.setVisible(False)
        layout.addWidget(self.check_lbl)

        init_th = "electric_amethyst"
        if parent:
            try:
                win = parent.window() if hasattr(parent, "window") else parent
                if win and hasattr(win, "settings") and isinstance(win.settings, dict):
                    init_th = win.settings.get("theme", "electric_amethyst")
            except Exception:
                pass
        self.set_theme(init_th)

    def set_selected(self, selected: bool):
        if hasattr(self, "check_lbl"):
            self.check_lbl.setVisible(bool(selected))

    def set_theme(self, theme_key):
        self._active_theme = theme_key
        try:
            t = theme_manager.get_theme(theme_key)
            r, g, b = t["rgb"]
            glow = t["glow"]
            self.setStyleSheet("ProfileWidget { background: transparent; border: none; }")
            if hasattr(self, "icon_box"):
                self.icon_box.setStyleSheet(f"""

                    QFrame {{

                        background: rgba({r}, {g}, {b}, 0.16);

                        border: 1px solid rgba({r}, {g}, {b}, 0.35);

                        border-radius: 8px;

                    }}

                """)
            if hasattr(self, "v_badge"):
                self.v_badge.setStyleSheet(f"color: {glow}; font-size: 12px; font-weight: 600; background: transparent;")
            if hasattr(self, "check_lbl"):
                self.check_lbl.setStyleSheet(f"font-size: 18px; font-weight: 900; color: {glow}; background: transparent; padding-right: 6px;")
        except Exception:
            pass

    def set_language(self, lang="tr"):
        self.lang = lang
        if hasattr(self, "update_btn"):
            self.update_btn.setText(tx("Update", "Güncelle", lang))

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(200, 72)


class VegaInstallModal(QDialog):
    canceled = Signal()

    def __init__(self, pack_name="Modpack", parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModal)
        self.setFixedSize(520, 230)
        self._is_cancelled = False

        self.lang = "tr"
        if parent and hasattr(parent, "settings") and isinstance(parent.settings, dict):
            self.lang = parent.settings.get("language", "tr")
        elif parent and hasattr(parent, "lang"):
            self.lang = parent.lang

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        theme_key = "electric_amethyst"
        if parent and hasattr(parent, "settings") and isinstance(parent.settings, dict):
            theme_key = parent.settings.get("theme", "electric_amethyst")
        t = theme_manager.get_theme(theme_key)
        r, g, b = t["rgb"]
        primary = t["primary"]
        glow = t["glow"]
        prim_light = t["primary_light"]

        secondary = t.get("secondary", "#06B6D4")

        self.container = QFrame(self)
        self.container.setStyleSheet(f"""

            QFrame {{

                background-color: rgba(18, 18, 26, 0.98);

                border: 2px solid {primary};

                border-radius: 16px;

            }}

        """)
        c_layout = QVBoxLayout(self.container)
        c_layout.setContentsMargins(24, 20, 24, 20)
        c_layout.setSpacing(12)

        # Header: Icon + Title
        header = QHBoxLayout()
        header.setSpacing(10)
        icon_lbl = QLabel("")
        icon_lbl.setVisible(False)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(tx("Vega Modpack Installer", "Vega Modpack Yükleyici"))
        title_lbl.setStyleSheet("font-size: 16px; font-weight: 800; color: #F8FAFC; background: transparent; border: none;")
        title_col.addWidget(title_lbl)

        self.pack_lbl = QLabel(pack_name)
        self.pack_lbl.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {glow}; background: transparent; border: none;")
        title_col.addWidget(self.pack_lbl)
        header.addLayout(title_col, 1)

        self.counter_lbl = QLabel(tx("Preparing...", "Hazırlanıyor..."))
        self.counter_lbl.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {glow}; background: rgba({r}, {g}, {b}, 0.15); border: 1px solid rgba({r}, {g}, {b}, 0.3); border-radius: 6px; padding: 3px 10px;")
        header.addWidget(self.counter_lbl)
        c_layout.addLayout(header)

        # Status text
        self.status_lbl = QLabel(tx("Inspecting modpack archive...", "Modpack arşivi inceleniyor..."))
        self.status_lbl.setStyleSheet("font-size: 12px; color: #94A3B8; background: transparent; border: none;")
        self.status_lbl.setWordWrap(True)
        c_layout.addWidget(self.status_lbl)

        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(14)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet(f"""

            QProgressBar {{

                background-color: rgba(255, 255, 255, 0.07);

                border: 1px solid rgba({r}, {g}, {b}, 0.3);

                border-radius: 7px;

                text-align: center;

            }}

            QProgressBar::chunk {{

                background: {prim_light};

                border-radius: 6px;

            }}

        """)
        self.progress_bar.setRange(0, 0)
        c_layout.addWidget(self.progress_bar)

        # Footer (Cancel button)
        footer = QHBoxLayout()
        footer.addStretch()
        self.cancel_btn = QPushButton(tx("Cancel", "İptal Et"))
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.setStyleSheet("""

            QPushButton {

                background: rgba(239, 68, 68, 0.12);

                color: #F87171;

                border: 1px solid rgba(239, 68, 68, 0.35);

                border-radius: 8px;

                padding: 6px 18px;

                font-size: 12px;

                font-weight: 700;

            }

            QPushButton:hover {

                background: rgba(239, 68, 68, 0.25);

                border-color: #EF4444;

                color: #FFFFFF;

            }

        """)
        self.cancel_btn.clicked.connect(self.on_cancel)
        footer.addWidget(self.cancel_btn)
        c_layout.addLayout(footer)

        layout.addWidget(self.container)

        if parent:
            geom = parent.geometry()
            self.move(geom.center() - self.rect().center())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.on_cancel()  # Esc closed the modal and left the download running
            return
        super().keyPressEvent(event)

    def on_cancel(self):
        if not self._is_cancelled:
            self._is_cancelled = True
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_click()
            except Exception:
                pass
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText(tx("Cancelling...", "İptal Ediliyor..."))
            self.status_lbl.setText(tx("Cancelling operation, please wait...", "İşlem iptal ediliyor, lütfen bekleyin..."))
            self.canceled.emit()

    def set_status(self, text):
        self.status_lbl.setText(text)

    def set_progress(self, current, total):
        if total < 0:  # percentage mode (game engine install), not a mod count
            self.progress_bar.setRange(0, -total)
            self.progress_bar.setValue(current)
            self.counter_lbl.setText(tx(f"Game engine {current}%", f"Oyun motoru %{current}"))
        elif total == 0:
            self.progress_bar.setRange(0, 0)
            self.counter_lbl.setText(tx("Preparing...", "Hazırlanıyor..."))
        else:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(current)
            pct = int((current / total) * 100) if total > 0 else 0
            self.counter_lbl.setText(tx(f"{current} / {total} Mods ({pct}%)", f"{current} / {total} Mod (%{pct})"))



class CustomProgressOverlay(QDialog):
    def __init__(self, filename, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(500, 150)

        self.lang = "tr"
        if parent and hasattr(parent, "settings") and isinstance(parent.settings, dict):
            self.lang = parent.settings.get("language", "tr")
        elif parent and hasattr(parent, "lang"):
            self.lang = parent.lang

        theme_key = "electric_amethyst"
        if parent and hasattr(parent, "settings") and isinstance(parent.settings, dict):
            theme_key = parent.settings.get("theme", "electric_amethyst")
        t = theme_manager.get_theme(theme_key)
        r, g, b = t["rgb"]
        primary = t["primary"]
        glow = t["glow"]
        prim_light = t["primary_light"]

        secondary = t.get("secondary", "#06B6D4")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        container = QWidget()
        container.setStyleSheet(f"""

            QWidget {{

                background-color: rgba(20, 20, 25, 240);

                border: 2px solid {primary};

                border-radius: 15px;

            }}

        """)
        clayout = QVBoxLayout(container)
        clayout.setContentsMargins(20, 20, 20, 20)

        self.title_lbl = QLabel(tx("Installing Mod...", "Mod Kuruluyor..."))
        self.title_lbl.setStyleSheet(f"color: {glow}; font-size: 22px; font-weight: bold; border: none; background: transparent;")
        self.title_lbl.setAlignment(Qt.AlignCenter)
        clayout.addWidget(self.title_lbl)

        self.desc_lbl = QLabel(tx(f"Downloading {filename}...", f"{filename} indiriliyor..."))
        self.desc_lbl.setStyleSheet("color: #DDDDDD; font-size: 14px; border: none; background: transparent;")
        self.desc_lbl.setAlignment(Qt.AlignCenter)
        clayout.addWidget(self.desc_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setStyleSheet(f"""

            QProgressBar {{

                border: 1px solid rgba({r}, {g}, {b}, 0.35);

                border-radius: 5px;

                text-align: center;

                color: white;

                font-weight: bold;

                background: #111;

            }}

            QProgressBar::chunk {{

                background: {prim_light};

                border-radius: 3px;

            }}

        """)
        self.progress_bar.setValue(0)
        clayout.addWidget(self.progress_bar)

        layout.addWidget(container)

        if parent:
            geom = parent.geometry()
            self.move(geom.center() - self.rect().center())

    def update_progress(self, val, text=None):
        self.progress_bar.setValue(val)
        if text:
            self.desc_lbl.setText(text)


_MAIN_FONTS_LOADED = False

def load_custom_fonts(base_dir=None):
    """Loads bundled Minecraft pixel fonts (Minecraft Five, Minecraft) into QFontDatabase."""
    global _MAIN_FONTS_LOADED
    if _MAIN_FONTS_LOADED:
        return
    try:
        if not base_dir:
            if getattr(sys, 'frozen', False):
                base_dir = os.path.dirname(sys.executable)
            else:
                base_dir = os.path.dirname(os.path.abspath(__file__))
        fonts_dir = os.path.join(base_dir, "assets", "fonts")
        if os.path.exists(fonts_dir):
            for fname in os.listdir(fonts_dir):
                if fname.lower().endswith((".ttf", ".otf")):
                    QFontDatabase.addApplicationFont(os.path.join(fonts_dir, fname))
        _MAIN_FONTS_LOADED = True
    except Exception:
        pass
