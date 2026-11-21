import os
import re
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QListWidgetItem, QMessageBox, QProgressDialog, QPushButton, QVBoxLayout
from PySide6.QtCore import QThread, Qt, Signal
from mod_manager import ModrinthDownloadThread, ModrinthSearchThread
from runtime_provisioner import RuntimeProvisioner
from server_instance import ServerInstance, ServerProperties
from backup_manager import BackupManager, GoogleDriveBackupAdapter
from server_downloader import ServerSoftwareDialog
from sound_manager import SoundManager
from server_process_coordinator import ServerProcessCoordinator

def get_base_dir():
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    data_dir = os.path.join(appdata, ".vega_launcher")
    os.makedirs(data_dir, exist_ok=True)
    return data_dir

class ProfileSelectDialog(QDialog):
    def __init__(self, profiles, parent=None, lang=None):
        super().__init__(parent)
        if lang is None:
            lang = getattr(parent, "lang", "tr") if parent else "tr"
        self.lang = lang
        en = self.lang == "en"
        self.setWindowTitle("Select Client Profile" if en else "İstemci Profili Seç")
        self.setFixedSize(360, 140)
        self.setStyleSheet("background-color: #2D2D30; color: white;")
        layout = QVBoxLayout(self)
        
        lbl = QLabel("Select client profile to export:" if en else "Aktarılacak istemci profilini seçin:")
        layout.addWidget(lbl)
        
        self.combo = QComboBox()
        self.combo.addItems(profiles)
        self.combo.setStyleSheet("padding: 5px; background: #1E1E1E; color: white;")
        layout.addWidget(self.combo)
        
        
        btn_layout = QHBoxLayout()
        self.btn_ok = QPushButton("Select" if en else "Seç")
        self.btn_ok.setDefault(True)
        self.btn_ok.setStyleSheet("background-color: #007ACC; padding: 6px 15px; font-weight: bold; border-radius: 4px;")
        if not profiles:
            self.btn_ok.setEnabled(False)
        self.btn_cancel = QPushButton("Cancel" if en else "İptal")
        self.btn_cancel.setStyleSheet("background-color: #555555; padding: 6px 15px; font-weight: bold; border-radius: 4px;")
        self.btn_ok.clicked.connect(self.accept)
        self.btn_cancel.clicked.connect(self.reject)
        

        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_ok)
        btn_layout.addWidget(self.btn_cancel)
        layout.addLayout(btn_layout)

    def get_selected(self):
        return self.combo.currentText()

    selected_profile = get_selected
    get_selected_profile = get_selected

class BackupThread(QThread):
    backup_finished = Signal(bool, str)
    stage_update = Signal(str)
    progress_update = Signal(int)
    
    def __init__(self, server_dir, delete_local=False, server_thread=None, cloud_adapter=None, lang="tr", coordinator=None):
        super().__init__()
        self.server_dir = server_dir
        self.delete_local = delete_local
        self.server_thread = server_thread
        self.cloud_adapter = cloud_adapter
        self.lang = lang
        self.coordinator = coordinator
        
    def run(self):
        en = self.lang == "en"
        coord = self.coordinator
        if coord is None and self.server_thread is not None:
            coord = getattr(self.server_thread, "coordinator", None) or ServerProcessCoordinator()
            if coord._thread is not self.server_thread:
                coord.attach_thread(self.server_thread)
        elif coord is not None and self.server_thread is not None and coord._thread is not self.server_thread:
            coord.attach_thread(self.server_thread)

        quiesce_cm = None

        def _before():
            nonlocal quiesce_cm
            if coord and coord.is_running():
                self.stage_update.emit(
                    "Saving server world (save-off / save-all)..."
                    if en else
                    "Sunucu dünyası kaydediliyor (save-off / save-all)..."
                )
                quiesce_cm = coord.quiesce_for_backup(flush_timeout_sec=3.0)
                quiesce_cm.__enter__()

        def _after():
            nonlocal quiesce_cm
            if quiesce_cm is not None:
                try:
                    quiesce_cm.__exit__(None, None, None)
                finally:
                    quiesce_cm = None

        adapter = self.cloud_adapter or GoogleDriveBackupAdapter(
            base_dir=get_base_dir(),
            app_dir=os.path.dirname(os.path.abspath(__file__)),
        )
        ok, msg = BackupManager.run_server_backup(
            self.server_dir,
            delete_local=self.delete_local,
            on_stage=self.stage_update.emit,
            on_progress=self.progress_update.emit,
            before_archive=_before,
            after_archive=_after,
            cloud_adapter=adapter,
            lang=self.lang,
        )
        self.backup_finished.emit(ok, msg)

class RestoreThread(QThread):
    restore_finished = Signal(bool, str)
    
    def __init__(self, server_dir, zip_path, lang="tr"):
        super().__init__()
        self.server_dir = server_dir
        self.zip_path = zip_path
        self.lang = lang
        
    def run(self):
        en = self.lang == "en"
        try:
            BackupManager.restore_archive_safely(self.zip_path, self.server_dir)
            self.restore_finished.emit(True, "Backup restored successfully!" if en else "Yedek başarıyla geri yüklendi!")
        except Exception as e:
            self.restore_finished.emit(False, f"Restore error: {str(e)}" if en else f"Geri yükleme hatası: {str(e)}")

def detect_server_loader_and_version(server_dir):
    """Detect Minecraft server version and loader from server directory."""
    if not server_dir or not os.path.exists(server_dir):
        return None, None
    spec = RuntimeProvisioner.detect_server_runtime(server_dir)
    return spec.loader, spec.mc_version

class ServerContentMixin:
    def import_client_profile(self, checked=False):
        en = getattr(self, "lang", "tr") == "en"
        store = self._get_profile_store()
        profile_names, profiles_dict = store.list_available_client_profiles()
                
        if not profile_names:
            QMessageBox.warning(
                self,
                "Warning" if en else "Uyarı",
                "No client profile found to export!" if en else "Aktarılacak istemci profili bulunamadı!"
            )
            return
            
        dlg = ProfileSelectDialog(profile_names, self, lang=getattr(self, "lang", "tr"))
        if dlg.exec():
            selected_profile = dlg.get_selected()
            ok = True
        else:
            selected_profile = None
            ok = False
            
        if not ok or not selected_profile:
            return
            
        new_name, ok = QInputDialog.getText(
            self,
            "Server Name" if en else "Sunucu Adı",
            "Enter a name for the new server:" if en else "Oluşturulacak sunucu için bir isim girin:",
            text=f"{selected_profile}_Server"
        )
        if not ok or not new_name.strip():
            return
            
        new_name = re.sub(r'[\\/*?:"<>|.]', '_', new_name.strip()).strip('_ ')
        if not new_name:
            return
        new_dir = os.path.join(self.servers_dir, new_name)
        if not os.path.realpath(new_dir).startswith(os.path.realpath(self.servers_dir) + os.sep):
            return
        if os.path.exists(new_dir):
            self.log("[ERROR] A folder with this name already exists." if en else "[HATA] Bu isimde bir klasör zaten var.")
            return
            
        client_dir, matched_pdata = store.resolve_client_profile_dir(
            selected_profile,
            profiles_dict=profiles_dict,
            fallback_base_dir=get_base_dir(),
        )
        if not client_dir:
            expected_dir = os.path.join(self.profiles_dir, selected_profile)
            self.log(f"[ERROR] Profile folder not found: {expected_dir}" if en else f"[HATA] Profil klasörü bulunamadı: {expected_dir}")
            QMessageBox.warning(
                self,
                "Error" if en else "Hata",
                f"Profile folder '{selected_profile}' not found!" if en else f"'{selected_profile}' profil klasörü bulunamadı!"
            )
            return
                    
        try:
            ServerInstance(new_dir).import_from_client_profile(client_dir)
            mods_dir = os.path.join(client_dir, "mods")
                
            self.refresh_server_list(preferred_name=new_name)
            
            idx = self.server_selector.findText(new_name)
            if idx >= 0:
                self.server_selector.setCurrentIndex(idx)
            self.server_dir = new_dir
            self.load_server_properties()
                
            self.log(f"[INFO] Client profile exported: {new_name}" if en else f"[BİLGİ] İstemci profili aktarıldı: {new_name}")
            
            # Sürümü ve motoru otomatik bulmaya çalış
            probe_data = dict(matched_pdata) if isinstance(matched_pdata, dict) else {}
            probe_data["path"] = client_dir
            spec = RuntimeProvisioner.detect_client_runtime(probe_data)
            auto_version = spec.mc_version if (probe_data.get("version") or probe_data.get("game_version")) else None
            detected_loader = "fabric" if spec.loader == "quilt" else (spec.loader if spec.loader != "vanilla" else None)
                    
            if not auto_version and os.path.exists(mods_dir):
                mod_files = os.listdir(mods_dir)
                versions_to_check = ["1.21.1", "1.20.4", "1.20.1", "1.19.4", "1.18.2", "1.16.5"]
                version_counts = {v: 0 for v in versions_to_check}
                
                for mod in mod_files:
                    for v in versions_to_check:
                        if v in mod:
                            version_counts[v] += 1
                
                best_version = max(version_counts, key=version_counts.get)
                if version_counts[best_version] > 0:
                    auto_version = best_version
                    
            if not auto_version:
                auto_version = "1.20.1"

            if detected_loader == "fabric":
                self.log(
                    f"[INFO] Fabric client profile detected. Installing Fabric server automatically... (Version: {auto_version})"
                    if en else
                    f"[BİLGİ] Fabric istemci profili tespit edildi. Otomatik Fabric sunucusu kuruluyor... (Sürüm: {auto_version})"
                )
                dialog = ServerSoftwareDialog(self, self.server_dir, auto_software="Fabric (Mod)", auto_version=auto_version)
                dialog.exec()
            elif detected_loader in ("forge", "neoforge"):
                loader_display = "Forge" if detected_loader == "forge" else "NeoForge"
                self.log(
                    f"[INFO] {loader_display} client profile detected. Installing {loader_display} server automatically... (Version: {auto_version})"
                    if en else
                    f"[BİLGİ] {loader_display} istemci profili tespit edildi. Otomatik {loader_display} sunucusu kuruluyor... (Sürüm: {auto_version})"
                )
                dialog = ServerSoftwareDialog(self, self.server_dir, auto_software=f"{loader_display} (Mod)", auto_version=auto_version)
                dialog.exec()
            else:
                self.log(
                    f"[INFO] Vanilla or external client profile detected. Opening server software selection... (Version: {auto_version})"
                    if en else
                    f"[BİLGİ] Vanilla veya harici istemci profili tespit edildi. Sunucu yazılımı seçim ekranı açılıyor... (Sürüm: {auto_version})"
                )
                dialog = ServerSoftwareDialog(self, self.server_dir, auto_version=auto_version)
                dialog.exec()
            self.update_dashboard_cards()
            
        except Exception as e:
            self.log(f"[ERROR] Error exporting profile: {e}" if en else f"[HATA] Profil aktarılırken hata oluştu: {e}")

    def create_new_server(self, checked=False):
        from PySide6.QtWidgets import QInputDialog
        en = getattr(self, "lang", "tr") == "en"
        
        new_name, ok = QInputDialog.getText(
            self,
            "New Server" if en else "Yeni Sunucu",
            "New server folder name:" if en else "Yeni sunucu klasörü adı:"
        )
        if ok and new_name.strip():
            clean_name = re.sub(r'[\\/*?:"<>|.]', '_', new_name.strip()).strip('_ ')
            if not clean_name:
                return
            new_dir = os.path.join(self.servers_dir, clean_name)
            if not os.path.realpath(new_dir).startswith(os.path.realpath(self.servers_dir) + os.sep):
                return
            if os.path.exists(new_dir):
                self.log("[ERROR] A folder with this name already exists." if en else "[HATA] Bu isimde bir klasör zaten var.")
                return
                
            try:
                ServerInstance(new_dir).initialize_directory()
                    
                self.refresh_server_list(preferred_name=clean_name)
                
                # Yeni oluşturulanı seç
                idx = self.server_selector.findText(clean_name)
                if idx >= 0:
                    self.server_selector.setCurrentIndex(idx)
                self.server_dir = new_dir
                self.load_server_properties()
                    
                self.log(f"[INFO] New server profile created: {new_dir}" if en else f"[BİLGİ] Yeni sunucu profili oluşturuldu: {new_dir}")
                self.log("[INFO] Opening automatic software installer..." if en else "[BİLGİ] Otomatik yazılım kurulum ekranı açılıyor...")
                
                dialog = ServerSoftwareDialog(self, self.server_dir)
                dialog.exec()
                self.update_dashboard_cards()
                
            except Exception as e:
                self.log(f"[ERROR] Could not create folder: {e}" if en else f"[HATA] Klasör oluşturulamadı: {e}")

    def load_server_properties(self):
        props = self._get_server_instance().read_properties() if self.server_dir else ServerProperties()
        self._last_saved_props = None
        self.spin_max_players.setValue(props.max_players)
        self.spin_view_distance.setValue(props.view_distance)
        idx_diff = self.combo_difficulty.findText(props.difficulty)
        if idx_diff >= 0:
            self.combo_difficulty.setCurrentIndex(idx_diff)
        else:
            self.combo_difficulty.setCurrentText("easy")
        self.line_seed.setText(props.level_seed)
        self.line_level_name.setText(props.level_name)
        idx_gm = self.combo_gamemode.findText(props.gamemode)
        if idx_gm >= 0:
            self.combo_gamemode.setCurrentIndex(idx_gm)
        else:
            self.combo_gamemode.setCurrentText("survival")
        self.line_motd.setText(props.motd)
        self.spin_spawn_protection.setValue(props.spawn_protection)
        self.spin_sim_distance.setValue(props.simulation_distance)
        self.chk_crack.setChecked(not props.online_mode)
        self.chk_pvp.setChecked(props.pvp)

    def save_server_properties(self):
        en = getattr(self, "lang", "tr") == "en"
        if not self.server_dir:
            return
        inst = self._get_server_instance()
        current = inst.read_properties()
        props = ServerProperties(
            max_players=self.spin_max_players.value(),
            view_distance=self.spin_view_distance.value(),
            difficulty=self.combo_difficulty.currentText(),
            online_mode=not self.chk_crack.isChecked(),
            pvp=self.chk_pvp.isChecked(),
            level_seed=self.line_seed.text().strip(),
            level_name=self.line_level_name.text().strip() or "world",
            gamemode=self.combo_gamemode.currentText(),
            motd=self.line_motd.text(),
            spawn_protection=self.spin_spawn_protection.value(),
            simulation_distance=self.spin_sim_distance.value(),
            server_port=current.server_port,
        )
        if (
            getattr(self, "_last_saved_props", None) == (self.server_dir, props)
            and props == current
            and os.path.exists(os.path.join(self.server_dir, "server.properties"))
        ):
            return
        inst.write_properties(props)
        self._last_saved_props = (self.server_dir, props)
        self.log("[INFO] Settings saved." if en else "[BİLGİ] Ayarlar kaydedildi.")
        self.update_dashboard_cards()

    def refresh_backup_list(self):
        self.backup_list.clear()
        if not self.server_dir: return
        for file in BackupManager.list_backups(self.server_dir):
            self.backup_list.addItem(file)
        self.update_dashboard_cards()

    def take_backup(self, checked=False):
        if not self.server_dir: return
        lang = getattr(self, "lang", "tr")
        en = lang == "en"
        try:
            from sound_manager import SoundManager
            SoundManager.get_instance().play_click()
        except Exception:
            pass
        self.btn_take_backup.setEnabled(False)
        self.log("[INFO] Starting backup..." if en else "[BİLGİ] Yedekleme başlatılıyor...")
        
        if not hasattr(self, '_api_threads'): self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]
        
        # Progress Dialog
        from PySide6.QtWidgets import QProgressDialog
        self._backup_progress = QProgressDialog(
            "Preparing backup..." if en else "Yedekleme hazırlanıyor...",
            None, 0, 100, self
        )
        self._backup_progress.setWindowTitle("Backup Operation" if en else "Yedekleme İşlemi")
        self._backup_progress.setMinimumWidth(400)
        self._backup_progress.setStyleSheet("QProgressDialog { background-color: #2D2D30; color: white; } QProgressBar { border: 1px solid #555; border-radius: 5px; text-align: center; background: #1E1E1E; } QProgressBar::chunk { background-color: #007ACC; border-radius: 5px; } QLabel { color: white; font-size: 13px; }")
        self._backup_progress.setCancelButton(None)
        self._backup_progress.setMinimumDuration(0)
        self._backup_progress.show()
        
        thread = BackupThread(
            self.server_dir,
            delete_local=self.chk_delete_local.isChecked(),
            server_thread=self.server_thread,
            lang=lang,
            coordinator=getattr(self, 'process_coordinator', None),
        )
        self._api_threads.append(thread)
        thread.stage_update.connect(lambda text: self._backup_progress.setLabelText(text) if getattr(self, '_backup_progress', None) else None)
        thread.progress_update.connect(lambda val: self._backup_progress.setValue(val) if getattr(self, '_backup_progress', None) else None)
        thread.backup_finished.connect(self.on_backup_finished)
        thread.start()

    def on_backup_finished(self, success, message):
        en = getattr(self, "lang", "tr") == "en"
        self.btn_take_backup.setEnabled(True)
        if hasattr(self, '_backup_progress') and self._backup_progress:
            self._backup_progress.setValue(100)
            self._backup_progress.close()
            self._backup_progress = None
        if success:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_levelup()
            except Exception:
                pass
            self.log(f"[INFO] {message}" if en else f"[BİLGİ] {message}")
            self.refresh_backup_list()
        else:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            self.log(f"[ERROR] {message}" if en else f"[HATA] {message}")

    def restore_backup(self):
        if not self.server_dir: return
        lang = getattr(self, "lang", "tr")
        en = lang == "en"
        if self.server_thread and (self.server_thread.isRunning() or getattr(self.server_thread, 'is_running', False)):
            QMessageBox.warning(
                self,
                "Warning" if en else "Uyarı",
                "Cannot restore backup while the server is running. Please stop the server first."
                if en else
                "Sunucu çalışırken yedek geri yüklenemez. Lütfen önce sunucuyu durdurun."
            )
            return

        lock_path = os.path.join(self.server_dir, "world", "session.lock")
        if os.path.isfile(lock_path):
            try:
                with open(lock_path, "r+b"):
                    pass
            except (PermissionError, OSError):
                QMessageBox.warning(
                    self,
                    "Warning" if en else "Uyarı",
                    "Server world files are currently in use by another process. Please wait for the server to fully shut down."
                    if en else
                    "Sunucu dünya dosyaları başka bir işlem tarafından kilitlenmiş. Lütfen sunucunun tamamen kapanmasını bekleyin."
                )
                return
            
        selected = self.backup_list.currentItem()
        if not selected:
            QMessageBox.warning(
                self,
                "Warning" if en else "Uyarı",
                "Please select a backup to restore." if en else "Lütfen geri yüklenecek bir yedek seçin."
            )
            return
        
        reply = QMessageBox.question(
            self,
            "Confirm" if en else "Onay",
            "The selected backup will be restored. Existing files may be overwritten. Are you sure?"
            if en else
            "Seçilen yedek geri yüklenecek. Mevcut dosyalar üzerine yazılabilir. Emin misiniz?",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_click()
            except Exception:
                pass
            self.btn_restore_backup.setEnabled(False)
            self.log(f"[INFO] Restoring {selected.text()}..." if en else f"[BİLGİ] {selected.text()} geri yükleniyor...")
            
            if not hasattr(self, '_api_threads'): self._api_threads = []
            self._api_threads = [t for t in self._api_threads if t.isRunning()]
            
            zip_path = os.path.join(self.server_dir, "backups", selected.text())
            thread = RestoreThread(self.server_dir, zip_path, lang=lang)
            self._api_threads.append(thread)
            thread.restore_finished.connect(self.on_restore_finished)
            thread.start()

    def on_restore_finished(self, success, message):
        en = getattr(self, "lang", "tr") == "en"
        self.btn_restore_backup.setEnabled(True)
        if success:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_levelup()
            except Exception:
                pass
            self.log(f"[INFO] {message}" if en else f"[BİLGİ] {message}")
        else:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            self.log(f"[ERROR] {message}" if en else f"[HATA] {message}")

    def search_modrinth(self):
        if not self.btn_search_mod.isEnabled(): return
        query = self.mod_search_input.text().strip()
        if not query: return
        en = getattr(self, "lang", "tr") == "en"
        
        project_type = "mod" if self.mod_type_combo.currentText() == "Mod" else "plugin"
        self.btn_search_mod.setEnabled(False)
        self.lbl_mod_status.setText("Searching..." if en else "Aranıyor...")
        self.mod_result_list.clear()
        
        if not hasattr(self, '_api_threads'): self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]
        
        loader, version = detect_server_loader_and_version(self.server_dir)
        thread = ModrinthSearchThread(query, project_type, game_version=version, loader=loader)
        self._api_threads.append(thread)
        thread.search_finished.connect(self.on_search_finished)
        thread.start()

    def on_search_finished(self, results):
        en = getattr(self, "lang", "tr") == "en"
        self.btn_search_mod.setEnabled(True)
        if not results:
            self.lbl_mod_status.setText("No results found." if en else "Sonuç bulunamadı.")
            return
        
        self.lbl_mod_status.setText(f"{len(results)} results found." if en else f"{len(results)} sonuç bulundu.")
        for item in results:
            title = item.get("title", "Untitled" if en else "İsimsiz")
            author = item.get("author", "Unknown" if en else "Bilinmiyor")
            desc = item.get("description", "")
            project_id = item.get("project_id", "")
            
            display_text = f"{title} ({author}) - {desc}"
            list_item = QListWidgetItem(display_text)
            list_item.setData(Qt.UserRole, project_id)
            self.mod_result_list.addItem(list_item)

    def download_modrinth_project(self):
        if not self.server_dir: return
        lang = getattr(self, "lang", "tr")
        en = lang == "en"
        selected = self.mod_result_list.currentItem()
        if not selected:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            QMessageBox.warning(
                self,
                "Warning" if en else "Uyarı",
                "Please select a mod/plugin to download." if en else "Lütfen indirilecek modu/eklentiyi seçin."
            )
            return
            
        try:
            from sound_manager import SoundManager
            SoundManager.get_instance().play_click()
        except Exception:
            pass
            
        project_id = selected.data(Qt.UserRole)
        project_type = "mod" if self.mod_type_combo.currentText() == "Mod" else "plugin"
        
        self.btn_download_mod.setEnabled(False)
        proj_title = selected.text().split(' (')[0]
        self.lbl_mod_status.setText(f"Downloading {proj_title}..." if en else f"{proj_title} indiriliyor...")
        
        if not hasattr(self, '_api_threads'): self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]
        
        loader, version = detect_server_loader_and_version(self.server_dir)
        thread = ModrinthDownloadThread(project_id, self.server_dir, project_type, game_version=version, loader=loader, lang=lang)
        self._api_threads.append(thread)
        thread.download_finished.connect(self.on_download_finished)
        thread.start()

    def on_download_finished(self, success, message):
        en = getattr(self, "lang", "tr") == "en"
        self.btn_download_mod.setEnabled(True)
        if success:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_levelup()
            except Exception:
                pass
            self.lbl_mod_status.setText("Download completed!" if en else "İndirme tamamlandı!")
            self.log(f"[INFO] {message}" if en else f"[BİLGİ] {message}")
            self.update_dashboard_cards()
        else:
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            self.lbl_mod_status.setText("Download failed!" if en else "İndirme başarısız!")
            self.log(f"[ERROR] {message}" if en else f"[HATA] {message}")

    def open_software_dialog(self):
        en = getattr(self, "lang", "tr") == "en"
        if not self.server_dir:
            self.log("[ERROR] Please select or create a server first." if en else "[HATA] Lütfen önce bir sunucu seçin veya oluşturun.")
            return
            
        dialog = ServerSoftwareDialog(self, self.server_dir)
        dialog.exec()
        self.update_dashboard_cards()

    def open_server_folder(self):
        en = getattr(self, "lang", "tr") == "en"
        if self.server_dir and os.path.exists(self.server_dir):
            from ui_components import safe_open_path
            if not safe_open_path(self.server_dir):
                return
            self.log(
                "[INFO] Server folder opened. You can drag mods into 'mods' and plugins into 'plugins'."
                if en else
                "[BİLGİ] Sunucu klasörü açıldı. Modlarınızı 'mods', eklentilerinizi 'plugins' klasörüne sürükleyebilirsiniz."
            )
