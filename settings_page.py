import os

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressDialog,
                               QPushButton, QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget)
from PySide6.QtCore import Qt

from auth_window import MicrosoftLoginDialog
from ui_components import safe_open_path
import theme_manager
import i18n
from i18n import tx
from version_info import __version__, __author__


class SettingsPageMixin:
    def _build_settings_page(self):
        from PySide6.QtWidgets import QGridLayout, QFileDialog, QFrame, QLayout
        page = QWidget()
        outer_layout = QVBoxLayout(page)
        outer_layout.setContentsMargins(24, 20, 24, 20)
        outer_layout.setSpacing(16)

        self.lbl_settings_title = QLabel("UYGULAMA AYARLARI")
        self.lbl_settings_title.setStyleSheet("font-family: 'Minecraft Five', 'Segoe UI', sans-serif; font-size: 16px; font-weight: bold; color: #F8FAFC; letter-spacing: 0.5px; background: transparent;")
        outer_layout.addWidget(self.lbl_settings_title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        grid = QGridLayout(container)
        grid.setContentsMargins(0, 0, 8, 0)
        grid.setSpacing(16)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        card_qss = """
            QFrame#SettingsCard {
                background-color: #111322;
                border: 1px solid rgba(139, 92, 246, 0.18);
                border-top: 1.5px solid rgba(139, 92, 246, 0.35);
                border-bottom: 2.5px solid #08090F;
                border-radius: 10px;
            }
        """

        input_qss = """
            QComboBox, QSpinBox, QLineEdit {
                background-color: #0E101C;
                color: #F8FAFC;
                padding: 8px 12px;
                border-radius: 6px;
                border: 1px solid rgba(139, 92, 246, 0.22);
                font-size: 13px;
            }
            QComboBox:hover, QSpinBox:hover, QLineEdit:focus {
                border: 1px solid #A855F7;
                background-color: #16192C;
            }
        """

        btn_qss = """
            QPushButton {
                background-color: #16192C;
                color: #CBD5E1;
                font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                border: 1px solid rgba(139, 92, 246, 0.22);
                border-top: 1.5px solid rgba(139, 92, 246, 0.35);
                border-bottom: 2.5px solid #08090F;
                border-radius: 6px;
                padding: 8px 16px;
                font-size: 12px;
                font-weight: 600;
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
                padding-top: 9px;
                padding-bottom: 5px;
            }
            QPushButton#BtnAccLogin {
                background: #8B5CF6;
                color: #FFFFFF;
                font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 700;
                border-radius: 6px;
                padding: 7px 16px;
                border: 1px solid #6D28D9;
                border-top: 1.5px solid #A78BFA;
                border-left: 1.5px solid #8B5CF6;
                border-right: 1.5px solid #6D28D9;
                border-bottom: 2.5px solid #4C1D95;
            }
            QPushButton#BtnAccLogin:hover {
                background: #A855F7;
                border-top: 1.5px solid #C084FC;
            }
            QPushButton#BtnAccLogin:pressed {
                background-color: #6D28D9;
                padding-top: 8px;
                padding-bottom: 6px;
            }
            QPushButton#BtnAccLogout {
                background-color: #16192C;
                color: #CBD5E1;
                font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 600;
                border-radius: 6px;
                padding: 7px 16px;
                border: 1px solid rgba(139, 92, 246, 0.22);
                border-top: 1.5px solid rgba(139, 92, 246, 0.35);
                border-bottom: 2.5px solid #08090F;
            }
            QPushButton#BtnAccLogout:hover {
                background-color: rgba(239, 68, 68, 0.15);
                border: 1px solid #EF4444;
                border-top: 1.5px solid #F87171;
                border-bottom: 2.5px solid #7F1D1D;
                color: #FCA5A5;
            }
            QPushButton#BtnAccLogout:pressed {
                background-color: #121022;
                padding-top: 8px;
                padding-bottom: 6px;
            }
            QPushButton#BtnCheckUpdates {
                background: #8B5CF6;
                color: #FFFFFF;
                font-family: 'Monocraft', 'Minecraft Five', 'Segoe UI', sans-serif;
                font-size: 12px;
                font-weight: 700;
                border: 1px solid #6D28D9;
                border-top: 1.5px solid #A78BFA;
                border-left: 1.5px solid #8B5CF6;
                border-right: 1.5px solid #6D28D9;
                border-bottom: 2.5px solid #4C1D95;
                border-radius: 6px;
                padding: 8px 16px;
            }
            QPushButton#BtnCheckUpdates:hover {
                background: #A855F7;
                border-top: 1.5px solid #C084FC;
            }
            QPushButton#BtnCheckUpdates:pressed {
                background-color: #6D28D9;
                border-top: 2px solid #4C1D95;
                border-bottom: 1px solid #A78BFA;
                padding-top: 9px;
                padding-bottom: 5px;
            }
        """
        chk_icon = os.path.join(self.base_dir, "assets", "check.png").replace("\\", "/")
        chk_qss = f"""

            QCheckBox {{

                color: #F8FAFC;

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

                border: 1px solid rgba(255, 255, 255, 0.25);

                background: rgba(26, 26, 38, 0.9);

            }}

            QCheckBox::indicator:hover {{

                border: 1px solid #A855F7;

                background: rgba(139, 92, 246, 0.15);

            }}

            QCheckBox::indicator:checked {{

                background: #8B5CF6;

                border: 1px solid #C084FC;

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
            t_data = theme_manager.get_theme(theme_key)
            card_themed_qss = theme_manager.generate_theme_qss(self._settings_card_base_qss, theme_key)
            card.setStyleSheet(card_themed_qss)
            lay = QVBoxLayout(card)
            lay.setContentsMargins(18, 16, 18, 16)
            lay.setSpacing(14)
            hdr = QLabel(title_text)
            hdr.setObjectName("SettingsCardHeader")
            hdr.setStyleSheet(f"font-family: 'Minecraft Five', 'Segoe UI', sans-serif; font-size: 12px; font-weight: bold; color: {t_data.get('glow', '#C084FC')}; letter-spacing: 0.8px; background: transparent; border: none; margin-bottom: 2px;")
            lay.addWidget(hdr)
            return card, lay, hdr

        label_style = "color: #94A3B8; font-size: 11px; font-weight: 600; letter-spacing: 0.5px; background: transparent; border: none;"

        def _add_field(parent_layout, label_widget, control_or_layout):
            box = QVBoxLayout()
            box.setSpacing(4)
            box.setContentsMargins(0, 0, 0, 0)
            if label_widget is not None:
                label_widget.setStyleSheet(label_style)
                box.addWidget(label_widget)
            if isinstance(control_or_layout, QLayout):
                box.addLayout(control_or_layout)
            elif control_or_layout is not None:
                box.addWidget(control_or_layout)
            parent_layout.addLayout(box)

        # --- KART 1: Genel, Dil & Pencere Boyutu ---
        card_gen, lay_gen, self.lbl_card_gen_hdr = _make_settings_card("GENEL, DİL & PENCERE")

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
        lay_gen.addStretch()

        # --- KART 2: Oyun & Performans (Java / RAM) ---
        card_perf, lay_perf, self.lbl_card_perf_hdr = _make_settings_card("OYUN & PERFORMANS (JAVA / RAM)")

        self.lbl_defram_field = QLabel("Varsayılan RAM Miktarı (MB):")
        ram_row = QHBoxLayout()
        ram_row.setSpacing(8)
        self.spin_default_ram = QSpinBox()
        self.spin_default_ram.setRange(1024, 32768)
        self.spin_default_ram.setSingleStep(512)
        self.spin_default_ram.setValue(int(self.settings.get("default_ram", 4096) or 4096))
        self.spin_default_ram.valueChanged.connect(self._on_settings_changed)
        self.btn_apply_ram_all = QPushButton("Tüm Profillere Uygula")
        self.btn_apply_ram_all.setCursor(Qt.PointingHandCursor)
        self.btn_apply_ram_all.clicked.connect(lambda checked=False: self._apply_ram_to_all_profiles())
        ram_row.addWidget(self.spin_default_ram, 1)
        ram_row.addWidget(self.btn_apply_ram_all)
        _add_field(lay_perf, self.lbl_defram_field, ram_row)

        self.lbl_java_field = QLabel("Özel Java Yolu (Boş = Otomatik):")
        java_row = QHBoxLayout()
        java_row.setSpacing(8)
        self.line_java_path = QLineEdit(self.settings.get("java_path", ""))
        self.line_java_path.setPlaceholderText("Otomatik (Varsayılan Java)")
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
        _add_field(lay_perf, self.lbl_java_field, java_row)

        self.lbl_jvm_field = QLabel("Ek JVM Argümanları:")
        self.line_jvm_args = QLineEdit(self.settings.get("jvm_args", ""))
        self.line_jvm_args.setPlaceholderText("Örn: -XX:+UseG1GC -Dsun.rmi.dgc.server.gcInterval=2147483646")
        self.line_jvm_args.textChanged.connect(self._on_settings_changed)
        _add_field(lay_perf, self.lbl_jvm_field, self.line_jvm_args)

        self.lbl_temurin_field = QLabel("Dahili Java Runtimes (Adoptium Temurin):")
        self.temurin_container = QFrame()
        self.temurin_container.setObjectName("TemurinContainer")
        self.temurin_container.setStyleSheet("""

            QFrame#TemurinContainer {

                background: rgba(15, 23, 42, 0.45);

                border: 1px solid rgba(255, 255, 255, 0.08);

                border-radius: 8px;

                padding: 6px;

            }

        """)
        lay_tem = QVBoxLayout(self.temurin_container)
        lay_tem.setContentsMargins(10, 8, 10, 8)
        lay_tem.setSpacing(6)

        self._temurin_rows = {}
        for major, label_txt, sub_txt in [
            (8, "Java 8 LTS", "MC <= 1.16.5"),
            (17, "Java 17 LTS", "MC 1.17 - 1.20.4"),
            (21, "Java 21 LTS", "MC 1.20.5 - 1.21.x"),
            (25, "Java 25 LTS", "MC 26.1+"),
        ]:
            r_lay = QHBoxLayout()
            r_lay.setSpacing(10)

            lbl_title = QLabel(f"<b>{label_txt}</b> <span style='color: #64748B;'>({sub_txt})</span>")
            lbl_title.setStyleSheet("font-size: 11px; color: #E2E8F0; background: transparent;")
            lbl_title.setTextFormat(Qt.RichText)

            lbl_status = QLabel(tx("Checking...", "Kontrol ediliyor..."))
            lbl_status.setStyleSheet("font-size: 11px; color: #94A3B8; background: transparent;")

            btn_dl = QPushButton(tx("Download", "İndir"))
            btn_dl.setCursor(Qt.PointingHandCursor)
            btn_dl.setStyleSheet("""

                QPushButton {

                    background: rgba(59, 130, 246, 0.15);

                    color: #60A5FA;

                    border: 1px solid rgba(59, 130, 246, 0.3);

                    border-radius: 4px;

                    padding: 3px 10px;

                    font-size: 11px;

                    font-weight: 600;

                }

                QPushButton:hover {

                    background: rgba(59, 130, 246, 0.3);

                    border-color: #60A5FA;

                }

            """)
            btn_dl.clicked.connect(lambda checked=False, m=major: self._install_temurin_manual(m))

            r_lay.addWidget(lbl_title, 2)
            r_lay.addWidget(lbl_status, 3)
            r_lay.addWidget(btn_dl, 0)
            lay_tem.addLayout(r_lay)

            self._temurin_rows[major] = {
                "title": lbl_title,
                "status": lbl_status,
                "btn": btn_dl,
                "sub_txt": sub_txt,
                "label_txt": label_txt,
            }

        _add_field(lay_perf, self.lbl_temurin_field, self.temurin_container)
        lay_perf.addStretch()

        # --- KART 3: Microsoft Hesabı, Görünüm & Sesler ---
        card_acc, lay_acc, self.lbl_card_acc_hdr = _make_settings_card("HESAP, GÖRÜNÜM & SESLER")

        self.lbl_acc_status = QLabel("")
        self.lbl_acc_status.setStyleSheet("font-size: 14px; font-weight: bold; color: white; background: transparent;")
        lay_acc.addWidget(self.lbl_acc_status)

        acc_btn_row = QHBoxLayout()
        acc_btn_row.setSpacing(8)
        self.btn_acc_login = QPushButton("Giriş Yap / Hesap Değiştir")
        self.btn_acc_login.setObjectName("BtnAccLogin")
        self.btn_acc_login.setCursor(Qt.PointingHandCursor)
        self.btn_acc_login.clicked.connect(lambda checked=False: self._settings_login_microsoft())

        self.btn_acc_logout = QPushButton("Oturumu Kapat")
        self.btn_acc_logout.setObjectName("BtnAccLogout")
        self.btn_acc_logout.setCursor(Qt.PointingHandCursor)
        self.btn_acc_logout.clicked.connect(lambda checked=False: self._settings_logout_microsoft())
        acc_btn_row.addWidget(self.btn_acc_login, 1)
        acc_btn_row.addWidget(self.btn_acc_logout)
        _add_field(lay_acc, None, acc_btn_row)

        # Theme Selector
        self.lbl_theme_field = QLabel("Arayüz Teması / Vurgu:")
        self.combo_theme = QComboBox()
        self.combo_theme.blockSignals(True)
        curr_lang = self.settings.get("language", "tr")
        for k, name in theme_manager.get_theme_names(curr_lang):
            self.combo_theme.addItem(name, k)
        cur_t = self.settings.get("theme", "electric_amethyst")
        idx_t = self.combo_theme.findData(cur_t)
        if idx_t >= 0:
            self.combo_theme.setCurrentIndex(idx_t)
        self.combo_theme.blockSignals(False)
        self.combo_theme.currentIndexChanged.connect(self._on_theme_changed)
        _add_field(lay_acc, self.lbl_theme_field, self.combo_theme)

        # Ambient Particles Toggle & Preset Selector
        self.check_particles = QCheckBox("Ortam Parçacıkları (Akıllı Performans Modu)")
        self.check_particles.blockSignals(True)
        self.check_particles.setChecked(bool(self.settings.get("particles_enabled", True)))
        self.check_particles.blockSignals(False)
        self.check_particles.toggled.connect(self._on_particles_toggled)
        lay_acc.addWidget(self.check_particles)

        part_row = QHBoxLayout()
        part_row.setSpacing(8)
        self.lbl_particle_preset = QLabel("Parçacık Efekti:")
        self.combo_particle_preset = QComboBox()
        presets_list = [
            ("portal", "Nether & Ender Portal (Varsayılan)", "Nether & Ender Portal (Default)"),
            ("runes", "Büyü Masası Rünleri (SGA)", "Enchanting Runes (SGA)"),
            ("stars", "End Çubuğu Yıldızları", "End Rod Stars"),
            ("souls", "Ruhlar & Sculk", "Souls & Sculk"),
            ("sparkles", "Kıvılcımlar & Alevler", "Sparkles & Flames"),
            ("all", "Karışık (Tümü)", "Mixed (All)"),
        ]
        curr_lang = self.settings.get("language", "tr")
        for k, tr_t, en_t in presets_list:
            self.combo_particle_preset.addItem(en_t if curr_lang == "en" else tr_t, k)
        cur_preset = self.settings.get("particle_preset", "portal")
        idx_p = self.combo_particle_preset.findData(cur_preset)
        if idx_p >= 0:
            self.combo_particle_preset.setCurrentIndex(idx_p)
        self.combo_particle_preset.currentIndexChanged.connect(self._on_particle_preset_changed)
        part_row.addWidget(self.lbl_particle_preset)
        part_row.addWidget(self.combo_particle_preset, 1)
        _add_field(lay_acc, None, part_row)

        part_opacity_row = QHBoxLayout()
        part_opacity_row.setSpacing(8)
        self.lbl_particle_opacity = QLabel(tx("Opacity Level:", "Saydamlık Düzeyi:"))
        t_data_initial = theme_manager.get_theme(cur_t)
        initial_glow = t_data_initial.get("glow", "#C084FC")

        self.slider_particle_opacity = QSlider(Qt.Horizontal)
        self.slider_particle_opacity.setRange(5, 100)
        self.slider_particle_opacity.setValue(int(self.settings.get("particle_opacity", 50)))
        self.slider_particle_opacity.setStyleSheet(self._get_slider_qss(cur_t))
        self.lbl_part_opacity_val = QLabel(f"%{self.slider_particle_opacity.value()}")
        self.lbl_part_opacity_val.setStyleSheet(f"color: {initial_glow}; font-weight: 700; font-size: 12px; min-width: 38px;")
        self.slider_particle_opacity.valueChanged.connect(self._on_particle_opacity_changed)
        part_opacity_row.addWidget(self.lbl_particle_opacity)
        part_opacity_row.addWidget(self.slider_particle_opacity, 1)
        part_opacity_row.addWidget(self.lbl_part_opacity_val)
        _add_field(lay_acc, None, part_opacity_row)

        # Sound Effects Toggle & Volume Slider
        self.check_sounds = QCheckBox("UI & Bildirim Ses Efektleri")
        self.check_sounds.blockSignals(True)
        self.check_sounds.setChecked(bool(self.settings.get("sound_enabled", True)))
        self.check_sounds.blockSignals(False)
        self.check_sounds.toggled.connect(self._on_sounds_toggled)
        lay_acc.addWidget(self.check_sounds)

        vol_row = QHBoxLayout()
        vol_row.setSpacing(8)
        self.lbl_volume_field = QLabel("Ses Düzeyi:")
        self.slider_volume = QSlider(Qt.Horizontal)
        self.slider_volume.setRange(0, 100)
        self.slider_volume.setValue(int(self.settings.get("sound_volume", 70)))
        self.slider_volume.setStyleSheet(self._get_slider_qss(cur_t))
        self.lbl_vol_val = QLabel(f"%{self.slider_volume.value()}")
        self.lbl_vol_val.setStyleSheet(f"color: {initial_glow}; font-weight: 700; font-size: 12px; min-width: 38px;")
        self.slider_volume.valueChanged.connect(self._on_volume_changed)

        self.btn_test_sound = QPushButton("Test")
        self.btn_test_sound.setCursor(Qt.PointingHandCursor)
        self.btn_test_sound.setStyleSheet("padding: 4px 10px; font-size: 11px;")
        self.btn_test_sound.clicked.connect(lambda checked=False: self._test_sound())

        vol_row.addWidget(self.lbl_volume_field)
        vol_row.addWidget(self.slider_volume, 1)
        vol_row.addWidget(self.lbl_vol_val)
        vol_row.addWidget(self.btn_test_sound)
        _add_field(lay_acc, None, vol_row)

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
        _add_field(lay_acc, self.lbl_bg_field, bg_row)
        lay_acc.addStretch()

        # --- KART 4: Depolama & Güncelleme / Hakkında ---
        card_sys, lay_sys, self.lbl_card_sys_hdr = _make_settings_card("DEPOLAMA & GÜNCELLEME")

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
        self.btn_clear_cache = QPushButton("Log & Önbellek Temizle")
        self.btn_clear_cache.setCursor(Qt.PointingHandCursor)
        self.btn_clear_cache.clicked.connect(lambda checked=False: self._clear_launcher_cache())
        folder_grid.addWidget(self.btn_f_mc, 0, 0)
        folder_grid.addWidget(self.btn_f_prof, 0, 1)
        folder_grid.addWidget(self.btn_f_srv, 1, 0)
        folder_grid.addWidget(self.btn_clear_cache, 1, 1)
        lay_sys.addLayout(folder_grid)

        ver_row = QHBoxLayout()
        ver_row.setSpacing(8)
        self.lbl_version_info = QLabel(f"Vega Launcher v{__version__} — by {__author__}")
        self.lbl_version_info.setStyleSheet("color: #94A3B8; font-size: 12px; font-weight: 600; background: transparent;")
        self.btn_check_updates = QPushButton("GÜNCELLEMELERİ KONTROL ET")
        self.btn_check_updates.setObjectName("BtnCheckUpdates")
        self.btn_check_updates.setCursor(Qt.PointingHandCursor)
        self.btn_check_updates.clicked.connect(lambda checked=False: self._manual_check_updates())
        ver_row.addWidget(self.lbl_version_info)
        ver_row.addStretch()
        ver_row.addWidget(self.btn_check_updates)
        lay_sys.addSpacing(6)
        lay_sys.addLayout(ver_row)
        lay_sys.addStretch()

        grid.addWidget(card_gen, 0, 0)
        grid.addWidget(card_perf, 0, 1)
        grid.addWidget(card_acc, 1, 0)
        grid.addWidget(card_sys, 1, 1)

        scroll.setWidget(container)
        outer_layout.addWidget(scroll, 1)

        self._refresh_account_status_label()
        self._refresh_temurin_ui()
        return page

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
                lbl_status = info["status"]
                btn = info["btn"]
                sub = info["sub_txt"]
                lbl_txt = info["label_txt"]

                lbl_title.setText(f"<b>{lbl_txt}</b> <span style='color: #64748B;'>({sub})</span>")
                if installed:
                    if is_portable:
                        lbl_status.setText(
                            f"<span style='color: #4ADE80; font-weight: bold;'>✓ {tx('Installed', 'Kurulu')}</span> <span style='color: #94A3B8;'>({ver_str})</span>"
                        )
                        btn.setText(tx("Reinstall", "Yeniden Kur"))
                    else:
                        lbl_status.setText(
                            f"<span style='color: #38BDF8; font-weight: bold;'>✓ {tx('System', 'Sistem')}</span> <span style='color: #94A3B8;'>({ver_str})</span>"
                        )
                        btn.setText(tx("Install Local", "Dahili Kur"))
                else:
                    lbl_status.setText(
                        f"<span style='color: #F87171; font-weight: bold;'>✗ {tx('Not Found', 'Yüklü Değil')}</span>"
                    )
                    btn.setText(tx("Download", "İndir"))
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
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        if acc_name:
            type_label = " (Offline)" if (lang == "en" and acc_type == "offline") else (" (Çevrimdışı)" if acc_type == "offline" else " (Microsoft)")
            color = "#38BDF8" if acc_type == "offline" else "#34D399"
            self.lbl_acc_status.setText(f"{tx('Active Account', 'Aktif Hesap')}: {acc_name}{type_label}")
            self.lbl_acc_status.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {color}; background: transparent;")
        else:
            self.lbl_acc_status.setText(tx("Not Logged In", "Giriş Yapılmadı"))
            self.lbl_acc_status.setStyleSheet("font-size: 13px; font-weight: 600; color: #94A3B8; background: transparent;")
    def _on_theme_changed(self):
        if not hasattr(self, "combo_theme"):
            return
        theme_key = self.combo_theme.currentData() or "electric_amethyst"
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

    def _on_particle_opacity_changed(self, value):
        self.settings["particle_opacity"] = int(value)
        if hasattr(self, "lbl_part_opacity_val"):
            self.lbl_part_opacity_val.setText(f"%{value}")
        self.save_config()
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
        self.save_config()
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
        self.settings["java_path"] = self.line_java_path.text().strip()
        self.settings["jvm_args"] = self.line_jvm_args.text().strip()
        theme_val = self.combo_theme.currentData() if hasattr(self, "combo_theme") else None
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
        self.save_config()
        if new_lang != old_lang:
            self.apply_language(new_lang)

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
        if hasattr(self, "sound_mgr") and self.sound_mgr:
            self.sound_mgr.play_fizz()
        removed = 0
        logs_dir = os.path.join(self.mc_dir, "logs")
        crash_dir = os.path.join(self.mc_dir, "crash-reports")
        for d in (logs_dir, crash_dir):
            if os.path.exists(d):
                for f in os.listdir(d):
                    fp = os.path.join(d, f)
                    if os.path.isfile(fp):
                        try:
                            os.remove(fp)
                            removed += 1
                        except Exception:
                            pass
        QMessageBox.information(
            self,
            tx("Cleared", "Temizlendi"),
            tx(f"Cleared {removed} old log/crash report file(s).", f"{removed} adet eski log/çökme raporu temizlendi.")
        )

    def _manual_check_updates(self):
        if not hasattr(self, "_app_updater") or self._app_updater is None:
            from app_updater import AppUpdater
            self._app_updater = AppUpdater(self, __version__)
        self._app_updater.check(manual=True)
