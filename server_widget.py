import os
import shutil
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QListWidget, QStackedWidget, QListWidgetItem, QMessageBox,
                               QApplication, QFrame)
from PySide6.QtCore import Qt, QFileSystemWatcher, QTimer
from profile_store import ProfileAndConfigStore
from server_instance import (
    ServerInstance,
    ServerProperties,
)
from sound_manager import SoundManager
from server_console_parser import ServerConsoleParser
from server_process_coordinator import ServerProcessCoordinator
from server_console import ServerConsoleMixin
from server_lifecycle import ServerLifecycleMixin
from server_pages import ServerPagesMixin
from server_content import (ServerContentMixin, BackupThread, RestoreThread, ProfileSelectDialog,
                            get_base_dir, detect_server_loader_and_version)








class ServerWidget(ServerPagesMixin, ServerConsoleMixin, ServerLifecycleMixin, ServerContentMixin, QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.server_thread = None
        self._api_threads = []
        self.console_parser = ServerConsoleParser()
        self.process_coordinator = ServerProcessCoordinator(parser=self.console_parser)
        self.servers_dir = os.path.join(get_base_dir(), "servers")
        os.makedirs(self.servers_dir, exist_ok=True)
        self.profiles_dir = os.path.join(get_base_dir(), "profiles")
        os.makedirs(self.profiles_dir, exist_ok=True)
        
        # Eski masaüstü sunucusunu (varsa) yeni dizine taşı
        old_desktop_dir = os.path.join(os.path.expanduser("~"), "Desktop", "MinecraftServer")
        if os.path.exists(old_desktop_dir) and not os.path.exists(os.path.join(self.servers_dir, "AnaSunucu")):
            try:
                shutil.move(old_desktop_dir, os.path.join(self.servers_dir, "AnaSunucu"))
            except Exception: pass
            
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(15, 15, 15, 15)
        main_layout.setSpacing(14)
        
        # Sol Panel (Başlık + Sunucu Seçici + Sekmeler)
        left_panel = QFrame()
        left_panel.setFixedWidth(280)
        left_panel.setStyleSheet("""
            QFrame#ServerLeftPanel {
                background-color: rgba(20, 20, 25, 0.95);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 12px;
            }
        """)
        left_panel.setObjectName("ServerLeftPanel")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(14, 16, 14, 16)
        left_layout.setSpacing(10)
        
        self.lang = "tr"
        self.lbl_srv_title = QLabel("Sunucu Profilleri")
        self.lbl_srv_title.setStyleSheet("font-size: 20px; font-weight: 800; color: #F8FAFC; background: transparent; border: none;")
        left_layout.addWidget(self.lbl_srv_title)
        
        self.lbl_srv_info = QLabel("Farklı sunucular oluşturun ve istediğiniz zaman aralarında geçiş yapın.")
        self.lbl_srv_info.setWordWrap(True)
        self.lbl_srv_info.setStyleSheet("color: #94A3B8; font-size: 12px; margin-bottom: 4px; background: transparent; border: none;")
        left_layout.addWidget(self.lbl_srv_info)
        
        # Kırmızı Kısım: Sunucu Seçici
        server_sel_box = QVBoxLayout()
        server_sel_box.setSpacing(6)
        self.lbl_srv_sel = QLabel("Sunucu Seç:")
        self.lbl_srv_sel.setStyleSheet("font-size: 13px; font-weight: bold; color: #94A3B8; margin-left: 4px; background: transparent; border: none;")
        self.server_selector = QComboBox()
        self.server_selector.setStyleSheet("""
            QComboBox {
                background-color: rgba(22, 22, 32, 0.95);
                color: #F8FAFC;
                padding: 10px 14px;
                border-radius: 8px;
                font-size: 13px;
                font-weight: bold;
                border: 1px solid rgba(139, 92, 246, 0.35);
            }
            QComboBox:hover {
                border: 1px solid #A855F7;
            }
            QComboBox::drop-down {
                border: none;
                padding-right: 8px;
            }
        """)
        self.server_selector.currentTextChanged.connect(self.on_server_selected)
        server_sel_box.addWidget(self.lbl_srv_sel)
        server_sel_box.addWidget(self.server_selector)
        left_layout.addLayout(server_sel_box)
        
        # Yeşil Kısım: Sol Menü (QListWidget - En soldaki menüyle birebir aynı 18px bold font)
        self.side_tabs = QListWidget()
        self.side_tabs.setFocusPolicy(Qt.NoFocus)
        self.side_tabs.setObjectName("ServerSideTabs")
        tabs = [
            "Kontrol Paneli",
            "Konsol",
            "Ayarlar",
            "Oyuncular",
            "Yedekler",
            "Modlar/Eklentiler"
        ]
        from PySide6.QtCore import QSize
        for t in tabs:
            item = QListWidgetItem(t)
            item.setSizeHint(QSize(100, 50))
            self.side_tabs.addItem(item)
            
        left_layout.addWidget(self.side_tabs, 1)
        main_layout.addWidget(left_panel)
        
        # Sağ İçerik (Mavi Kısım: QStackedWidget)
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

        self.server_dir = ""

        # Sekme değişimi bağlaması
        def _on_tab_change(idx):
            if getattr(self, "_shortcut_teleport_nav", False):
                self._shortcut_teleport_nav = False
            else:
                try:
                    from sound_manager import SoundManager
                    SoundManager.get_instance().play_book_flip()
                except Exception:
                    pass
            self.stacked_widget.setCurrentIndex(idx)
            self.update_dashboard_cards()

        self.side_tabs.setCurrentRow(0)
        self.side_tabs.currentRowChanged.connect(_on_tab_change)
        
        self.refresh_server_list()
        
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app:
            app.aboutToQuit.connect(self.cleanup)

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

    def set_theme(self, theme_key: str):
        self._active_theme = theme_key
        try:
            import theme_manager
            t = theme_manager.get_theme(theme_key)
            glow = t["glow"]
            if hasattr(self, "side_tabs"):
                self.side_tabs.style().unpolish(self.side_tabs)
                self.side_tabs.style().polish(self.side_tabs)
                self.side_tabs.update()
            if hasattr(self, "summary_cards"):
                for card in self.summary_cards:
                    card.style().unpolish(card)
                    card.style().polish(card)
                    card.update()
            if hasattr(self, "summary_card_subs"):
                for lbl in self.summary_card_subs:
                    lbl.setStyleSheet(f"font-size: 11px; color: {glow}; background: transparent; border: none;")
        except Exception:
            pass

    def set_language(self, lang="tr"):
        self.lang = lang
        en = lang == "en"
        if self.server_thread:
            self.server_thread.lang = lang
        self.lbl_srv_title.setText("Server Profiles" if en else "Sunucu Profilleri")
        self.lbl_srv_info.setText(
            "Create different servers and switch between them anytime."
            if en else
            "Farklı sunucular oluşturun ve istediğiniz zaman aralarında geçiş yapın."
        )
        self.lbl_srv_sel.setText("Select Server:" if en else "Sunucu Seç:")
        tab_texts = (
            ["Dashboard", "Console", "Settings", "Players", "Backups", "Mods/Plugins"]
            if en else
            ["Kontrol Paneli", "Konsol", "Ayarlar", "Oyuncular", "Yedekler", "Modlar/Eklentiler"]
        )
        for i, txt in enumerate(tab_texts):
            if i < self.side_tabs.count():
                self.side_tabs.item(i).setText(txt)

        self.lbl_card_sw_hdr.setText("SOFTWARE & WORLD" if en else "YAZILIM & DÜNYA")
        self.lbl_card_addr_hdr.setText("SERVER ADDRESS" if en else "BAĞLANTI ADRESİ")
        self.lbl_card_address_sub.setText("Copy" if en else "Kopyala")
        self.lbl_card_pl_hdr.setText("PLAYERS" if en else "OYUNCULAR")
        self.lbl_card_players_sub.setText("Go to Players ➔" if en else "Oyunculara git ➔")
        self.lbl_card_cnt_hdr.setText("MODS & BACKUPS" if en else "MOD & YEDEK")
        self.lbl_card_content_sub.setText("Mods & Backups ➔" if en else "Modlar & Yedekler ➔")

        self.lbl_mc_title.setText("Console" if en else "Konsol")
        self.btn_goto_console.setText("Full Console ➔" if en else "Tam Konsol ➔")
        self.mini_console.setPlaceholderText("Live server logs will stream here..." if en else "Sunucu logları burada canlı olarak akacaktır...")
        self.mini_cmd_input.setPlaceholderText("Send command to server... (e.g. op yourname)" if en else "Sunucuya komut gönder... (örn: op isminiz)")
        self.btn_mini_send.setText("Send" if en else "Gönder")

        self.lbl_ram_gb.setText("Memory (RAM) GB:" if en else "Bellek (RAM) GB:")
        is_running = bool(self.server_thread and getattr(self.server_thread, "is_running", False))
        cur_status = self.lbl_server_status.text()
        if "Başlatılıyor" in cur_status or "Starting" in cur_status:
            self.lbl_server_status.setText("🟡 Status: Starting..." if en else "🟡 Durum: Başlatılıyor...")
        elif is_running:
            self.lbl_server_status.setText("🟢 Status: Online" if en else "🟢 Durum: Açık")
        else:
            self.lbl_server_status.setText("🔴 Status: Offline" if en else "🔴 Durum: Kapalı")

        self.btn_start.setText("Start Server" if en else "Sunucuyu Başlat")
        if self.btn_stop.text() in ("Kapatmaya Zorla", "Force Stop"):
            self.btn_stop.setText("Force Stop" if en else "Kapatmaya Zorla")
        else:
            self.btn_stop.setText("Stop Server" if en else "Sunucuyu Durdur")
        self.btn_new_server.setText("Create New Server" if en else "Yeni Sunucu Oluştur")
        self.btn_change_software.setText("Change Software/Version" if en else "Yazılım/Sürüm Değiştir")
        self.btn_open_folder.setText("Open Server Folder (Mods/Plugins)" if en else "Sunucu Dosyalarını Aç (Mod/Plugin Yükle)")
        self.btn_import_profile.setText("Export Client Profile to Server" if en else "İstemci Profilini Sunucuya Aktar")
        self.btn_delete_server.setText("Delete Server Permanently" if en else "Sunucuyu Tamamen Sil")

        self.cmd_input.setPlaceholderText("Send command to server... (e.g. op yourname)" if en else "Sunucuya komut gönder... (örn: op isminiz)")
        self.btn_send.setText("Send" if en else "Gönder")

        if hasattr(self, "lbl_prop_max_players"):
            self.lbl_prop_max_players.setText("Max Players:" if en else "Maksimum Oyuncu:")
            self.lbl_prop_view_dist.setText("View Distance:" if en else "Görüş Mesafesi:")
            self.lbl_prop_difficulty.setText("Difficulty:" if en else "Zorluk:")
            self.lbl_prop_seed.setText("World Seed:" if en else "Dünya Seed'i:")
            self.line_seed.setPlaceholderText("Random (Leave empty)" if en else "Rastgele (Boş bırakın)")
            self.lbl_prop_level_name.setText("World (Folder) Name:" if en else "Dünya (Klasör) Adı:")
            self.lbl_prop_gamemode.setText("Gamemode:" if en else "Oyun Modu:")
            self.lbl_prop_motd.setText("MOTD (Description):" if en else "MOTD (Açıklama):")
            self.line_motd.setPlaceholderText("Server description..." if en else "Sunucu açıklaması...")
            self.lbl_prop_spawn_prot.setText("Spawn Protection Radius:" if en else "Spawn Koruma Yarıçapı:")
            self.lbl_prop_sim_dist.setText("Simulation Distance:" if en else "Simülasyon Mesafesi:")
            self.lbl_prop_crack.setText("Cracked Login:" if en else "Crackli Giriş:")
            self.chk_crack.setText("Enabled (online-mode=false)" if en else "Aktif (online-mode=false)")
            self.lbl_prop_pvp.setText("PVP:")
            self.chk_pvp.setText("Enabled" if en else "Aktif")
        self.btn_save_settings.setText("Save Settings" if en else "Ayarları Kaydet")

        self.btn_op.setText("Toggle OP" if en else "OP Ver/Al")
        self.btn_msg.setText("Send Message" if en else "Mesaj Gönder")
        self.btn_kick.setText("Kick Player" if en else "Oyundan At")
        self.btn_ban.setText("Ban Player" if en else "Uzaklaştır (Ban)")

        self.lbl_yedek_title.setText("Server Backups" if en else "Sunucu Yedekleri")
        self.lbl_yedek_info.setText(
            "Backs up world, plugins, mods, config and properties in your server folder."
            if en else
            "Sunucu klasörünüzdeki world, plugins, mods, config ve ayar dosyalarını yedekler."
        )
        self.chk_delete_local.setText(
            "Delete local copy after uploading backup to Google Drive"
            if en else
            "Yedek Drive'a yüklendikten sonra bilgisayarımdaki kopyayı sil"
        )
        self.btn_take_backup.setText("Take New Backup" if en else "Yeni Yedek Al")
        self.btn_restore_backup.setText("Restore Backup" if en else "Geri Yükle")

        self.lbl_mod_title.setText("Download Mod/Plugin from Modrinth" if en else "Modrinth'den Mod/Eklenti İndir")
        self.mod_search_input.setPlaceholderText("Search Mod or Plugin..." if en else "Mod veya Eklenti ara...")
        self.btn_search_mod.setText("Search" if en else "Ara")
        self.btn_download_mod.setText("Download & Install" if en else "İndir ve Kur")
        self.refresh_player_list()
        self.update_dashboard_cards()
            

    def cleanup(self):
        if hasattr(self, '_stop_watchdog_timer') and self._stop_watchdog_timer.isActive():
            self._stop_watchdog_timer.stop()
        if self.server_thread and (self.server_thread.isRunning() or getattr(self.server_thread, 'is_running', False)):
            try:
                # Non-blocking / fast 1.0s grace period during app shutdown to prevent UI thread freeze
                self.server_thread.terminate_process(timeout=1.0)
            except Exception:
                self.force_kill_server()
        else:
            self.force_kill_server()
        if hasattr(self, '_fs_watcher'):
            paths = self._fs_watcher.directories() + self._fs_watcher.files()
            if paths:
                self._fs_watcher.removePaths(paths)
        if hasattr(self, '_resource_timer') and self._resource_timer.isActive():
            self._resource_timer.stop()
        if hasattr(self, '_api_threads'):
            for th in list(self._api_threads):
                try:
                    if th.isRunning():
                        if hasattr(th, 'cancel'):
                            th.cancel()
                        th.quit()
                        th.wait(1000)
                except Exception:
                    pass
            self._api_threads.clear()


                
    def delete_server(self):
        en = getattr(self, "lang", "tr") == "en"
        if self.server_dir and os.path.exists(self.server_dir):
            if self.server_thread and self.server_thread.is_running:
                QMessageBox.warning(
                    self,
                    "Warning" if en else "Uyarı",
                    "Cannot delete server while it is running." if en else "Sunucu çalışırken silinemez."
                )
                return
            real_target = os.path.realpath(self.server_dir)
            real_base = os.path.realpath(self.servers_dir) + os.sep
            if not real_target.startswith(real_base):
                QMessageBox.warning(
                    self,
                    "Security Warning" if en else "Güvenlik Uyarısı",
                    "Server folder could not be deleted because it is outside the allowed directory."
                    if en else
                    "Sunucu klasörü izin verilen dizin dışında olduğu için silinemedi."
                )
                return
            reply = QMessageBox.warning(
                self,
                "Warning" if en else "Uyarı",
                "This action cannot be undone. The server, world, and all backups will be permanently deleted. Do you want to continue?"
                if en else
                "Bu işlem geri alınamaz. Sunucu, dünya ve tüm yedekler tamamen silinecek. Devam etmek istiyor musunuz?",
                QMessageBox.Yes | QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                import shutil
                try:
                    shutil.rmtree(real_target)
                    try:
                        from sound_manager import SoundManager
                        SoundManager.get_instance().play_break()
                    except Exception:
                        pass
                    self.refresh_server_list()
                except Exception as e:
                    QMessageBox.critical(
                        self,
                        "Error" if en else "Hata",
                        (
                            f"Deletion failed. One of the files may be in use by another program.\n\nDetails: {str(e)}"
                            if en else
                            f"Silme işlemi başarısız oldu. Dosyalardan biri başka bir program tarafından kullanılıyor olabilir.\n\nDetay: {str(e)}"
                        )
                    )
        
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
        self._get_profile_store().update_setting("last_server", server_name or "")

    def refresh_server_list(self, preferred_name=None):
        last_selected = preferred_name or self._load_last_server()
        self.server_selector.blockSignals(True)
        self.server_selector.clear()
        if os.path.exists(self.servers_dir):
            for folder in os.listdir(self.servers_dir):
                if os.path.isdir(os.path.join(self.servers_dir, folder)):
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
            self.refresh_player_list()
            self.update_dashboard_cards()
            self._save_last_server("")
            
    def on_server_selected(self, text):
        en = getattr(self, "lang", "tr") == "en"
        if text:
            self.server_dir = os.path.join(self.servers_dir, text)
            self._detected_tunnel_addr = None
            self.btn_start.setEnabled(True)
            self.btn_delete_server.setEnabled(True)
            self._sync_fs_watcher()
            self.log(f"[INFO] Active server profile: {text}" if en else f"[BİLGİ] Aktif sunucu profili: {text}")
            self.load_server_properties()
            self.refresh_backup_list()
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
        self._sync_fs_watcher()
        self.refresh_backup_list()
        self.update_dashboard_cards()
        QTimer.singleShot(250, self.update_dashboard_cards)

    def copy_server_address(self):
        if not hasattr(self, 'lbl_card_address'):
            return
        en = getattr(self, "lang", "tr") == "en"
        addr = self.lbl_card_address.text().strip()
        if addr:
            QApplication.clipboard().setText(addr)
            self.lbl_card_address_sub.setText("Copied!" if en else "Kopyalandı!")
            QTimer.singleShot(
                2000,
                lambda: self.lbl_card_address_sub.setText("Copy" if getattr(self, "lang", "tr") == "en" else "Kopyala")
                if hasattr(self, 'lbl_card_address_sub') else None
            )

    def update_dashboard_cards(self):
        if not hasattr(self, 'lbl_card_software'):
            return
        en = getattr(self, "lang", "tr") == "en"
        if not self.server_dir or not os.path.exists(self.server_dir):
            self.lbl_card_software.setText("No Server Selected" if en else "Sunucu Seçilmedi")
            self.lbl_card_software_sub.setText("Create a new server" if en else "Yeni sunucu oluşturun")
            self.lbl_card_address.setText("localhost:25565")
            self.lbl_card_players.setText("0 / 20 Online" if en else "0 / 20 Çevrimiçi")
            self.lbl_card_content.setText("0 Mods • 0 Backups" if en else "0 Mod • 0 Yedek")
            return

        inst = self._get_server_instance()

        # 1. Software & World
        sw_name = "Not Installed" if en else "Kurulmadı"
        if os.path.exists(os.path.join(self.server_dir, "libraries", "net", "neoforged")):
            sw_name = "NeoForge"
        elif os.path.exists(os.path.join(self.server_dir, "libraries", "net", "minecraftforge")):
            sw_name = "Forge"
        elif os.path.exists(os.path.join(self.server_dir, "fabric-server-launch.jar")) or os.path.exists(os.path.join(self.server_dir, ".fabric")):
            sw_name = "Fabric"
        elif inst.has_launch_artifact():
            sw_name = "Installed (Jar/Engine)" if en else "Kurulu (Jar/Motor)"
        world_name = self.line_level_name.text().strip() or "world"
        diff_name = self.combo_difficulty.currentText()
        self.lbl_card_software.setText(sw_name)
        self.lbl_card_software_sub.setText(f"{world_name} • {diff_name} ➔")

        # 2. Address / Port
        port = inst.read_properties().server_port
        tunnel = getattr(self, '_detected_tunnel_addr', None)
        self.lbl_card_address.setText(tunnel if tunnel else f"localhost:{port}")

        # 3. Players
        online_cnt = len(getattr(self, 'online_players', set()))
        max_cnt = self.spin_max_players.value()
        self.lbl_card_players.setText(f"{online_cnt} / {max_cnt} {'Online' if en else 'Çevrimiçi'}")

        # 4. Mods & Backups
        mod_cnt, bkp_cnt = inst.count_content_and_backups()
        self.lbl_card_content.setText(
            f"{mod_cnt} {'Mods' if en else 'Mod'} • {bkp_cnt} {'Backups' if en else 'Yedek'}"
        )






        

        








            
        
        
                






                    









