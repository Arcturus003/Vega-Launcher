from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QSpinBox,
                               QPlainTextEdit, QLineEdit, QComboBox, QListWidget, QCheckBox,
                               QFormLayout, QProgressBar, QFrame, QGridLayout, QSizePolicy)
from PySide6.QtCore import Qt, QTimer
from sound_manager import SoundManager


class ServerPagesMixin:
    def _build_control_page(self):
        # 1. Sayfa: Kontrol Paneli (Orta Özet & Mini Konsol + Sağda Aksiyon Paneli)
        page_kontrol = QWidget()
        page_kontrol_layout = QHBoxLayout(page_kontrol)
        page_kontrol_layout.setContentsMargins(0, 0, 0, 0)
        page_kontrol_layout.setSpacing(12)
        
        # Orta Alan: 2x2 Özet Kartları + Canlı Mini Konsol
        from PySide6.QtWidgets import QSizePolicy
        center_dashboard = QWidget()
        center_dashboard.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        center_dashboard.setMinimumWidth(0)
        center_layout = QVBoxLayout(center_dashboard)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(10)
        
        telemetry_box = QFrame()
        telemetry_box.setObjectName("UnifiedTelemetry")
        telemetry_box.setFixedHeight(102)
        telemetry_box.setStyleSheet("#UnifiedTelemetry { background-color: #1A1A1E; border: 1px solid #282830; border-radius: 6px; }")
        
        cards_grid = QGridLayout(telemetry_box)
        cards_grid.setContentsMargins(8, 4, 8, 4)
        cards_grid.setSpacing(6)
        cards_grid.setColumnStretch(0, 1)
        cards_grid.setColumnStretch(1, 1)
        
        self.summary_cards = []
        self.summary_card_subs = []
        
        def _make_card(header_text, main_text, sub_text, on_click, sound_type="teleport"):
            card = QFrame()
            card.setObjectName("ServerSummaryCard")
            card.setCursor(Qt.PointingHandCursor)
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            card.setStyleSheet("#ServerSummaryCard { background-color: transparent; border: none; } #ServerSummaryCard:hover { background-color: rgba(255, 255, 255, 0.04); border-radius: 4px; }")
            c_layout = QVBoxLayout(card)
            c_layout.setContentsMargins(8, 4, 8, 4)
            c_layout.setSpacing(1)
            lbl_h = QLabel(header_text)
            lbl_h.setMinimumWidth(0)
            lbl_h.setStyleSheet("font-size: 11px; font-weight: bold; color: #888888; background: transparent; border: none;")
            lbl_m = QLabel(main_text)
            lbl_m.setMinimumWidth(0)
            lbl_m.setStyleSheet("font-size: 13px; font-weight: bold; color: #FFFFFF; background: transparent; border: none;")
            lbl_s = QLabel(sub_text)
            lbl_s.setMinimumWidth(0)
            lbl_s.setStyleSheet("font-size: 11px; color: #C084FC; background: transparent; border: none;")
            c_layout.addWidget(lbl_h)
            c_layout.addWidget(lbl_m)
            c_layout.addWidget(lbl_s)
            def _handle_card_click(event):
                if event.button() == Qt.LeftButton:
                    try:
                        from sound_manager import SoundManager
                        if sound_type == "pop":
                            SoundManager.get_instance().play_pop()
                        else:
                            self._shortcut_teleport_nav = True
                            SoundManager.get_instance().play_teleport()
                    except Exception:
                        pass
                    on_click()
                    self._shortcut_teleport_nav = False
            card.mousePressEvent = _handle_card_click
            self.summary_cards.append(card)
            self.summary_card_subs.append(lbl_s)
            return card, lbl_h, lbl_m, lbl_s

        card_sw, self.lbl_card_sw_hdr, self.lbl_card_software, self.lbl_card_software_sub = _make_card(
            "YAZILIM & DÜNYA", "Kontrol Ediliyor...", "Ayarlara git ➔",
            lambda: self.side_tabs.setCurrentRow(2),
            sound_type="teleport"
        )
        card_addr, self.lbl_card_addr_hdr, self.lbl_card_address, self.lbl_card_address_sub = _make_card(
            "BAĞLANTI ADRESİ", "localhost:25565", "Kopyala",
            self.copy_server_address,
            sound_type="pop"
        )
        card_pl, self.lbl_card_pl_hdr, self.lbl_card_players, self.lbl_card_players_sub = _make_card(
            "OYUNCULAR", "0 / 20 Çevrimiçi", "Oyunculara git ➔",
            lambda: self.side_tabs.setCurrentRow(3),
            sound_type="teleport"
        )
        card_cnt, self.lbl_card_cnt_hdr, self.lbl_card_content, self.lbl_card_content_sub = _make_card(
            "MOD & YEDEK", "0 Mod • 0 Yedek", "Modlar & Yedekler ➔",
            lambda: self.side_tabs.setCurrentRow(5),
            sound_type="teleport"
        )
        
        cards_grid.addWidget(card_sw, 0, 0)
        cards_grid.addWidget(card_addr, 0, 1)
        cards_grid.addWidget(card_pl, 1, 0)
        cards_grid.addWidget(card_cnt, 1, 1)
        center_layout.addWidget(telemetry_box)
        
        # Alt Kısım: Canlı Mini Konsol (Filtreleme + Log Akışı + Komut Gönderme)
        mini_console_frame = QFrame()
        mini_console_frame.setObjectName("MiniConsoleFrame")
        mini_console_frame.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        mini_console_frame.setStyleSheet("""
            QFrame#MiniConsoleFrame {
                background-color: #141416;
                border: 1px solid #282830;
                border-radius: 6px;
            }
        """)
        mc_layout = QVBoxLayout(mini_console_frame)
        mc_layout.setContentsMargins(10, 8, 10, 10)
        mc_layout.setSpacing(6)
        
        mc_header = QHBoxLayout()
        mc_header.setSpacing(8)
        self.lbl_mc_title = QLabel("Konsol")
        self.lbl_mc_title.setStyleSheet("font-size: 13px; font-weight: bold; color: #C084FC; background: transparent; border: none;")
        mc_header.addWidget(self.lbl_mc_title)
        mc_header.addStretch()

        chk_style = "QCheckBox { font-size: 11px; color: #CBD5E1; background: transparent; spacing: 4px; }"
        self.mini_chk_info = QCheckBox("INFO")
        self.mini_chk_info.setChecked(True)
        self.mini_chk_info.setStyleSheet(chk_style)
        self.mini_chk_warn = QCheckBox("WARN")
        self.mini_chk_warn.setChecked(True)
        self.mini_chk_warn.setStyleSheet(chk_style)
        self.mini_chk_error = QCheckBox("ERROR")
        self.mini_chk_error.setChecked(True)
        self.mini_chk_error.setStyleSheet(chk_style)
        mc_header.addWidget(self.mini_chk_info)
        mc_header.addWidget(self.mini_chk_warn)
        mc_header.addWidget(self.mini_chk_error)
        
        self.btn_goto_console = QPushButton("Tam Konsol ➔")
        self.btn_goto_console.setCursor(Qt.PointingHandCursor)
        self.btn_goto_console.setStyleSheet("""
            QPushButton {
                background-color: rgba(139, 92, 246, 0.15);
                color: #C084FC;
                border: 1px solid rgba(139, 92, 246, 0.35);
                border-radius: 6px;
                padding: 3px 8px;
                font-family: 'Minecraft Five', 'Segoe UI';
                font-size: 11px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: rgba(139, 92, 246, 0.28);
                color: white;
            }
        """)
        def _on_goto_console(checked=False):
            self._shortcut_teleport_nav = True
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_teleport()
            except Exception:
                pass
            self.side_tabs.setCurrentRow(1)
            self._shortcut_teleport_nav = False
        self.btn_goto_console.clicked.connect(_on_goto_console)
        mc_header.addWidget(self.btn_goto_console)
        mc_layout.addLayout(mc_header)
        
        self.mini_console = QPlainTextEdit()
        self.mini_console.setReadOnly(True)
        self.mini_console.setMinimumSize(0, 0)
        self.mini_console.setMaximumBlockCount(2000)
        self.mini_console.setPlaceholderText("Sunucu logları burada canlı olarak akacaktır...")
        self.mini_console.setStyleSheet("""
            QPlainTextEdit {
                background-color: #0C0C0E;
                color: #E2E8F0;
                font-family: Consolas, monospace;
                font-size: 11px;
                border: 1px solid #242428;
                border-radius: 4px;
                padding: 6px;
            }
        """)
        mc_layout.addWidget(self.mini_console, 1)

        mc_cmd_layout = QHBoxLayout()
        mc_cmd_layout.setSpacing(6)
        self.mini_cmd_input = QLineEdit()
        self.mini_cmd_input.setMinimumWidth(0)
        self.mini_cmd_input.setPlaceholderText("Sunucuya komut gönder... (örn: op isminiz)")
        self.mini_cmd_input.setStyleSheet("""
            QLineEdit {
                background-color: #1A1A1E;
                color: #F8FAFC;
                border: 1px solid #282830;
                border-radius: 4px;
                padding: 6px 10px;
                font-size: 12px;
            }
            QLineEdit:focus {
                border: 1px solid #A855F7;
            }
        """)
        self.mini_cmd_input.returnPressed.connect(self.send_mini_command)
        mc_cmd_layout.addWidget(self.mini_cmd_input, 1)

        self.btn_mini_send = QPushButton("Gönder")
        self.btn_mini_send.setCursor(Qt.PointingHandCursor)
        self.btn_mini_send.setStyleSheet("""
            QPushButton {
                background-color: rgba(28, 28, 40, 0.9);
                color: #F8FAFC;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 6px;
                padding: 6px 14px;
                font-size: 12px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: rgba(139, 92, 246, 0.25);
                border: 1px solid #A855F7;
            }
        """)
        self.btn_mini_send.clicked.connect(lambda checked=False: self.send_mini_command())
        mc_cmd_layout.addWidget(self.btn_mini_send)
        mc_layout.addLayout(mc_cmd_layout)

        center_layout.addWidget(mini_console_frame, 1)
        
        kontrol_container = QFrame()
        kontrol_container.setObjectName("ServerControlPanel")
        kontrol_container.setFixedWidth(360)
        kontrol_container.setStyleSheet("""
            QFrame#ServerControlPanel {
                background-color: #1A1A1E;
                border: 1px solid #282830;
                border-radius: 8px;
            }
        """)
        layout_kontrol = QVBoxLayout(kontrol_container)
        layout_kontrol.setContentsMargins(16, 16, 16, 16)
        
        # RAM Ayarı
        ram_layout = QHBoxLayout()
        self.lbl_ram_gb = QLabel("Bellek (RAM) GB:")
        ram_layout.addWidget(self.lbl_ram_gb)
        self.ram_spinbox = QSpinBox()
        self.ram_spinbox.setRange(1, 16)
        self.ram_spinbox.setValue(4)
        ram_layout.addWidget(self.ram_spinbox)
        layout_kontrol.addLayout(ram_layout)
        
        self.lbl_server_status = QLabel("🔴 Durum: Kapalı")
        self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #CD5C5C; margin-top: 10px; margin-bottom: 10px;")
        self.lbl_server_status.setAlignment(Qt.AlignCenter)
        layout_kontrol.addWidget(self.lbl_server_status)
        
        # RAM/CPU Göstergesi
        self._resource_widget = QWidget()
        resource_layout = QVBoxLayout(self._resource_widget)
        resource_layout.setContentsMargins(0, 0, 0, 0)
        
        self.lbl_ram_usage = QLabel("RAM: 0 MB")
        self.lbl_ram_usage.setStyleSheet("color: #AAAAAA; font-size: 12px;")
        resource_layout.addWidget(self.lbl_ram_usage)
        self.progress_ram = QProgressBar()
        self.progress_ram.setRange(0, 100)
        self.progress_ram.setValue(0)
        self.progress_ram.setTextVisible(False)
        self.progress_ram.setFixedHeight(14)
        self.progress_ram.setStyleSheet("QProgressBar { border: 1px solid #282830; border-radius: 3px; background: #141416; } QProgressBar::chunk { background-color: #2E8B57; border-radius: 3px; }")
        resource_layout.addWidget(self.progress_ram)
        
        self.lbl_cpu_usage = QLabel("CPU: 0%")
        self.lbl_cpu_usage.setStyleSheet("color: #AAAAAA; font-size: 12px;")
        resource_layout.addWidget(self.lbl_cpu_usage)
        self.progress_cpu = QProgressBar()
        self.progress_cpu.setRange(0, 100)
        self.progress_cpu.setValue(0)
        self.progress_cpu.setTextVisible(False)
        self.progress_cpu.setFixedHeight(14)
        self.progress_cpu.setStyleSheet("QProgressBar { border: 1px solid #282830; border-radius: 3px; background: #141416; } QProgressBar::chunk { background-color: #DAA520; border-radius: 3px; }")
        resource_layout.addWidget(self.progress_cpu)
        
        self._resource_widget.setVisible(False)
        layout_kontrol.addWidget(self._resource_widget)
        
        # Resource monitor timer (2s interval)
        self._resource_timer = QTimer(self)
        self._resource_timer.setInterval(2000)
        self._resource_timer.timeout.connect(self._update_resource_usage)
        
        # Butonlar
        self.btn_start = QPushButton("Sunucuyu Başlat")
        self.btn_start.setStyleSheet("""
            QPushButton {
                background-color: #3C8527;
                color: #FFFFFF;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: bold;
                font-size: 13px;
                padding: 12px 14px;
                border: 1px solid #1E3F13;
                border-top: 1.5px solid #5EB836;
                border-bottom: 3.5px solid #1E3F13;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #46992E;
                border-top: 1.5px solid #6AC742;
            }
            QPushButton:pressed {
                background-color: #316E20;
                border-top: 3.5px solid #1E3F13;
                border-bottom: 1px solid #1E3F13;
                padding-top: 14px;
                padding-bottom: 10px;
            }
            QPushButton:disabled {
                background-color: #2A2A30;
                color: #666670;
                border: 1px solid #1F1F24;
                border-top: 1.5px solid #35353D;
                border-bottom: 3.5px solid #18181C;
            }
        """)
        self.btn_start.clicked.connect(self.start_server)
        layout_kontrol.addWidget(self.btn_start)
        
        self.btn_stop = QPushButton("Sunucuyu Durdur")
        self.btn_stop.setStyleSheet("""
            QPushButton {
                background-color: #C0392B;
                color: #FFFFFF;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: bold;
                font-size: 13px;
                padding: 12px 14px;
                border: 1px solid #78281F;
                border-top: 1.5px solid #E74C3C;
                border-bottom: 3.5px solid #78281F;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #D32F2F;
                border-top: 1.5px solid #EF5350;
            }
            QPushButton:pressed {
                background-color: #962D22;
                border-top: 3.5px solid #78281F;
                border-bottom: 1px solid #78281F;
                padding-top: 14px;
                padding-bottom: 10px;
            }
            QPushButton:disabled {
                background-color: #2A2A30;
                color: #666670;
                border: 1px solid #1F1F24;
                border-top: 1.5px solid #35353D;
                border-bottom: 3.5px solid #18181C;
            }
        """)
        self.btn_stop.clicked.connect(self.stop_server)
        self.btn_stop.setEnabled(False)
        layout_kontrol.addWidget(self.btn_stop)
        
        self.btn_new_server = QPushButton("Yeni Sunucu Oluştur")
        self.btn_new_server.setStyleSheet("""
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: bold;
                font-size: 12px;
                padding: 10px 14px;
                border: 1px solid #1D4ED8;
                border-top: 1.5px solid #3B82F6;
                border-bottom: 3.5px solid #1D4ED8;
                border-radius: 4px;
                margin-top: 14px;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
                border-top: 1.5px solid #60A5FA;
            }
            QPushButton:pressed {
                background-color: #1E40AF;
                border-top: 3.5px solid #172554;
                border-bottom: 1px solid #172554;
                padding-top: 12px;
                padding-bottom: 8px;
            }
        """)
        self.btn_new_server.clicked.connect(self.create_new_server)
        layout_kontrol.addWidget(self.btn_new_server)
        
        self.btn_change_software = QPushButton("Yazılım/Sürüm Değiştir")
        self.btn_change_software.setStyleSheet("""
            QPushButton {
                background-color: #D97706;
                color: #FFFFFF;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: bold;
                font-size: 12px;
                padding: 10px 14px;
                border: 1px solid #92400E;
                border-top: 1.5px solid #F59E0B;
                border-bottom: 3.5px solid #92400E;
                border-radius: 4px;
                margin-top: 6px;
            }
            QPushButton:hover {
                background-color: #B45309;
                border-top: 1.5px solid #FBBF24;
            }
            QPushButton:pressed {
                background-color: #78350F;
                border-top: 3.5px solid #451A03;
                border-bottom: 1px solid #451A03;
                padding-top: 12px;
                padding-bottom: 8px;
            }
        """)
        self.btn_change_software.clicked.connect(self.open_software_dialog)
        layout_kontrol.addWidget(self.btn_change_software)
        
        self.btn_open_folder = QPushButton("Sunucu Dosyalarını Aç (Mod/Plugin Yükle)")
        self.btn_open_folder.setStyleSheet("""
            QPushButton {
                background-color: #2A2A30;
                color: #E4E4E7;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: bold;
                font-size: 11px;
                padding: 10px 14px;
                border: 1px solid #18181C;
                border-top: 1.5px solid #3E3E48;
                border-bottom: 3.5px solid #18181C;
                border-radius: 4px;
                margin-top: 6px;
            }
            QPushButton:hover {
                background-color: #35353D;
                border-top: 1.5px solid #4C4C58;
            }
            QPushButton:pressed {
                background-color: #1F1F24;
                border-top: 3.5px solid #141416;
                border-bottom: 1px solid #141416;
                padding-top: 12px;
                padding-bottom: 8px;
            }
        """)
        self.btn_open_folder.clicked.connect(self.open_server_folder)
        layout_kontrol.addWidget(self.btn_open_folder)
        
        self.btn_import_profile = QPushButton("İstemci Profilini Sunucuya Aktar")
        self.btn_import_profile.setStyleSheet("""
            QPushButton {
                background-color: #7C3AED;
                color: #FFFFFF;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: bold;
                font-size: 11px;
                padding: 10px 14px;
                border: 1px solid #4C1D95;
                border-top: 1.5px solid #A78BFA;
                border-bottom: 3.5px solid #4C1D95;
                border-radius: 4px;
                margin-top: 6px;
            }
            QPushButton:hover {
                background-color: #6D28D9;
                border-top: 1.5px solid #C4B5FD;
            }
            QPushButton:pressed {
                background-color: #5B21B6;
                border-top: 3.5px solid #2E1065;
                border-bottom: 1px solid #2E1065;
                padding-top: 12px;
                padding-bottom: 8px;
            }
        """)
        self.btn_import_profile.clicked.connect(self.import_client_profile)
        layout_kontrol.addWidget(self.btn_import_profile)
        
        self.btn_delete_server = QPushButton("Sunucuyu Tamamen Sil")
        self.btn_delete_server.setStyleSheet("""
            QPushButton {
                background-color: #991B1B;
                color: #FFFFFF;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: bold;
                font-size: 11px;
                padding: 10px 14px;
                border: 1px solid #7F1D1D;
                border-top: 1.5px solid #DC2626;
                border-bottom: 3.5px solid #7F1D1D;
                border-radius: 4px;
                margin-top: 6px;
            }
            QPushButton:hover {
                background-color: #7F1D1D;
                border-top: 1.5px solid #EF4444;
            }
            QPushButton:pressed {
                background-color: #450A0A;
                border-top: 3.5px solid #350808;
                border-bottom: 1px solid #350808;
                padding-top: 12px;
                padding-bottom: 8px;
            }
        """)
        self.btn_delete_server.clicked.connect(lambda checked=False: self.delete_server())
        layout_kontrol.addWidget(self.btn_delete_server)
        
        layout_kontrol.addStretch()
        page_kontrol_layout.addWidget(center_dashboard, 1)
        page_kontrol_layout.addWidget(kontrol_container, 0)
        self.stacked_widget.addWidget(page_kontrol)
        
    def _build_console_page(self):
        # 2. Sayfa: Konsol
        page_konsol = QWidget()
        layout_konsol = QVBoxLayout(page_konsol)
        
        filter_layout = QHBoxLayout()
        self.chk_info = QCheckBox("INFO")
        self.chk_info.setChecked(True)
        self.chk_warn = QCheckBox("WARN")
        self.chk_warn.setChecked(True)
        self.chk_error = QCheckBox("ERROR")
        self.chk_error.setChecked(True)
        filter_layout.addWidget(self.chk_info)
        filter_layout.addWidget(self.chk_warn)
        filter_layout.addWidget(self.chk_error)
        filter_layout.addStretch()
        layout_konsol.addLayout(filter_layout)

        self._log_history = []
        self.chk_info.toggled.connect(lambda val: self._on_filter_toggled("info", val))
        self.chk_warn.toggled.connect(lambda val: self._on_filter_toggled("warn", val))
        self.chk_error.toggled.connect(lambda val: self._on_filter_toggled("error", val))
        self.mini_chk_info.toggled.connect(lambda val: self._on_filter_toggled("info", val))
        self.mini_chk_warn.toggled.connect(lambda val: self._on_filter_toggled("warn", val))
        self.mini_chk_error.toggled.connect(lambda val: self._on_filter_toggled("error", val))
        
        self.console_output = QPlainTextEdit()
        self.console_output.setReadOnly(True)
        self.console_output.setMaximumBlockCount(5000)
        self.console_output.setStyleSheet("background-color: #0C0C0E; color: #D4D4D4; font-family: Consolas, monospace; border: 1px solid #282830; border-radius: 4px; padding: 8px;")
        layout_konsol.addWidget(self.console_output)
        
        cmd_layout = QHBoxLayout()
        self.cmd_input = QLineEdit()
        self.cmd_input.setPlaceholderText("Sunucuya komut gönder... (örn: op isminiz)")
        self.cmd_input.setStyleSheet("background-color: #1A1A1E; color: #E4E4E7; border: 1px solid #282830; border-radius: 4px; padding: 6px 10px; font-family: Consolas, monospace;")
        self.cmd_input.returnPressed.connect(self.send_command)
        cmd_layout.addWidget(self.cmd_input)
        
        self.btn_send = QPushButton("Gönder")
        self.btn_send.setStyleSheet("""
            QPushButton {
                background-color: #2A2A30;
                color: #FFFFFF;
                font-family: 'Minecraft Five', 'Segoe UI', sans-serif;
                font-weight: bold;
                padding: 6px 16px;
                border: 1px solid #18181C;
                border-top: 1.5px solid #3E3E48;
                border-bottom: 3px solid #18181C;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #35353D;
                border-top: 1.5px solid #4C4C58;
            }
            QPushButton:pressed {
                background-color: #1F1F24;
                border-top: 3px solid #141416;
                border-bottom: 1px solid #141416;
                padding-top: 8px;
                padding-bottom: 4px;
            }
        """)
        self.btn_send.clicked.connect(lambda checked=False: self.send_command())
        cmd_layout.addWidget(self.btn_send)
        layout_konsol.addLayout(cmd_layout)
        
        self.stacked_widget.addWidget(page_konsol)
        
    def _build_settings_page(self):
        # 3. Sayfa: Ayarlar
        page_ayarlar = QWidget()
        layout_ayarlar = QVBoxLayout(page_ayarlar)
        
        form_ayarlar = QFormLayout()
        
        self.spin_max_players = QSpinBox()
        self.spin_max_players.setRange(1, 1000)
        self.spin_max_players.setValue(20)
        self.lbl_prop_max_players = QLabel("Maksimum Oyuncu:")
        form_ayarlar.addRow(self.lbl_prop_max_players, self.spin_max_players)
        
        self.spin_view_distance = QSpinBox()
        self.spin_view_distance.setRange(2, 32)
        self.spin_view_distance.setValue(10)
        self.lbl_prop_view_dist = QLabel("Görüş Mesafesi:")
        form_ayarlar.addRow(self.lbl_prop_view_dist, self.spin_view_distance)
        
        self.combo_difficulty = QComboBox()
        self.combo_difficulty.addItems(["peaceful", "easy", "normal", "hard"])
        self.combo_difficulty.setCurrentText("easy")
        self.lbl_prop_difficulty = QLabel("Zorluk:")
        form_ayarlar.addRow(self.lbl_prop_difficulty, self.combo_difficulty)


        self.line_seed = QLineEdit()
        self.line_seed.setPlaceholderText("Rastgele (Boş bırakın)")
        self.lbl_prop_seed = QLabel("Dünya Seed'i:")
        form_ayarlar.addRow(self.lbl_prop_seed, self.line_seed)

        self.line_level_name = QLineEdit()
        self.line_level_name.setText("world")
        self.line_level_name.setPlaceholderText("world")
        self.lbl_prop_level_name = QLabel("Dünya (Klasör) Adı:")
        form_ayarlar.addRow(self.lbl_prop_level_name, self.line_level_name)

        self.combo_gamemode = QComboBox()
        self.combo_gamemode.addItems(["survival", "creative", "adventure", "spectator"])
        self.combo_gamemode.setCurrentText("survival")
        self.lbl_prop_gamemode = QLabel("Oyun Modu:")
        form_ayarlar.addRow(self.lbl_prop_gamemode, self.combo_gamemode)

        self.line_motd = QLineEdit()
        self.line_motd.setText("A Minecraft Server")
        self.line_motd.setPlaceholderText("Sunucu açıklaması...")
        self.lbl_prop_motd = QLabel("MOTD (Açıklama):")
        form_ayarlar.addRow(self.lbl_prop_motd, self.line_motd)

        self.spin_spawn_protection = QSpinBox()
        self.spin_spawn_protection.setRange(0, 256)
        self.spin_spawn_protection.setValue(16)
        self.lbl_prop_spawn_prot = QLabel("Spawn Koruma Yarıçapı:")
        form_ayarlar.addRow(self.lbl_prop_spawn_prot, self.spin_spawn_protection)

        self.spin_sim_distance = QSpinBox()
        self.spin_sim_distance.setRange(2, 32)
        self.spin_sim_distance.setValue(10)
        self.lbl_prop_sim_dist = QLabel("Simülasyon Mesafesi:")
        form_ayarlar.addRow(self.lbl_prop_sim_dist, self.spin_sim_distance)
        
        self.chk_crack = QCheckBox("Aktif (online-mode=false)")
        self.lbl_prop_crack = QLabel("Crackli Giriş:")
        form_ayarlar.addRow(self.lbl_prop_crack, self.chk_crack)
        
        self.chk_pvp = QCheckBox("Aktif")
        self.chk_pvp.setChecked(True)
        self.lbl_prop_pvp = QLabel("PVP:")
        form_ayarlar.addRow(self.lbl_prop_pvp, self.chk_pvp)
        
        layout_ayarlar.addLayout(form_ayarlar)
        
        self.btn_save_settings = QPushButton("Ayarları Kaydet")
        self.btn_save_settings.clicked.connect(self.save_server_properties)
        layout_ayarlar.addWidget(self.btn_save_settings)
        layout_ayarlar.addStretch()
        
        self.stacked_widget.addWidget(page_ayarlar)
        
    def _build_players_page(self):
        # 4. Sayfa: Oyuncular
        page_oyuncular = QWidget()
        layout_oyuncular = QVBoxLayout(page_oyuncular)
        
        self.lbl_online_count = QLabel("Online: 0")
        self.lbl_online_count.setStyleSheet("font-size: 18px; font-weight: bold; color: #C084FC; margin-bottom: 10px;")
        layout_oyuncular.addWidget(self.lbl_online_count)
        
        self.player_list = QListWidget()
        layout_oyuncular.addWidget(self.player_list)
        
        player_buttons_layout = QHBoxLayout()
        self.btn_op = QPushButton("OP Ver/Al")
        self.btn_op.setStyleSheet("background-color: #DAA520; color: white; padding: 8px; font-weight: bold; border-radius: 5px;")
        self.btn_op.clicked.connect(lambda checked=False: self.toggle_op_player())
        self.btn_msg = QPushButton("Mesaj Gönder")
        self.btn_msg.setStyleSheet("background-color: #4682B4; color: white; padding: 8px; font-weight: bold; border-radius: 5px;")
        self.btn_msg.clicked.connect(lambda checked=False: self.send_message_to_player())
        self.btn_kick = QPushButton("Oyundan At")
        self.btn_kick.setStyleSheet("background-color: #CD5C5C; color: white; padding: 8px; font-weight: bold; border-radius: 5px;")
        self.btn_kick.clicked.connect(lambda checked=False: self.execute_player_command("kick"))
        self.btn_ban = QPushButton("Uzaklaştır (Ban)")
        self.btn_ban.setStyleSheet("background-color: #B22222; color: white; padding: 8px; font-weight: bold; border-radius: 5px;")
        self.btn_ban.clicked.connect(lambda checked=False: self.execute_player_command("ban"))
        
        player_buttons_layout.addWidget(self.btn_op)
        player_buttons_layout.addWidget(self.btn_msg)
        player_buttons_layout.addWidget(self.btn_kick)
        player_buttons_layout.addWidget(self.btn_ban)
        
        layout_oyuncular.addLayout(player_buttons_layout)
        self.stacked_widget.addWidget(page_oyuncular)
        
    def _build_backups_page(self):
        # 5. Sayfa: Yedekler
        page_yedekler = QWidget()
        layout_yedekler = QVBoxLayout(page_yedekler)
        
        self.lbl_yedek_title = QLabel("Sunucu Yedekleri")
        self.lbl_yedek_title.setStyleSheet("font-size: 20px; font-weight: 800; color: #F8FAFC;")
        layout_yedekler.addWidget(self.lbl_yedek_title)
        
        self.lbl_yedek_info = QLabel("Sunucu klasörünüzdeki world, plugins, mods, config ve ayar dosyalarını yedekler.")
        self.lbl_yedek_info.setStyleSheet("color: #AAAAAA;")
        self.lbl_yedek_info.setWordWrap(True)
        layout_yedekler.addWidget(self.lbl_yedek_info)
        
        self.backup_list = QListWidget()
        layout_yedekler.addWidget(self.backup_list)
        
        self.chk_delete_local = QCheckBox("Yedek Drive'a yüklendikten sonra bilgisayarımdaki kopyayı sil")
        self.chk_delete_local.setChecked(False)
        self.chk_delete_local.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout_yedekler.addWidget(self.chk_delete_local)
        
        yedek_btn_layout = QHBoxLayout()
        self.btn_take_backup = QPushButton("Yeni Yedek Al")
        self.btn_take_backup.setStyleSheet("background-color: #2E8B57; color: white; padding: 10px; font-weight: bold; border-radius: 5px;")
        self.btn_take_backup.clicked.connect(self.take_backup)
        
        self.btn_restore_backup = QPushButton("Geri Yükle")
        self.btn_restore_backup.setStyleSheet("background-color: #DAA520; color: white; padding: 10px; font-weight: bold; border-radius: 5px;")
        self.btn_restore_backup.clicked.connect(self.restore_backup)
        
        yedek_btn_layout.addWidget(self.btn_take_backup)
        yedek_btn_layout.addWidget(self.btn_restore_backup)
        layout_yedekler.addLayout(yedek_btn_layout)
        
        self.stacked_widget.addWidget(page_yedekler)
        
    def _build_mods_page(self):
        # 6. Sayfa: Modlar/Eklentiler
        page_modlar = QWidget()
        layout_modlar = QVBoxLayout(page_modlar)
        
        self.lbl_mod_title = QLabel("Modrinth'den Mod/Eklenti İndir")
        self.lbl_mod_title.setStyleSheet("font-size: 20px; font-weight: 800; color: #F8FAFC;")
        layout_modlar.addWidget(self.lbl_mod_title)
        
        search_layout = QHBoxLayout()
        self.mod_search_input = QLineEdit()
        self.mod_search_input.setPlaceholderText("Mod veya Eklenti ara...")
        self.mod_search_input.returnPressed.connect(self.search_modrinth)
        
        self.mod_type_combo = QComboBox()
        self.mod_type_combo.addItems(["Mod", "Plugin"])
        
        self.btn_search_mod = QPushButton("Ara")
        self.btn_search_mod.clicked.connect(self.search_modrinth)
        
        search_layout.addWidget(self.mod_search_input)
        search_layout.addWidget(self.mod_type_combo)
        search_layout.addWidget(self.btn_search_mod)
        layout_modlar.addLayout(search_layout)
        
        self.mod_result_list = QListWidget()
        layout_modlar.addWidget(self.mod_result_list)
        
        self.lbl_mod_status = QLabel("")
        self.lbl_mod_status.setStyleSheet("color: #AAAAAA;")
        layout_modlar.addWidget(self.lbl_mod_status)
        
        self.btn_download_mod = QPushButton("İndir ve Kur")
        self.btn_download_mod.setStyleSheet("background-color: #4682B4; color: white; padding: 10px; font-weight: bold; border-radius: 5px;")
        self.btn_download_mod.clicked.connect(self.download_modrinth_project)
        layout_modlar.addWidget(self.btn_download_mod)

        self.btn_join_pack = QPushButton("Arkadaşlar için paket oluştur")
        self.btn_join_pack.setToolTip("Sunucunun modlarını ve adresini, arkadaşlarının kurabileceği bir .mrpack dosyasına koyar.")
        self.btn_join_pack.clicked.connect(self.create_join_pack)
        layout_modlar.addWidget(self.btn_join_pack)
        
        self.stacked_widget.addWidget(page_modlar)
