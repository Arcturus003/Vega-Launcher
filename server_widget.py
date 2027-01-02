import os
import time
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QPushButton, QButtonGroup, QStackedWidget, QMessageBox,
                               QApplication, QFrame, QProgressDialog, QSizePolicy)
from PySide6.QtCore import QEvent, Qt, QFileSystemWatcher, QTimer, Signal
from PySide6.QtGui import QGuiApplication
import playit_agent
from profile_store import INSTALLING_MARKER, ProfileAndConfigStore, delete_folder
from server_instance import (
    ServerInstance,
)
from sound_manager import ui_sound
from server_console_parser import ServerConsoleParser
from server_process_coordinator import ServerProcessCoordinator
from server_console import ServerConsoleMixin
from server_lifecycle import ServerLifecycleMixin
from server_net import UpnpWorkerThread, get_local_ip
from server_pages import (ServerPagesMixin, _btn_neutral_qss, _btn_cyan_outline_qss,
                          _btn_amber_hover_qss, _btn_danger_hover_qss, _filter_pill_qss, _input_qss)
from server_content import ServerContentMixin, BackupThread, RestoreThread, get_base_dir
from runtime_provisioner import RuntimeProvisioner
from ui_components import park_thread, wait_for_backup_on_exit
from i18n import tx, is_en


class SavingDialog(QProgressDialog):
    """Only a click on its button may cancel: Esc would hide it while the save goes on, and later kill the server; so would Alt+F4."""

    def event(self, event):
        if event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress) and event.key() == Qt.Key_Escape:
            event.accept()
            return True
        return super().event(event)

    def closeEvent(self, event):
        event.ignore()


class ServerTabBar(QFrame):
    """44px horizontal segmented tab bar replacing the legacy vertical side_tabs QListWidget."""

    currentRowChanged = Signal(int)

    def __init__(self, labels, parent=None):
        super().__init__(parent)
        self.setObjectName("ServerTabBar")
        self.setFixedHeight(44)
        self._accent = "#5C9DEB"
        self._current = -1
        self._buttons = []
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        self.setStyleSheet("""
            QFrame#ServerTabBar {
                background-color: #0D0E18;
                border: 1px solid rgba(255, 255, 255, 0.06);
                border-radius: 12px;
            }
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        for idx, text in enumerate(labels):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setFixedHeight(34)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.clicked.connect(lambda checked=False, i=idx: self.setCurrentRow(i))
            self._group.addButton(btn, idx)
            self._buttons.append(btn)
            layout.addWidget(btn, 1)

        self._apply_button_styles()

    def _apply_button_styles(self):
        qss = f"""
            QPushButton {{
                background-color: transparent;
                color: #94A3B8;
                border: none;
                border-radius: 8px;
                padding: 0 10px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: #111322;
                color: #F1F5F9;
            }}
            QPushButton:checked {{
                background-color: #171A2B;
                color: #F1F5F9;
                border-bottom: 2px solid {self._accent};
            }}
        """
        for btn in self._buttons:
            btn.setStyleSheet(qss)

    def set_accent(self, accent_hex: str):
        self._accent = accent_hex or "#5C9DEB"
        self._apply_button_styles()

    def count(self) -> int:
        return len(self._buttons)

    def currentRow(self) -> int:
        return self._current

    def setCurrentRow(self, idx: int):
        if idx < 0 or idx >= len(self._buttons):
            return
        self._buttons[idx].setChecked(True)
        if idx != self._current:
            self._current = idx
            self.currentRowChanged.emit(idx)

    def setTabText(self, idx: int, text: str):
        if 0 <= idx < len(self._buttons):
            self._buttons[idx].setText(text)


class ServerWidget(ServerPagesMixin, ServerConsoleMixin, ServerLifecycleMixin, ServerContentMixin, QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.server_thread = None
        self._api_threads = []
        self._active_accent = "#5C9DEB"
        self._active_upnp_mapping = None
        self._upnp_busy = False
        self._open_door_ok_for = None  # server folder whose owner agreed to an open port without a whitelist
        self._cached_local_ip = None
        self._server_is_online = False
        self._pending_restart = False
        self._mod_type_for = None
        self._supports_tps_cmd = False
        self._last_tps_value = None
        self._overload_events = []
        self._pending_silent_tps_until = 0.0
        import i18n
        self.lang = i18n.current()  # threads started before set_language() must still speak the UI language
        self.console_parser = ServerConsoleParser()
        self.process_coordinator = ServerProcessCoordinator(parser=self.console_parser)
        self.servers_dir = os.path.join(get_base_dir(), "servers")
        os.makedirs(self.servers_dir, exist_ok=True)
        self.profiles_dir = os.path.join(get_base_dir(), "profiles")
        os.makedirs(self.profiles_dir, exist_ok=True)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(20, 20, 20, 20)
        main_layout.setSpacing(12)

        # --- Üst 40px Araç Çubuğu: Durum Noktalı Sunucu Seçici + Kur/İçe Aktar | Sağda Güç Grubu ---
        top_bar = QWidget()
        top_bar.setFixedHeight(40)
        top_bar.setStyleSheet("background: transparent;")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(8)

        self._selector_wrap = QFrame()
        self._selector_wrap.setObjectName("ServerSelectorWrap")
        self._selector_wrap.setFixedHeight(40)
        self._apply_selector_wrap_style()
        sel_layout = QHBoxLayout(self._selector_wrap)
        sel_layout.setContentsMargins(12, 0, 10, 0)
        sel_layout.setSpacing(8)

        self.status_dot = QLabel()
        self.status_dot.setFixedSize(8, 8)
        self.status_dot.setStyleSheet("background-color: #64748B; border-radius: 4px; border: none;")
        sel_layout.addWidget(self.status_dot)

        self.server_selector = QComboBox()
        self.server_selector.setMinimumWidth(150)
        self.server_selector.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.server_selector.setStyleSheet("""
            QComboBox {
                background-color: transparent;
                color: #F1F5F9;
                border: none;
                padding: 0 22px 0 0;
                font-family: 'Segoe UI', sans-serif;
                font-size: 14px;
                font-weight: 800;
            }
            QComboBox:disabled {
                color: #94A3B8;
            }
            QComboBox::drop-down {
                border: none;
                width: 20px;
            }
            QComboBox QAbstractItemView {
                background-color: #111322;
                color: #F1F5F9;
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 8px;
                selection-background-color: #171A2B;
                selection-color: #F1F5F9;
                padding: 4px;
                outline: none;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                font-weight: 600;
            }
        """)
        self.server_selector.currentTextChanged.connect(self.on_server_selected)
        sel_layout.addWidget(self.server_selector)

        self.lbl_server_badge = QLabel("")
        self.lbl_server_badge.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px; color: #CBD5E1; "
            "background-color: #111322; border: 1px solid rgba(255, 255, 255, 0.07); "
            "border-radius: 6px; padding: 2px 8px;"
        )
        self.lbl_server_badge.setVisible(False)
        sel_layout.addWidget(self.lbl_server_badge)

        top_layout.addWidget(self._selector_wrap)

        self.btn_new_server = QPushButton("+ Kur")
        self.btn_new_server.setCursor(Qt.PointingHandCursor)
        self.btn_new_server.setFixedHeight(36)
        self.btn_new_server.setToolTip("Yeni Sunucu Oluştur")
        self.btn_new_server.setStyleSheet(_btn_neutral_qss(height=36, padding="0 14px", font_size=13))
        self.btn_new_server.clicked.connect(self.create_new_server)
        top_layout.addWidget(self.btn_new_server)

        self.btn_import_profile = QPushButton("İçe aktar")
        self.btn_import_profile.setCursor(Qt.PointingHandCursor)
        self.btn_import_profile.setFixedHeight(36)
        self.btn_import_profile.setToolTip("İstemci Profilini Sunucuya Aktar")
        self.btn_import_profile.setStyleSheet(_btn_neutral_qss(height=36, padding="0 14px", font_size=13))
        self.btn_import_profile.clicked.connect(self.import_client_profile)
        top_layout.addWidget(self.btn_import_profile)

        top_layout.addStretch(1)

        # Sağ: Güç Grubu (Başlat: siyan outline #22D3EE | Yeniden Başlat: amber hover | Durdur: nötr, hover'da kırmızı)
        self.btn_start = QPushButton("Başlat")
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.setFixedHeight(36)
        self.btn_start.setStyleSheet(_btn_cyan_outline_qss(height=36, padding="0 16px", font_size=13))
        self.btn_start.clicked.connect(lambda checked=False: self.start_server())
        top_layout.addWidget(self.btn_start)

        self.btn_restart = QPushButton(tx("Restart", "Yeniden Başlat", self.lang))
        self.btn_restart.setCursor(Qt.PointingHandCursor)
        self.btn_restart.setFixedHeight(36)
        self.btn_restart.setStyleSheet(_btn_amber_hover_qss(height=36, padding="0 14px", font_size=13))
        self.btn_restart.clicked.connect(lambda checked=False: self.restart_server())
        self.btn_restart.setEnabled(False)
        top_layout.addWidget(self.btn_restart)

        self.btn_stop = QPushButton("Durdur")
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setFixedHeight(36)
        self.btn_stop.setStyleSheet(_btn_danger_hover_qss(height=36, padding="0 16px", font_size=13))
        self.btn_stop.clicked.connect(lambda checked=False: self.stop_server())
        self.btn_stop.setEnabled(False)
        top_layout.addWidget(self.btn_stop)

        main_layout.addWidget(top_bar)

        # --- 44px Segmented Sekme Çubuğu (6 sekme) ---
        tabs = [
            "Kontrol Paneli",
            "Konsol",
            "Ayarlar",
            "Oyuncular",
            "Yedekler",
            "Modlar / Eklentiler",
        ]
        self.tab_bar = ServerTabBar(tabs, self)
        main_layout.addWidget(self.tab_bar)

        # --- İçerik Alanı (QStackedWidget) ---
        self.stacked_widget = QStackedWidget()
        main_layout.addWidget(self.stacked_widget, 1)

        self._build_control_page()
        self._build_console_page()
        self._build_settings_page()
        self._build_players_page()
        self._build_backups_page()
        self._build_mods_page()

        # Canlı dosya sistemi izleyicisi (sekme değiştirmeden anlık güncelleme)
        self._fs_watcher = QFileSystemWatcher(self)
        self._fs_watcher.directoryChanged.connect(self._on_fs_changed)
        self._fs_watcher.fileChanged.connect(self._on_fs_changed)
        self._fs_timer = QTimer(self)
        self._fs_timer.setSingleShot(True)
        self._fs_timer.setInterval(250)
        self._fs_timer.timeout.connect(self._refresh_after_fs_change)

        self.server_dir = ""

        # Sekme değişimi bağlaması
        def _on_tab_change(idx):
            if getattr(self, "_shortcut_teleport_nav", False):
                self._shortcut_teleport_nav = False
            else:
                ui_sound("book_flip")
            self.stacked_widget.setCurrentIndex(idx)
            self.update_dashboard_cards()

        self.tab_bar.setCurrentRow(0)
        self.tab_bar.currentRowChanged.connect(_on_tab_change)

        self.refresh_server_list()
        self._sync_status_ui()
        self._sync_upnp_ui()
        self._close_leftover_upnp_port()
        self._update_tps_card()
        self._update_filter_counts()

        app = QApplication.instance()
        if app:
            app.aboutToQuit.connect(self.cleanup)

    def _apply_selector_wrap_style(self):
        accent = getattr(self, "_active_accent", "#5C9DEB")
        self._selector_wrap.setStyleSheet(f"""
            QFrame#ServerSelectorWrap {{
                background-color: #171A2B;
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 10px;
            }}
            QFrame#ServerSelectorWrap:hover {{
                border: 1px solid {accent};
            }}
        """)

    def _sync_status_ui(self):
        """Normalize status badge text, metric color, top status dot, and compact Stop label."""
        lang = getattr(self, "lang", "tr")
        if hasattr(self, "lbl_server_status"):
            raw = self.lbl_server_status.text()
            if "Başlatılıyor" in raw or "Starting" in raw:
                text = tx("Starting...", "Başlatılıyor...", lang)
                dot_color, text_color = "#F59E0B", "#FBBF24"
                sub = tx("Booting server process", "Sunucu süreci açılıyor", lang)
            elif "Kapatılıyor" in raw or "Stopping" in raw:
                text = tx("Stopping...", "Kapatılıyor...", lang)
                dot_color, text_color = "#F59E0B", "#FBBF24"
                sub = tx("Saving world data", "Dünya verileri kaydediliyor", lang)
            elif ("Açık" in raw or "Online" in raw) and ("Kapalı" not in raw and "Offline" not in raw):
                text = tx("Online", "Açık", lang)
                dot_color, text_color = "#10B981", "#34D399"
                sub = tx("Server is running", "Sunucu çalışıyor", lang)
            else:
                text = tx("Offline", "Kapalı", lang)
                dot_color, text_color = "#64748B", "#94A3B8"
                sub = tx("Server is stopped", "Sunucu beklemede", lang)

            if self.lbl_server_status.text() != text:
                self.lbl_server_status.setText(text)
            self.lbl_server_status.setStyleSheet(
                f"font-family: 'Segoe UI', sans-serif; font-size: 18px; font-weight: 800; "
                f"color: {text_color}; background: transparent; border: none; margin: 0; padding: 0;"
            )
            if hasattr(self, "lbl_card_status_sub"):
                self.lbl_card_status_sub.setText(sub)
            if hasattr(self, "status_dot"):
                self.status_dot.setStyleSheet(
                    f"background-color: {dot_color}; border-radius: 4px; border: none;"
                )

        if hasattr(self, "btn_stop"):
            stop_txt = self.btn_stop.text()
            if stop_txt in ("Sunucuyu Durdur", "Stop Server"):
                self.btn_stop.setText(tx("Stop", "Durdur", lang))

        if hasattr(self, "lbl_ram_idle_sub") and hasattr(self, "_resource_widget"):
            self.lbl_ram_idle_sub.setVisible(not self._resource_widget.isVisible())

    def _get_local_ip_cached(self) -> str:
        if not self._cached_local_ip:
            self._cached_local_ip = get_local_ip()
        return self._cached_local_ip

    def _sync_upnp_ui(self):
        if not hasattr(self, "lbl_external_address"):
            return
        lang = getattr(self, "lang", "tr")
        mapping = getattr(self, "_active_upnp_mapping", None)
        if mapping is not None:
            self.lbl_external_address.setText(mapping.external_address)
            self.lbl_external_address.setStyleSheet(
                "font-family: Consolas, monospace; font-size: 12px; color: #34D399; "
                "background-color: #0D0E18; border: 1px solid rgba(52, 211, 153, 0.30); "
                "border-radius: 8px; padding: 7px 10px;"
            )
            if hasattr(self, "btn_copy_ext_addr"):
                self.btn_copy_ext_addr.setVisible(True)
                self.btn_copy_ext_addr.setText(tx("Copy", "Kopyala", lang))
            if hasattr(self, "btn_upnp_toggle"):
                self.btn_upnp_toggle.setText(tx("Close", "Kapat", lang))
                self.btn_upnp_toggle.setStyleSheet(_btn_danger_hover_qss(height=32, padding="0 10px", font_size=12))
        else:
            if not getattr(self, "_upnp_busy", False):
                self.lbl_external_address.setText(tx("Port forwarding off", "Port yönlendirme kapalı", lang))
            self.lbl_external_address.setStyleSheet(
                "font-family: Consolas, monospace; font-size: 12px; color: #8391A7; "
                "background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.06); "
                "border-radius: 8px; padding: 7px 10px;"
            )
            if hasattr(self, "btn_copy_ext_addr"):
                self.btn_copy_ext_addr.setVisible(False)
            if hasattr(self, "btn_upnp_toggle"):
                self.btn_upnp_toggle.setText(tx("Open port (UPnP)", "Port aç (UPnP)", lang))
                self.btn_upnp_toggle.setStyleSheet(
                    _btn_neutral_qss(accent=getattr(self, "_active_accent", "#5C9DEB"), height=32, padding="0 10px", font_size=12)
                )

    def _do_start_server(self):
        super()._do_start_server()
        self._sync_status_ui()

    def stop_server(self):
        super().stop_server()
        self._sync_status_ui()

    def on_server_stopped(self):
        super().on_server_stopped()
        self._sync_status_ui()

    def is_running(self) -> bool:
        th = getattr(self, "server_thread", None)
        if not th:
            return False
        proc = getattr(th, "process", None)
        return bool(
            th.isRunning()
            or getattr(th, "is_running", False)
            or (proc and hasattr(proc, "poll") and proc.poll() is None)
        )

    def apply_accent(self):
        try:
            import theme_manager
            t = theme_manager.THEME
            accent = t.get("primary_light", "#5C9DEB")
            self._active_accent = accent

            if hasattr(self, "tab_bar"):
                self.tab_bar.set_accent(accent)
            if hasattr(self, "_selector_wrap"):
                self._apply_selector_wrap_style()
            if hasattr(self, "progress_ram"):
                self.progress_ram.setStyleSheet(
                    f"QProgressBar {{ border: none; border-radius: 2px; background: #171A2B; }}"
                    f"QProgressBar::chunk {{ background-color: {accent}; border-radius: 2px; }}"
                )
            for attr in ("lbl_cmd_prompt", "lbl_mini_prompt"):
                lbl = getattr(self, attr, None)
                if lbl is not None:
                    lbl.setStyleSheet(
                        f"font-family: Consolas, monospace; font-size: 13px; font-weight: 700; "
                        f"color: {accent}; background: transparent; border: none;"
                    )
            for btn_attr, h, pad, fs in (
                ("btn_new_server", 36, "0 14px", 13),
                ("btn_import_profile", 36, "0 14px", 13),
                ("btn_copy_addr", 32, "0 12px", 12),
                ("btn_copy_ext_addr", 32, "0 10px", 12),
                ("btn_change_software", 32, "0 10px", 12),
                ("btn_open_folder", 32, "0 10px", 12),
                ("btn_goto_console", 28, "0 10px", 12),
                ("btn_autoscroll", 28, "0 10px", 12),
                ("btn_mini_send", 34, "0 14px", 12),
                ("btn_send", 36, "0 16px", 13),
                ("btn_msg", 36, "0 14px", 13),
                ("btn_whitelist", 36, "0 14px", 13),
                ("btn_search_mod", 36, "0 14px", 13),
                ("btn_open_mods_folder", 36, "0 14px", 13),
                ("btn_choose_icon", 34, "0 12px", 13),
                ("btn_remove_icon", 34, "0 12px", 13),
            ):
                btn = getattr(self, btn_attr, None)
                if btn is not None:
                    btn.setStyleSheet(_btn_neutral_qss(accent=accent, height=h, padding=pad, font_size=fs))
            if hasattr(self, "btn_filter_all"):
                self.btn_filter_all.setStyleSheet(_filter_pill_qss("#F1F5F9", accent))
            if hasattr(self, "console_search_input"):
                self.console_search_input.setStyleSheet(_input_qss(accent=accent, mono=False, height=28))
            self._sync_upnp_ui()
        except Exception:
            pass

    def set_language(self, lang="tr"):
        self.lang = lang
        en = is_en(lang)
        if self.server_thread:
            self.server_thread.lang = lang

        tab_texts = (
            ["Dashboard", "Console", "Settings", "Players", "Backups", "Mods / Plugins"]
            if en else
            ["Kontrol Paneli", "Konsol", "Ayarlar", "Oyuncular", "Yedekler", "Modlar / Eklentiler"]
        )
        for i, txt in enumerate(tab_texts):
            self.tab_bar.setTabText(i, txt)

        self.lbl_card_status_hdr.setText(tx("STATUS", "DURUM", lang))
        self.lbl_card_mem_hdr.setText(tx("MEMORY", "BELLEK", lang))
        self.lbl_ram_idle_sub.setText(tx("Allocated RAM", "Ayrılan bellek", lang))
        if hasattr(self, "lbl_card_tps_hdr"):
            self.lbl_card_tps_hdr.setText("TPS")
        self.lbl_conn_title.setText(tx("Connection", "Bağlantı", lang))
        self.lbl_card_sw_hdr.setText(tx("Software & World", "Yazılım & Dünya", lang))
        self.lbl_card_addr_hdr.setText(tx("Local network", "Yerel ağ", lang))
        self.lbl_card_address_sub.setText(tx("Copy", "Kopyala", lang))
        if hasattr(self, "lbl_ext_addr_hdr"):
            self.lbl_ext_addr_hdr.setText(tx("External address", "Dış adres", lang))
        self._sync_upnp_ui()
        if hasattr(self, "lbl_dash_players_title"):
            self.lbl_dash_players_title.setText(tx("Online players", "Çevrimiçi oyuncular", lang))
            self.btn_dash_all_players.setText(tx("All", "Tümü", lang))
            self.lbl_dash_players_empty.setText(tx("No players online.", "Şu an çevrimiçi oyuncu yok.", lang))
        self.lbl_card_pl_hdr.setText(tx("PLAYERS", "OYUNCULAR", lang))
        self.lbl_card_players_sub.setText(tx("Go to Players ➔", "Oyunculara git ➔", lang))
        self.lbl_card_cnt_hdr.setText(tx("MODS & BACKUPS", "MOD & YEDEK", lang))
        self.lbl_card_content_sub.setText(tx("Mods & Backups ➔", "Modlar & Yedekler ➔", lang))
        self.lbl_join_pack_hint.setText(
            tx("Mod list and address are shared in a single file.", "Mod listesi ve adres tek dosyada paylaşılır.", lang)
        )

        self.lbl_mc_title.setText(tx("Console", "Konsol", lang))
        self.btn_goto_console.setText(tx("Full Console ➔", "Tam Konsol ➔", lang))
        self.mini_console.setPlaceholderText(tx("Live server logs will stream here...", "Sunucu logları burada canlı olarak akacaktır...", lang))
        self.mini_cmd_input.setPlaceholderText(tx("Send command to server... (e.g. op yourname)", "Sunucuya komut gönder... (örn: op isminiz)", lang))
        self.btn_mini_send.setText(tx("Send", "Gönder", lang))
        if hasattr(self, "console_search_input"):
            self.console_search_input.setPlaceholderText(tx("Search logs…", "Günlükte ara…", lang))
        if hasattr(self, "btn_autoscroll"):
            self.btn_autoscroll.setText(
                tx("Scroll: on", "Kaydır: açık", lang)
                if getattr(self, "_autoscroll_enabled", True)
                else tx("Scroll: off", "Kaydır: kapalı", lang)
            )
        self._update_filter_counts()
        self._update_tps_card()

        self.lbl_ram_gb.setText(tx("Memory (RAM) GB:", "Bellek (RAM) GB:", lang))
        is_running = bool(self.server_thread and getattr(self.server_thread, "is_running", False))
        cur_status = self.lbl_server_status.text()
        if "Başlatılıyor" in cur_status or "Starting" in cur_status:
            self.lbl_server_status.setText(tx("Starting...", "Başlatılıyor...", lang))
        elif "Kapatılıyor" in cur_status or "Stopping" in cur_status:
            self.lbl_server_status.setText(tx("Stopping...", "Kapatılıyor...", lang))
        elif is_running:
            self.lbl_server_status.setText(tx("Online", "Açık", lang))
        else:
            self.lbl_server_status.setText(tx("Offline", "Kapalı", lang))
        self._sync_status_ui()

        self.btn_start.setText(tx("Start", "Başlat", lang))
        self.btn_restart.setText(tx("Restart", "Yeniden Başlat", lang))
        if self.btn_stop.text() in ("Kapatmaya Zorla", "Force Stop"):
            self.btn_stop.setText(tx("Force Stop", "Kapatmaya Zorla", lang))
        elif self.btn_stop.text() in ("Kapatılıyor...", "Stopping..."):
            self.btn_stop.setText(tx("Stopping...", "Kapatılıyor...", lang))
        else:
            self.btn_stop.setText(tx("Stop", "Durdur", lang))
        self.btn_new_server.setText(tx("+ Create", "+ Kur", lang))
        self.btn_new_server.setToolTip(tx("Create New Server", "Yeni Sunucu Oluştur", lang))
        self.btn_import_profile.setText(tx("Import", "İçe aktar", lang))
        self.btn_import_profile.setToolTip(tx("Export Client Profile to Server", "İstemci Profilini Sunucuya Aktar", lang))
        self.btn_change_software.setText(tx("Change Software", "Yazılım Değiştir", lang))
        self.btn_change_software.setToolTip(tx("Change Software/Version", "Yazılım/Sürüm Değiştir", lang))
        self.btn_open_folder.setText(tx("Open Folder", "Klasörü Aç", lang))
        self.btn_open_folder.setToolTip(tx("Open Server Folder (Mods/Plugins)", "Sunucu Dosyalarını Aç (Mod/Plugin Yükle)", lang))
        self.btn_delete_server.setText(tx("Delete Server", "Sunucuyu Sil", lang))
        self.btn_delete_server.setToolTip(tx("Delete Server Permanently", "Sunucuyu Tamamen Sil", lang))

        self.cmd_input.setPlaceholderText(tx("Send command to server... (e.g. op yourname)", "Sunucuya komut gönder... (örn: op isminiz)", lang))
        self.btn_send.setText(tx("Send", "Gönder", lang))

        if hasattr(self, "lbl_settings_title"):
            self.lbl_settings_title.setText(tx("Server Settings", "Sunucu Ayarları", lang))
        if hasattr(self, "lbl_prop_max_players"):
            self.lbl_prop_max_players.setText(tx("Max Players:", "Maksimum Oyuncu:", lang))
            self.lbl_prop_view_dist.setText(tx("View Distance:", "Görüş Mesafesi:", lang))
            self.lbl_prop_difficulty.setText(tx("Difficulty:", "Zorluk:", lang))
            self.lbl_prop_seed.setText(tx("World Seed:", "Dünya Seed'i:", lang))
            self.line_seed.setPlaceholderText(tx("Random (Leave empty)", "Rastgele (Boş bırakın)", lang))
            self.lbl_prop_level_name.setText(tx("World (Folder) Name:", "Dünya (Klasör) Adı:", lang))
            self.lbl_prop_gamemode.setText(tx("Gamemode:", "Oyun Modu:", lang))
            self.lbl_list_title.setText(tx("How it looks in Minecraft's server list", "Minecraft sunucu listesindeki görünüm", lang))
            self.lbl_prop_icon.setText(tx("Server Icon:", "Sunucu Simgesi:", lang))
            self.btn_choose_icon.setText(tx("Choose Image...", "Resim Seç...", lang))
            self.btn_remove_icon.setText(tx("Remove", "Kaldır", lang))
            self.lbl_prop_motd.setText(tx("Description (MOTD):", "Açıklama (MOTD):", lang))
            self.lbl_prop_motd2.setText(tx("Description, 2nd Line:", "Açıklama, 2. Satır:", lang))
            self.line_motd2.setPlaceholderText(tx("Can be left empty", "Boş bırakılabilir", lang))
            for action in self._motd_palette_actions:
                action.setToolTip(tx("Colour and style", "Renk ve biçim", lang))
            self.refresh_list_preview()
            self.line_motd.setPlaceholderText(tx("Server description...", "Sunucu açıklaması...", lang))
            self.lbl_prop_spawn_prot.setText(tx("Spawn Protection Radius:", "Spawn Koruma Yarıçapı:", lang))
            self.lbl_prop_sim_dist.setText(tx("Simulation Distance:", "Simülasyon Mesafesi:", lang))
            self.lbl_prop_crack.setText(tx("Cracked Login:", "Crackli Giriş:", lang))
            self.chk_crack.setText(tx("Enabled (online-mode=false)", "Aktif (online-mode=false)", lang))
            self.lbl_prop_pvp.setText("PVP:")
            self.chk_pvp.setText(tx("Enabled", "Aktif", lang))
        self.btn_save_settings.setText(tx("Save Settings", "Ayarları Kaydet", lang))

        self.btn_op.setText(tx("Toggle OP", "OP Ver/Al", lang))
        self.btn_msg.setText(tx("Send Message", "Mesaj Gönder", lang))
        self.btn_kick.setText(tx("Kick Player", "Oyundan At", lang))
        self.btn_ban.setText(tx("Ban Player", "Uzaklaştır (Ban)", lang))
        self.btn_whitelist.setText(tx("Whitelist", "Beyaz Liste", lang))

        self.lbl_yedek_title.setText(tx("Server Backups", "Sunucu Yedekleri", lang))
        self.lbl_yedek_info.setText(
            tx("Backs up world, plugins, mods, config, kubejs and properties in your server folder.", "Sunucu klasörünüzdeki world, plugins, mods, config, kubejs ve ayar dosyalarını yedekler.", lang)
        )
        self.chk_delete_local.setText(
            tx("Delete local copy after uploading backup to Google Drive", "Yedek Drive'a yüklendikten sonra bilgisayarımdaki kopyayı sil", lang)
        )
        self.btn_take_backup.setText(tx("Take New Backup", "Yeni Yedek Al", lang))
        self.btn_restore_backup.setText(tx("Restore Backup", "Geri Yükle", lang))
        self.btn_delete_backup.setText(tx("Delete Backup", "Yedeği Sil", lang))
        for hint in ("_player_empty_hint", "_backup_empty_hint", "_mod_empty_hint", "_installed_mod_empty_hint"):
            if hasattr(self, hint):
                getattr(self, hint).refresh()

        self.lbl_mod_title.setText(tx("Download Mod/Plugin from Modrinth", "Modrinth'den Mod/Eklenti İndir", lang))
        self.mod_search_input.setPlaceholderText(tx("Search Mod or Plugin...", "Mod veya Eklenti ara...", lang))
        self.btn_search_mod.setText(tx("Search", "Ara", lang))
        self.btn_download_mod.setText(tx("Download & Install", "İndir ve Kur", lang))
        self.lbl_installed_mods_title.setText(tx("Installed Mods / Plugins", "Yüklü Modlar / Eklentiler", lang))
        self.refresh_installed_mods_list()  # re-adds the count and "(disabled)" in the new language
        self.btn_open_mods_folder.setText(tx("Open Folder", "Klasörü Aç", lang))
        self.btn_remove_installed_mod.setText(tx("Remove", "Kaldır", lang))
        self.btn_join_pack.setText(tx("Create pack for friends", "Arkadaşlar için paket oluştur", lang))
        self.btn_join_pack.setToolTip(tx("Puts the server's mods and address into a .mrpack your friends can install.",
                                         "Sunucunun modlarını ve adresini, arkadaşlarının kurabileceği bir .mrpack dosyasına koyar.", lang))
        self.refresh_player_list()
        self.update_dashboard_cards()

    def _save_and_stop_for_exit(self):
        """App close: stop like the Stop button does. The stop watchdog ends a server that saved but hangs;
        one that still has not saved after 150 s is ended only if the user says so."""
        thread = self.server_thread
        if not getattr(self, "_user_stopped", False):  # else a stop is already under way: keep its state
            self._user_stopped = True
            self._world_saved_since_stop = False
            self._stop_requested_at = time.monotonic()
        self._start_stop_watchdog(timeout_ms=10000)
        dlg = SavingDialog(tx("Saving the world and stopping the server...", "Dünya kaydediliyor ve sunucu durduruluyor..."),
                           None, 0, 0)
        dlg.setWindowTitle("Vega Launcher")
        dlg.setWindowFlags(Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint)  # no X: closing it must not cut the save short
        dlg.setMinimumWidth(400)
        dlg.show()
        offer_force_at = time.monotonic() + 150
        while (thread.is_running or thread.isRunning()) and not dlg.wasCanceled():
            if offer_force_at and time.monotonic() >= offer_force_at:
                offer_force_at = None
                dlg.setLabelText(tx("The server is still saving its world. If you force it to stop, unsaved changes are lost.",
                                    "Sunucu hâlâ dünyasını kaydediyor. Kapatmaya zorlarsan kaydedilmemiş değişiklikler kaybolur."))
                dlg.setCancelButtonText(tx("Force Stop", "Kapatmaya Zorla"))
            thread.stop_server()  # sent once (stdin closes after it); repeated for a server that was still starting
            QApplication.processEvents()
            time.sleep(0.05)
        self._stop_watchdog_timer.stop()
        if thread.is_running:
            self.force_kill_server()
        dlg.hide()

    def _finish_backup_for_exit(self):
        """App close: let a running zip finish (or let the user give it up); the upload after it is not waited for."""
        thread = next((t for t in self._api_threads if isinstance(t, BackupThread) and t.isRunning()), None)
        if thread is None or not getattr(self, "_archiving_dir", None):
            return
        thread.zip_only = True
        wait_for_backup_on_exit(lambda: self._archiving_dir and thread.isRunning(), thread.cancel)

    def cleanup(self):
        self._pending_restart = False
        self._finish_backup_for_exit()  # before the server stops: that would spoil a live backup
        if hasattr(self, '_stop_watchdog_timer') and self._stop_watchdog_timer.isActive():
            self._stop_watchdog_timer.stop()
        if self.server_thread and (self.server_thread.isRunning() or getattr(self.server_thread, 'is_running', False)):
            self._save_and_stop_for_exit()
        else:
            self.force_kill_server()
        if hasattr(self, '_fs_watcher'):
            self._fs_timer.stop()
            paths = self._fs_watcher.directories() + self._fs_watcher.files()
            if paths:
                self._fs_watcher.removePaths(paths)
        if hasattr(self, '_resource_timer') and self._resource_timer.isActive():
            self._resource_timer.stop()
        if hasattr(self, '_tps_timer') and self._tps_timer.isActive():
            self._tps_timer.stop()
        # A port still being opened would stay open in the router: wait for its answer, then close it
        give_up_at = time.monotonic() + 15
        while any(isinstance(t, UpnpWorkerThread) and t.isRunning() for t in self._api_threads) and time.monotonic() < give_up_at:
            time.sleep(0.05)
        QApplication.processEvents()  # delivers the worker's result
        self.cleanup_upnp_mapping()
        if hasattr(self, '_api_threads'):
            for th in list(self._api_threads):
                try:
                    if th.isRunning():
                        if hasattr(th, 'cancel'):
                            th.cancel()
                        th.quit()
                        # a restore cut short would leave the server without part of its world
                        if not th.wait(120000 if isinstance(th, RestoreThread) else 1000):
                            park_thread(th)
                except Exception:
                    pass
            self._api_threads.clear()

    def delete_server(self):
        if self.server_dir and os.path.exists(self.server_dir):
            if self._backup_in_progress():
                return
            if self.server_thread and self.server_thread.is_running:
                QMessageBox.warning(
                    self,
                    tx("Warning", "Uyarı"),
                    tx("Cannot delete server while it is running.", "Sunucu çalışırken silinemez.")
                )
                return
            real_target = os.path.normcase(os.path.realpath(self.server_dir))
            real_base = os.path.normcase(os.path.realpath(self.servers_dir)) + os.sep
            if not real_target.startswith(real_base):
                QMessageBox.warning(
                    self,
                    tx("Security Warning", "Güvenlik Uyarısı"),
                    tx("Server folder could not be deleted because it is outside the allowed directory.", "Sunucu klasörü izin verilen dizin dışında olduğu için silinemedi.")
                )
                return
            reply = QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("This action cannot be undone. The server, world, and all backups will be permanently deleted. Do you want to continue?", "Bu işlem geri alınamaz. Sunucu, dünya ve tüm yedekler tamamen silinecek. Devam etmek istiyor musunuz?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                watched = self._fs_watcher.directories() + self._fs_watcher.files()
                if watched:
                    self._fs_watcher.removePaths(watched)  # our own open handles would block the rename
                if not delete_folder(real_target):
                    self._sync_fs_watcher()
                    QMessageBox.critical(
                        self,
                        tx("Error", "Hata"),
                        tx(
                            "The server was not deleted and nothing was lost: one of its files is in use (a backup may still be uploading, "
                            "or another program has it open). Try again in a moment.",
                            "Sunucu silinmedi, hiçbir şey kaybolmadı: dosyalarından biri kullanımda (bir yedek hâlâ yükleniyor "
                            "veya başka bir program dosyayı açık tutuyor olabilir). Biraz sonra tekrar deneyin.",
                        ),
                    )
                    return
                ui_sound("break")
                self._open_door_ok_for = None
                try:
                    playit_agent.forget_consent(self._playit_folder(), self.server_dir)
                except OSError as e:
                    self.log(tx(f"[WARNING] The Playit permission of the deleted server could not be removed: {e}",
                                f"[UYARI] Silinen sunucunun Playit izni kaldırılamadı: {e}"))
                self.refresh_server_list()

    def _get_config_path(self):
        for target in (self.window(), self.parent()):
            if target and hasattr(target, "config_file") and getattr(target, "config_file"):
                return target.config_file
        appdata_cfg = os.path.join(os.environ.get("APPDATA", ""), ".vega_launcher", "launcher_config.json")
        if os.path.exists(appdata_cfg):
            return appdata_cfg
        return os.path.join(get_base_dir(), "launcher_config.json")

    def _get_profile_store(self) -> ProfileAndConfigStore:
        return ProfileAndConfigStore(
            config_file=self._get_config_path(),
            profiles_dir=getattr(self, "profiles_dir", None),
        )

    def _get_server_instance(self) -> ServerInstance:
        return ServerInstance(getattr(self, "server_dir", ""))

    def _load_last_server(self):
        for target in (self.window(), self.parent()):
            if target and hasattr(target, "settings") and isinstance(target.settings, dict):
                val = target.settings.get("last_server", "")
                if val:
                    return val
        return self._get_profile_store().get_setting("last_server", "") or ""

    def _save_last_server(self, server_name):
        for target in (self.window(), self.parent()):
            if target and hasattr(target, "settings") and isinstance(target.settings, dict):
                target.settings["last_server"] = server_name or ""
                if hasattr(target, "save_config"):
                    try:
                        target.save_config()
                        return
                    except Exception:
                        pass
        try:
            self._get_profile_store().update_setting("last_server", server_name or "")
        except (OSError, ValueError):
            pass  # unreadable config: skip remembering the server rather than overwrite it

    def refresh_server_list(self, preferred_name=None):
        last_selected = preferred_name or self._load_last_server()
        self.server_selector.blockSignals(True)
        self.server_selector.clear()
        if os.path.exists(self.servers_dir):
            for folder in os.listdir(self.servers_dir):
                full = os.path.join(self.servers_dir, folder)
                if os.path.isdir(full) and not os.path.exists(os.path.join(full, INSTALLING_MARKER)):  # leftover of a delete
                    self.server_selector.addItem(folder)
        self.server_selector.blockSignals(False)
        if self.server_selector.count() > 0:
            target_idx = -1
            if last_selected:
                target_idx = self.server_selector.findText(last_selected)
            if target_idx >= 0:
                self.server_selector.setCurrentIndex(target_idx)
                self.on_server_selected(self.server_selector.itemText(target_idx))
            else:
                self.server_selector.setCurrentIndex(0)
                self.on_server_selected(self.server_selector.currentText())
        else:
            self.server_dir = ""
            self.btn_start.setEnabled(False)
            self.btn_delete_server.setEnabled(False)
            self._sync_fs_watcher()
            self.load_server_properties()
            self.refresh_backup_list()
            self.refresh_installed_mods_list()
            self.refresh_player_list()
            self.update_dashboard_cards()
            self._save_last_server("")

    def on_server_selected(self, text):
        if text:
            self.server_dir = os.path.join(self.servers_dir, text)
            self._detected_tunnel_addr = None
            self.btn_start.setEnabled(True)
            self.btn_delete_server.setEnabled(True)
            self._sync_fs_watcher()
            self.log(tx(f"[INFO] Active server profile: {text}", f"[BİLGİ] Aktif sunucu profili: {text}"))
            self.load_server_properties()
            self.refresh_backup_list()
            self.refresh_installed_mods_list()
            self.refresh_player_list()
            self.update_dashboard_cards()
            self._save_last_server(text)
        else:
            self._save_last_server("")

    def _sync_fs_watcher(self):
        if not hasattr(self, '_fs_watcher'):
            return
        old_paths = self._fs_watcher.directories() + self._fs_watcher.files()
        if old_paths:
            self._fs_watcher.removePaths(old_paths)
        if not self.server_dir or not os.path.exists(self.server_dir):
            return
        candidates = [
            self.server_dir,
            os.path.join(self.server_dir, "mods"),
            os.path.join(self.server_dir, "plugins"),
            os.path.join(self.server_dir, "backups"),
            os.path.join(self.server_dir, "libraries"),
            os.path.join(self.server_dir, "server.properties"),
        ]
        valid_paths = [p for p in candidates if os.path.exists(p)]
        if valid_paths:
            self._fs_watcher.addPaths(valid_paths)

    def _on_fs_changed(self, path=""):
        """Copying 300 mods reports over 100 changes: refresh for all of them together, at most every 250 ms."""
        if not self._fs_timer.isActive():
            self._fs_timer.start()

    def _refresh_after_fs_change(self):
        self._sync_fs_watcher()
        self.refresh_backup_list()
        self.refresh_installed_mods_list()
        self.update_dashboard_cards()

    def copy_server_address(self):
        if not hasattr(self, 'lbl_card_address'):
            return
        addr = self.lbl_card_address.text().strip()
        if addr:
            cb = QGuiApplication.clipboard()
            if cb is not None:
                cb.setText(addr)
            self.lbl_card_address_sub.setText(tx("Copied!", "Kopyalandı!", getattr(self, "lang", "tr")))
            QTimer.singleShot(
                2000,
                lambda: self.lbl_card_address_sub.setText(tx("Copy", "Kopyala", getattr(self, "lang", "tr")))
                if hasattr(self, 'lbl_card_address_sub') else None,
            )

    def copy_external_address(self):
        mapping = getattr(self, "_active_upnp_mapping", None)
        if not mapping:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(mapping.external_address)
        if hasattr(self, "btn_copy_ext_addr"):
            self.btn_copy_ext_addr.setText(tx("Copied!", "Kopyalandı!", getattr(self, "lang", "tr")))
            QTimer.singleShot(
                2000,
                lambda: self.btn_copy_ext_addr.setText(tx("Copy", "Kopyala", getattr(self, "lang", "tr")))
                if hasattr(self, "btn_copy_ext_addr") else None,
            )

    def update_dashboard_cards(self):
        if not hasattr(self, 'lbl_card_software'):
            return
        lang = getattr(self, "lang", "tr")
        if hasattr(self, "lbl_ram_alloc") and hasattr(self, "ram_spinbox"):
            self.lbl_ram_alloc.setText(f"{self.ram_spinbox.value()} GB")

        local_ip = self._get_local_ip_cached()
        if not self.server_dir or not os.path.exists(self.server_dir):
            self.lbl_card_software.setText(tx("No Server Selected", "Sunucu Seçilmedi", lang))
            self.lbl_card_software_sub.setText(tx("Create a new server", "Yeni sunucu oluşturun", lang))
            self.lbl_card_address.setText(f"{local_ip}:25565")
            self.lbl_card_players.setText(tx("0 / 20 Online", "0 / 20 Çevrimiçi", lang))
            self.lbl_card_content.setText(tx("0 Mods • 0 Backups", "0 Mod • 0 Yedek", lang))
            if hasattr(self, "lbl_server_badge"):
                self.lbl_server_badge.setVisible(False)
            return

        inst = self._get_server_instance()

        # 1. Software & World
        sw_name = tx("Not Installed", "Kurulmadı", lang)
        badge_text = ""
        engine = RuntimeProvisioner.active_server_engine(self.server_dir)
        if engine:
            sw_name = badge_text = {"neoforge": "NeoForge"}.get(engine.loader, engine.loader.capitalize())
        elif os.path.exists(os.path.join(self.server_dir, "libraries", "net", "neoforged")):
            sw_name = "NeoForge"
            badge_text = "NeoForge"
        elif os.path.exists(os.path.join(self.server_dir, "libraries", "net", "minecraftforge")):
            sw_name = "Forge"
            badge_text = "Forge"
        elif os.path.exists(os.path.join(self.server_dir, "fabric-server-launch.jar")) or os.path.exists(os.path.join(self.server_dir, ".fabric")):
            sw_name = "Fabric"
            badge_text = "Fabric"
        elif inst.has_launch_artifact():
            sw_name = tx("Installed (Jar/Engine)", "Kurulu (Jar/Motor)", lang)
            badge_text = "Jar"
        if self._mod_type_for != (self.server_dir, badge_text):  # another server or engine; the user's own pick stays otherwise
            self._mod_type_for = (self.server_dir, badge_text)
            self.mod_type_combo.setCurrentText("Plugin" if badge_text in ("Purpur", "Paper", "Spigot") else "Mod")
        world_name = self.line_level_name.text().strip() or "world"
        diff_name = self.combo_difficulty.currentText()
        self.lbl_card_software.setText(sw_name)
        self.lbl_card_software_sub.setText(f"{world_name} • {diff_name} ➔")
        if hasattr(self, "lbl_server_badge"):
            self.lbl_server_badge.setText(badge_text)
            self.lbl_server_badge.setVisible(bool(badge_text))

        # 2. Local LAN Address / Port (or detected tunnel)
        port = inst.read_properties().server_port
        tunnel = getattr(self, '_detected_tunnel_addr', None)
        self.lbl_card_address.setText(tunnel if tunnel else f"{local_ip}:{port}")

        # 3. Players
        online_cnt = len(getattr(self, 'online_players', set()))
        max_cnt = self.spin_max_players.value()
        self.lbl_card_players.setText(f"{online_cnt} / {max_cnt} {tx('Online', 'Çevrimiçi', lang)}")

        # 4. Mods & Backups
        mod_cnt, bkp_cnt = inst.count_content_and_backups()
        self.lbl_card_content.setText(
            f"{mod_cnt} {tx('Mods', 'Mod', lang)} • {bkp_cnt} {tx('Backups', 'Yedek', lang)}"
        )
