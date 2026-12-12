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
from i18n import tx, is_en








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
        en = is_en(lang)
        if self.server_thread:
            self.server_thread.lang = lang
        self.lbl_srv_title.setText(tx("Server Profiles", "Sunucu Profilleri", lang))
        self.lbl_srv_info.setText(
            tx("Create different servers and switch between them anytime.", "Farklı sunucular oluşturun ve istediğiniz zaman aralarında geçiş yapın.", lang)
        )
        self.lbl_srv_sel.setText(tx("Select Server:", "Sunucu Seç:", lang))
        tab_texts = (
            ["Dashboard", "Console", "Settings", "Players", "Backups", "Mods/Plugins"]
            if en else
            ["Kontrol Paneli", "Konsol", "Ayarlar", "Oyuncular", "Yedekler", "Modlar/Eklentiler"]
        )
        for i, txt in enumerate(tab_texts):
            if i < self.side_tabs.count():
                self.side_tabs.item(i).setText(txt)

        self.lbl_card_sw_hdr.setText(tx("SOFTWARE & WORLD", "YAZILIM & DÜNYA", lang))
        self.lbl_card_addr_hdr.setText(tx("SERVER ADDRESS", "BAĞLANTI ADRESİ", lang))
        self.lbl_card_address_sub.setText(tx("Copy", "Kopyala", lang))
        self.lbl_card_pl_hdr.setText(tx("PLAYERS", "OYUNCULAR", lang))
        self.lbl_card_players_sub.setText(tx("Go to Players ➔", "Oyunculara git ➔", lang))
        self.lbl_card_cnt_hdr.setText(tx("MODS & BACKUPS", "MOD & YEDEK", lang))
        self.lbl_card_content_sub.setText(tx("Mods & Backups ➔", "Modlar & Yedekler ➔", lang))

        self.lbl_mc_title.setText(tx("Console", "Konsol", lang))
        self.btn_goto_console.setText(tx("Full Console ➔", "Tam Konsol ➔", lang))
        self.mini_console.setPlaceholderText(tx("Live server logs will stream here...", "Sunucu logları burada canlı olarak akacaktır...", lang))
        self.mini_cmd_input.setPlaceholderText(tx("Send command to server... (e.g. op yourname)", "Sunucuya komut gönder... (örn: op isminiz)", lang))
        self.btn_mini_send.setText(tx("Send", "Gönder", lang))

        self.lbl_ram_gb.setText(tx("Memory (RAM) GB:", "Bellek (RAM) GB:", lang))
        is_running = bool(self.server_thread and getattr(self.server_thread, "is_running", False))
        cur_status = self.lbl_server_status.text()
        if "Başlatılıyor" in cur_status or "Starting" in cur_status:
            self.lbl_server_status.setText(tx("🟡 Status: Starting...", "🟡 Durum: Başlatılıyor...", lang))
        elif is_running:
            self.lbl_server_status.setText(tx("🟢 Status: Online", "🟢 Durum: Açık", lang))
        else:
            self.lbl_server_status.setText(tx("🔴 Status: Offline", "🔴 Durum: Kapalı", lang))

        self.btn_start.setText(tx("Start Server", "Sunucuyu Başlat", lang))
        if self.btn_stop.text() in ("Kapatmaya Zorla", "Force Stop"):
            self.btn_stop.setText(tx("Force Stop", "Kapatmaya Zorla", lang))
        else:
            self.btn_stop.setText(tx("Stop Server", "Sunucuyu Durdur", lang))
        self.btn_new_server.setText(tx("Create New Server", "Yeni Sunucu Oluştur", lang))
        self.btn_change_software.setText(tx("Change Software/Version", "Yazılım/Sürüm Değiştir", lang))
        self.btn_open_folder.setText(tx("Open Server Folder (Mods/Plugins)", "Sunucu Dosyalarını Aç (Mod/Plugin Yükle)", lang))
        self.btn_import_profile.setText(tx("Export Client Profile to Server", "İstemci Profilini Sunucuya Aktar", lang))
        self.btn_delete_server.setText(tx("Delete Server Permanently", "Sunucuyu Tamamen Sil", lang))

        self.cmd_input.setPlaceholderText(tx("Send command to server... (e.g. op yourname)", "Sunucuya komut gönder... (örn: op isminiz)", lang))
        self.btn_send.setText(tx("Send", "Gönder", lang))

        if hasattr(self, "lbl_prop_max_players"):
            self.lbl_prop_max_players.setText(tx("Max Players:", "Maksimum Oyuncu:", lang))
            self.lbl_prop_view_dist.setText(tx("View Distance:", "Görüş Mesafesi:", lang))
            self.lbl_prop_difficulty.setText(tx("Difficulty:", "Zorluk:", lang))
            self.lbl_prop_seed.setText(tx("World Seed:", "Dünya Seed'i:", lang))
            self.line_seed.setPlaceholderText(tx("Random (Leave empty)", "Rastgele (Boş bırakın)", lang))
            self.lbl_prop_level_name.setText(tx("World (Folder) Name:", "Dünya (Klasör) Adı:", lang))
            self.lbl_prop_gamemode.setText(tx("Gamemode:", "Oyun Modu:", lang))
            self.lbl_prop_motd.setText(tx("MOTD (Description):", "MOTD (Açıklama):", lang))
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

        self.lbl_yedek_title.setText(tx("Server Backups", "Sunucu Yedekleri", lang))
        self.lbl_yedek_info.setText(
            tx("Backs up world, plugins, mods, config and properties in your server folder.", "Sunucu klasörünüzdeki world, plugins, mods, config ve ayar dosyalarını yedekler.", lang)
        )
        self.chk_delete_local.setText(
            tx("Delete local copy after uploading backup to Google Drive", "Yedek Drive'a yüklendikten sonra bilgisayarımdaki kopyayı sil", lang)
        )
        self.btn_take_backup.setText(tx("Take New Backup", "Yeni Yedek Al", lang))
        self.btn_restore_backup.setText(tx("Restore Backup", "Geri Yükle", lang))

        self.lbl_mod_title.setText(tx("Download Mod/Plugin from Modrinth", "Modrinth'den Mod/Eklenti İndir", lang))
        self.mod_search_input.setPlaceholderText(tx("Search Mod or Plugin...", "Mod veya Eklenti ara...", lang))
        self.btn_search_mod.setText(tx("Search", "Ara", lang))
        self.btn_download_mod.setText(tx("Download & Install", "İndir ve Kur", lang))
        self.btn_join_pack.setText(tx("Create pack for friends", "Arkadaşlar için paket oluştur", lang))
        self.btn_join_pack.setToolTip(tx("Puts the server's mods and address into a .mrpack your friends can install.",
                                         "Sunucunun modlarını ve adresini, arkadaşlarının kurabileceği bir .mrpack dosyasına koyar.", lang))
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
        if self.server_dir and os.path.exists(self.server_dir):
            if self.server_thread and self.server_thread.is_running:
                QMessageBox.warning(
                    self,
                    tx("Warning", "Uyarı"),
                    tx("Cannot delete server while it is running.", "Sunucu çalışırken silinemez.")
                )
                return
            real_target = os.path.realpath(self.server_dir)
            real_base = os.path.realpath(self.servers_dir) + os.sep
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
                        tx("Error", "Hata"),
                        (
                            tx(f"Deletion failed. One of the files may be in use by another program.\n\nDetails: {str(e)}", f"Silme işlemi başarısız oldu. Dosyalardan biri başka bir program tarafından kullanılıyor olabilir.\n\nDetay: {str(e)}")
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
        if text:
            self.server_dir = os.path.join(self.servers_dir, text)
            self._detected_tunnel_addr = None
            self.btn_start.setEnabled(True)
            self.btn_delete_server.setEnabled(True)
            self._sync_fs_watcher()
            self.log(tx(f"[INFO] Active server profile: {text}", f"[BİLGİ] Aktif sunucu profili: {text}"))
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
        addr = self.lbl_card_address.text().strip()
        if addr:
            QApplication.clipboard().setText(addr)
            self.lbl_card_address_sub.setText(tx("Copied!", "Kopyalandı!"))
            QTimer.singleShot(
                2000,
                lambda: self.lbl_card_address_sub.setText(tx("Copy", "Kopyala"))
                if hasattr(self, 'lbl_card_address_sub') else None
            )

    def update_dashboard_cards(self):
        if not hasattr(self, 'lbl_card_software'):
            return
        if not self.server_dir or not os.path.exists(self.server_dir):
            self.lbl_card_software.setText(tx("No Server Selected", "Sunucu Seçilmedi"))
            self.lbl_card_software_sub.setText(tx("Create a new server", "Yeni sunucu oluşturun"))
            self.lbl_card_address.setText("localhost:25565")
            self.lbl_card_players.setText(tx("0 / 20 Online", "0 / 20 Çevrimiçi"))
            self.lbl_card_content.setText(tx("0 Mods • 0 Backups", "0 Mod • 0 Yedek"))
            return

        inst = self._get_server_instance()

        # 1. Software & World
        sw_name = tx("Not Installed", "Kurulmadı")
        if os.path.exists(os.path.join(self.server_dir, "libraries", "net", "neoforged")):
            sw_name = "NeoForge"
        elif os.path.exists(os.path.join(self.server_dir, "libraries", "net", "minecraftforge")):
            sw_name = "Forge"
        elif os.path.exists(os.path.join(self.server_dir, "fabric-server-launch.jar")) or os.path.exists(os.path.join(self.server_dir, ".fabric")):
            sw_name = "Fabric"
        elif inst.has_launch_artifact():
            sw_name = tx("Installed (Jar/Engine)", "Kurulu (Jar/Motor)")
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
        self.lbl_card_players.setText(f"{online_cnt} / {max_cnt} {tx('Online', 'Çevrimiçi')}")

        # 4. Mods & Backups
        mod_cnt, bkp_cnt = inst.count_content_and_backups()
        self.lbl_card_content.setText(
            f"{mod_cnt} {tx('Mods', 'Mod')} • {bkp_cnt} {tx('Backups', 'Yedek')}"
        )






        

        








            
        
        
                






                    









