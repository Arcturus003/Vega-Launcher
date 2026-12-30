import os
import re
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QListWidgetItem, QMenu, QMessageBox, QProgressDialog, QPushButton, QVBoxLayout, QWidget, QWidgetAction
from PySide6.QtCore import QEventLoop, QPoint, QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from mod_manager import ModrinthDownloadThread, ModrinthSearchThread
from mc_versions import is_loader_supported_for_version
from runtime_provisioner import RuntimeProvisioner
from particle_overlay import get_particles_dir
from server_instance import MOTD_COLORS, MOTD_STYLES, ServerInstance, ServerProperties, format_motd, motd_to_html
from profile_store import delete_folder
from backup_manager import BackupManager, GoogleDriveBackupAdapter
from server_downloader import ServerSoftwareDialog
from sound_manager import SoundManager
from server_process_coordinator import ServerProcessCoordinator, ServerState
from i18n import tx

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
        self.setWindowTitle(tx("Select Client Profile", "İstemci Profili Seç"))
        self.setFixedSize(360, 140)
        self.setStyleSheet("background-color: #2D2D30; color: white;")
        layout = QVBoxLayout(self)
        
        lbl = QLabel(tx("Select client profile to export:", "Aktarılacak istemci profilini seçin:"))
        layout.addWidget(lbl)
        
        self.combo = QComboBox()
        self.combo.addItems(profiles)
        self.combo.setStyleSheet("padding: 5px; background: #1E1E1E; color: white;")
        layout.addWidget(self.combo)
        
        
        btn_layout = QHBoxLayout()
        self.btn_ok = QPushButton(tx("Select", "Seç"))
        self.btn_ok.setDefault(True)
        self.btn_ok.setStyleSheet("background-color: #007ACC; padding: 6px 15px; font-weight: bold; border-radius: 4px;")
        if not profiles:
            self.btn_ok.setEnabled(False)
        self.btn_cancel = QPushButton(tx("Cancel", "İptal"))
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
    archive_done = Signal()  # the server's files are no longer being read; an upload may still run
    
    def __init__(self, server_dir, delete_local=False, server_thread=None, cloud_adapter=None, lang="tr", coordinator=None):
        super().__init__()
        self.server_dir = server_dir
        self.delete_local = delete_local
        self.server_thread = server_thread
        self.cloud_adapter = cloud_adapter
        self.lang = lang
        self.coordinator = coordinator
        self._cancelled = False
        self.zip_only = False  # set when the app closes: no upload (or Google sign-in page) may start then

    def cancel(self):
        self._cancelled = True

    def run(self):
        coord = self.coordinator
        # Attaching clears the console history, so never do it for a server that already stopped
        if getattr(self.server_thread, "is_running", False):
            coord = coord or getattr(self.server_thread, "coordinator", None) or ServerProcessCoordinator()
            if coord._thread is not self.server_thread:
                coord.attach_thread(self.server_thread)

        quiesce_cm = None

        def _before():
            nonlocal quiesce_cm
            if coord and coord.is_running():
                self.stage_update.emit(
                    tx("Saving server world (save-off / save-all)...", "Sunucu dünyası kaydediliyor (save-off / save-all)...", self.lang)
                )
                cm = coord.quiesce_for_backup()
                try:
                    cm.__enter__()
                except TimeoutError:
                    raise RuntimeError(tx("The server did not finish saving the world in time. Try again later.",
                                          "Sunucu dünyayı zamanında kaydedemedi. Daha sonra tekrar deneyin.", self.lang)) from None
                quiesce_cm = cm

        def _after():
            nonlocal quiesce_cm
            if quiesce_cm is not None:
                try:
                    quiesce_cm.__exit__(None, None, None)
                finally:
                    quiesce_cm = None
            self.archive_done.emit()
            if self.zip_only:
                raise RuntimeError(tx("Google Drive upload skipped: the app is closing.",
                                      "Google Drive yüklemesi atlandı: uygulama kapanıyor.", self.lang))

        def _progress(value):
            if self._cancelled:
                raise RuntimeError(tx("Backup cancelled.", "Yedekleme iptal edildi.", self.lang))
            # quiesce_cm is set only while zipping a running server; its final save would change files already read
            if quiesce_cm is not None and (not coord.is_running() or coord.state == ServerState.STOPPING):
                raise RuntimeError(tx("The server was stopped during the backup. Take the backup again.",
                                      "Yedek alınırken sunucu durduruldu. Yedeği yeniden alın.", self.lang))
            self.progress_update.emit(value)

        adapter = self.cloud_adapter or GoogleDriveBackupAdapter(
            base_dir=get_base_dir(),
            app_dir=os.path.dirname(os.path.abspath(__file__)),
        )
        ok, msg = BackupManager.run_server_backup(
            self.server_dir,
            delete_local=self.delete_local,
            on_stage=self.stage_update.emit,
            on_progress=_progress,
            before_archive=_before,
            after_archive=_after,
            cloud_adapter=adapter,
            lang=self.lang,
        )
        self.backup_finished.emit(ok, msg)

class ProfileImportThread(QThread):
    import_finished = Signal(bool, str)

    def __init__(self, server_dir, client_dir):
        super().__init__()
        self.server_dir = server_dir
        self.client_dir = client_dir

    def run(self):
        try:
            ServerInstance(self.server_dir).import_from_client_profile(self.client_dir)
            self.import_finished.emit(True, "")
        except Exception as e:
            self.import_finished.emit(False, str(e))


class RestoreThread(QThread):
    restore_finished = Signal(bool, str)
    
    def __init__(self, server_dir, zip_path, lang="tr"):
        super().__init__()
        self.server_dir = server_dir
        self.zip_path = zip_path
        self.lang = lang
        
    def run(self):
        try:
            BackupManager.restore_archive_safely(self.zip_path, self.server_dir)
            self.restore_finished.emit(True, tx("Backup restored successfully!", "Yedek başarıyla geri yüklendi!", self.lang))
        except Exception as e:
            self.restore_finished.emit(False, tx(f"Restore error: {str(e)}", f"Geri yükleme hatası: {str(e)}", self.lang))

def detect_server_loader_and_version(server_dir):
    """Detect Minecraft server version and loader from server directory."""
    if not server_dir or not os.path.exists(server_dir):
        return None, None
    spec = RuntimeProvisioner.detect_server_runtime(server_dir)
    return spec.loader, spec.mc_version

class JoinPackThread(QThread):
    pack_finished = Signal(object)  # JoinPackResult on success, error message str on failure

    def __init__(self, server_dir, server_name, address, out_path, lang="tr"):
        super().__init__()
        self.server_dir, self.server_name, self.address, self.out_path, self.lang = (
            server_dir, server_name, address, out_path, lang)

    def run(self):
        import join_pack
        try:
            result = join_pack.build_join_pack(self.server_dir, self.server_name, self.address,
                                               self.out_path, lang=self.lang)
        except join_pack.JoinPackError as e:
            result = str(e)
        except Exception as e:
            result = tx(f"Could not create the pack: {e}", f"Paket oluşturulamadı: {e}", self.lang)
        self.pack_finished.emit(result)


class ServerContentMixin:
    def create_join_pack(self, checked=False):
        if not self.server_dir or not os.path.isdir(self.server_dir):
            self.log(tx("[ERROR] Please select or create a server first.", "[HATA] Lütfen önce bir sunucu seçin veya oluşturun."))
            return
        from PySide6.QtWidgets import QFileDialog
        from i18n import current
        server_name = os.path.basename(os.path.normpath(self.server_dir))
        current_addr = self.lbl_card_address.text().strip() if hasattr(self, "lbl_card_address") else ""
        address, ok = QInputDialog.getText(
            self, tx("Server address", "Sunucu adresi"),
            tx("Address your friends will connect to (for an internet address, start the server and allow Playit):",
               "Arkadaşlarının bağlanacağı adres (internet adresi için sunucuyu başlatıp Playit'e izin ver):"),
            text=current_addr)
        address = (address or "").strip()
        if not ok or not address:
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self, tx("Save join pack", "Katılım paketini kaydet"),
            os.path.join(os.path.expanduser("~"), "Desktop", f"{server_name}-join.mrpack"),
            "Modrinth Pack (*.mrpack)")
        if not out_path:
            return
        self.btn_join_pack.setEnabled(False)
        self.lbl_mod_status.setText(tx("Creating join pack...", "Katılım paketi hazırlanıyor..."))
        if not hasattr(self, '_api_threads'): self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]
        thread = JoinPackThread(self.server_dir, server_name, address, out_path, lang=current())
        self._api_threads.append(thread)
        thread.pack_finished.connect(self.on_join_pack_finished)
        thread.start()

    def on_join_pack_finished(self, result):
        self.btn_join_pack.setEnabled(True)
        if isinstance(result, str):
            self.lbl_mod_status.setText(tx("Join pack failed!", "Katılım paketi oluşturulamadı!"))
            self.log(tx(f"[ERROR] {result}", f"[HATA] {result}"))
            QMessageBox.warning(self, tx("Join pack", "Katılım paketi"), result)
            return
        msg = tx(f"Pack ready: {result.linked} mods linked from Modrinth, {result.bundled} packed as files.\n{result.path}\n\n"
                 "Send it to your friends; they install it with \"Install Zip\" (or Prism / Modrinth App).",
                 f"Paket hazır: {result.linked} mod Modrinth bağlantısı, {result.bundled} mod dosya olarak eklendi.\n{result.path}\n\n"
                 "Arkadaşlarına gönder; \"Zip'ten Kur\" ile (veya Prism / Modrinth App ile) kurabilirler.")
        if result.server_only:
            msg += "\n\n" + tx(f"Left out {len(result.server_only)} server-only mod(s): {', '.join(result.server_only)}",
                              f"Yalnızca sunucuda çalışan {len(result.server_only)} mod pakete konmadı: {', '.join(result.server_only)}")
        if result.guide_path:
            msg += "\n\n" + tx(f"Setup guide for your friends (send it with the pack):\n{result.guide_path}",
                              f"Arkadaşların için kurulum metni (paketle birlikte gönder):\n{result.guide_path}")
        if result.warning:
            msg += "\n\n" + result.warning
        self.lbl_mod_status.setText(tx("Join pack ready!", "Katılım paketi hazır!"))
        self.log(tx(f"[INFO] Join pack created: {result.path}", f"[BİLGİ] Katılım paketi oluşturuldu: {result.path}"))
        QMessageBox.information(self, tx("Join pack", "Katılım paketi"), msg)

    def import_client_profile(self, checked=False):
        store = self._get_profile_store()
        profile_names, profiles_dict = store.list_available_client_profiles()
                
        if not profile_names:
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("No client profile found to export!", "Aktarılacak istemci profili bulunamadı!")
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
            tx("Server Name", "Sunucu Adı"),
            tx("Enter a name for the new server:", "Oluşturulacak sunucu için bir isim girin:"),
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
            self.log(tx("[ERROR] A folder with this name already exists.", "[HATA] Bu isimde bir klasör zaten var."))
            return
            
        client_dir, matched_pdata = store.resolve_client_profile_dir(
            selected_profile,
            profiles_dict=profiles_dict,
            fallback_base_dir=get_base_dir(),
        )
        if not client_dir:
            expected_dir = os.path.join(self.profiles_dir, selected_profile)
            self.log(tx(f"[ERROR] Profile folder not found: {expected_dir}", f"[HATA] Profil klasörü bulunamadı: {expected_dir}"))
            QMessageBox.warning(
                self,
                tx("Error", "Hata"),
                tx(f"Profile folder '{selected_profile}' not found!", f"'{selected_profile}' profil klasörü bulunamadı!")
            )
            return
                    
        # Decide version and loader before copying anything, so a bad profile record leaves no half-made server
        mods_dir = os.path.join(client_dir, "mods")
        probe_data = dict(matched_pdata) if isinstance(matched_pdata, dict) else {}
        probe_data["path"] = client_dir
        spec = RuntimeProvisioner.detect_client_runtime(probe_data)
        profile_version = spec.mc_version if (probe_data.get("version") or probe_data.get("game_version")) else None
        detected_loader = "fabric" if spec.loader == "quilt" else (spec.loader if spec.loader != "vanilla" else None)
        mods_version = RuntimeProvisioner.guess_mc_version_from_mods(mods_dir)
        auto_version = profile_version or mods_version or "1.20.1"

        if profile_version and mods_version and mods_version != profile_version:
            reply = QMessageBox.question(
                self,
                tx("Version mismatch", "Sürüm uyuşmazlığı"),
                tx(f"The profile is saved as Minecraft {profile_version}, but most of its mods are for {mods_version}.\n\n"
                   f"Yes: create the server for {mods_version} (recommended)\nNo: use {profile_version}",
                   f"Profil Minecraft {profile_version} olarak kayıtlı, ama modlarının çoğu {mods_version} için.\n\n"
                   f"Evet: sunucuyu {mods_version} için kur (önerilen)\nHayır: {profile_version} kullan"),
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if reply == QMessageBox.Cancel:
                return
            if reply == QMessageBox.Yes:
                auto_version = mods_version
                self.log(tx(f"[INFO] Using Minecraft {mods_version} from the profile's mods instead of {profile_version}.",
                            f"[BİLGİ] Profil kaydındaki {profile_version} yerine modlardaki {mods_version} kullanılıyor."))

        if detected_loader and not is_loader_supported_for_version(detected_loader, auto_version):
            msg = tx(f"{detected_loader} does not support Minecraft {auto_version}. Fix the profile's version (Edit Profile) and try again.",
                     f"{detected_loader}, Minecraft {auto_version} sürümünü desteklemiyor. Profilin sürümünü (Profili Düzenle) düzeltip tekrar deneyin.")
            self.log(tx(f"[ERROR] {msg}", f"[HATA] {msg}"))
            QMessageBox.warning(self, tx("Error", "Hata"), msg)
            return

        try:
            # Copy client mods/configs on a worker thread while keeping the Qt event loop responsive
            if not isinstance(getattr(self, '_api_threads', None), list):
                self._api_threads = []
            self._api_threads = [t for t in self._api_threads if t.isRunning()]
            imp_thread = ProfileImportThread(new_dir, client_dir)
            self._api_threads.append(imp_thread)

            imp_result = [False, ""]
            loop = QEventLoop()
            prog = None
            if isinstance(self, QWidget):
                prog = QProgressDialog(
                    tx(f"Importing profile '{selected_profile}'...", f"'{selected_profile}' profili aktarılıyor..."),
                    None, 0, 0, self
                )
                prog.setWindowTitle(tx("Importing Profile", "Profil Aktarılıyor"))
                prog.setWindowModality(Qt.WindowModal)
                prog.setCancelButton(None)
                prog.setMinimumDuration(0)
                prog.show()

            def _on_imp_done(ok, err):
                imp_result[0], imp_result[1] = ok, err
                loop.quit()

            # Queued: the result is handled inside loop.exec(), so a fast thread can't quit() the loop before it runs
            imp_thread.import_finished.connect(_on_imp_done, Qt.QueuedConnection)
            imp_thread.start()
            loop.exec()
            imp_thread.wait(2000)
            if prog is not None:
                prog.close()
            if not imp_result[0]:
                raise RuntimeError(imp_result[1] or "Profile import failed")

            self.refresh_server_list(preferred_name=new_name)

            idx = self.server_selector.findText(new_name)
            if idx >= 0:
                self.server_selector.setCurrentIndex(idx)
            self.server_dir = new_dir
            self.load_server_properties()

            self.log(tx(f"[INFO] Client profile exported: {new_name}", f"[BİLGİ] İstemci profili aktarıldı: {new_name}"))

            if detected_loader == "fabric":
                self.log(
                    tx(f"[INFO] Fabric client profile detected. Installing Fabric server automatically... (Version: {auto_version})", f"[BİLGİ] Fabric istemci profili tespit edildi. Otomatik Fabric sunucusu kuruluyor... (Sürüm: {auto_version})")
                )
                dialog = ServerSoftwareDialog(self, self.server_dir, auto_software="Fabric (Mod)", auto_version=auto_version)
                installed = dialog.exec() == QDialog.Accepted
            elif detected_loader in ("forge", "neoforge"):
                loader_display = "Forge" if detected_loader == "forge" else "NeoForge"
                self.log(
                    tx(f"[INFO] {loader_display} client profile detected. Installing {loader_display} server automatically... (Version: {auto_version})", f"[BİLGİ] {loader_display} istemci profili tespit edildi. Otomatik {loader_display} sunucusu kuruluyor... (Sürüm: {auto_version})")
                )
                dialog = ServerSoftwareDialog(self, self.server_dir, auto_software=f"{loader_display} (Mod)", auto_version=auto_version)
                installed = dialog.exec() == QDialog.Accepted
            else:
                self.log(
                    tx(f"[INFO] Vanilla or external client profile detected. Opening server software selection... (Version: {auto_version})", f"[BİLGİ] Vanilla veya harici istemci profili tespit edildi. Sunucu yazılımı seçim ekranı açılıyor... (Sürüm: {auto_version})")
                )
                dialog = ServerSoftwareDialog(self, self.server_dir, auto_version=auto_version)
                installed = dialog.exec() == QDialog.Accepted
            if not installed:
                self._offer_discard_new_server(new_dir, new_name)
                return
            self.update_dashboard_cards()

        except Exception as e:
            self.log(tx(f"[ERROR] Error exporting profile: {e}", f"[HATA] Profil aktarılırken hata oluştu: {e}"))
            self._offer_discard_new_server(new_dir, new_name)

    def _offer_discard_new_server(self, new_dir, new_name):
        """Server software was not installed: offer to remove the folder just created."""
        if not os.path.isdir(new_dir):
            return
        real_target = os.path.realpath(new_dir)
        if not real_target.startswith(os.path.realpath(self.servers_dir) + os.sep):
            return
        reply = QMessageBox.question(
            self,
            tx("Server not installed", "Sunucu kurulmadı"),
            tx(f"The server software for '{new_name}' was not installed, so the server cannot start.\n"
               "Delete the half-created server folder?",
               f"'{new_name}' için sunucu yazılımı kurulmadı, bu yüzden sunucu başlatılamaz.\n"
               "Yarım oluşturulan sunucu klasörü silinsin mi?"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            if not delete_folder(real_target):
                raise OSError(tx("a file is in use", "bir dosya kullanımda"))
            if os.path.realpath(self.server_dir or "") == real_target:
                self.server_dir = ""
            self.refresh_server_list()
            self.log(tx(f"[INFO] Removed half-created server '{new_name}'.", f"[BİLGİ] Yarım oluşturulan '{new_name}' sunucusu silindi."))
        except Exception as e:
            self.log(tx(f"[ERROR] Could not delete '{new_name}': {e}", f"[HATA] '{new_name}' silinemedi: {e}"))


    def create_new_server(self, checked=False):
        from PySide6.QtWidgets import QInputDialog
        
        new_name, ok = QInputDialog.getText(
            self,
            tx("New Server", "Yeni Sunucu"),
            tx("New server folder name:", "Yeni sunucu klasörü adı:")
        )
        if ok and new_name.strip():
            clean_name = re.sub(r'[\\/*?:"<>|.]', '_', new_name.strip()).strip('_ ')
            if not clean_name:
                return
            new_dir = os.path.join(self.servers_dir, clean_name)
            if not os.path.realpath(new_dir).startswith(os.path.realpath(self.servers_dir) + os.sep):
                return
            if os.path.exists(new_dir):
                self.log(tx("[ERROR] A folder with this name already exists.", "[HATA] Bu isimde bir klasör zaten var."))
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
                    
                self.log(tx(f"[INFO] New server profile created: {new_dir}", f"[BİLGİ] Yeni sunucu profili oluşturuldu: {new_dir}"))
                self.log(tx("[INFO] Opening automatic software installer...", "[BİLGİ] Otomatik yazılım kurulum ekranı açılıyor..."))
                
                dialog = ServerSoftwareDialog(self, self.server_dir)
                if dialog.exec() != QDialog.Accepted:
                    self._offer_discard_new_server(new_dir, clean_name)
                    return
                self.update_dashboard_cards()
                
            except Exception as e:
                self.log(tx(f"[ERROR] Could not create folder: {e}", f"[HATA] Klasör oluşturulamadı: {e}"))

    def _on_ram_changed(self, ram_gb):
        if hasattr(self, "lbl_ram_alloc"):
            self.lbl_ram_alloc.setText(f"{ram_gb} GB")
        if not self.server_dir or not os.path.isdir(self.server_dir):
            return
        inst = self._get_server_instance()
        if ram_gb != inst.read_ram_gb():
            try:
                inst.write_ram_gb(ram_gb)
            except OSError as e:
                self.log(tx(f"[ERROR] Could not save the RAM amount: {e}", f"[HATA] RAM miktarı kaydedilemedi: {e}"))

    def load_server_properties(self):
        self.ram_spinbox.setValue(self._get_server_instance().read_ram_gb() if self.server_dir else ServerInstance.DEFAULT_RAM_GB)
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
        line1, _, line2 = props.motd.partition("\n")
        self.line_motd.setText(line1)
        self.line_motd2.setText(line2.replace("\n", " "))  # the game shows two lines
        self.spin_spawn_protection.setValue(props.spawn_protection)
        self.spin_sim_distance.setValue(props.simulation_distance)
        self.chk_crack.setChecked(not props.online_mode)
        self.chk_pvp.setChecked(props.pvp)
        self.refresh_list_preview()

    def _motd_text(self) -> str:
        return f"{self.line_motd.text()}\n{self.line_motd2.text()}".rstrip("\n")

    def refresh_list_preview(self):
        """Draw the server as the game's multiplayer list would show it."""
        icon = QPixmap()
        if self.server_dir:
            icon.loadFromData(self._icon_bytes())  # not QPixmap(path): it caches by path and would show the old icon
        self.btn_choose_icon.setEnabled(bool(self.server_dir))
        self.btn_remove_icon.setEnabled(not icon.isNull())
        if icon.isNull():
            icon = QPixmap(os.path.join(os.path.dirname(get_particles_dir()), "unknown_face.png"))
        ratio = self.devicePixelRatioF()
        icon = icon.scaled(self.lbl_list_icon.size() * ratio, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        icon.setDevicePixelRatio(ratio)
        self.lbl_list_icon.setPixmap(icon)
        self.lbl_list_name.setText(os.path.basename(self.server_dir) if self.server_dir else tx("No server selected", "Sunucu seçilmedi"))
        self.lbl_list_motd.setText(motd_to_html(self._motd_text()))
        self.lbl_list_players.setText(f"0/{self.spin_max_players.value()}")

    @staticmethod
    def _palette_icon() -> QIcon:
        pix = QPixmap(32, 32)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        font = QFont("Segoe UI")
        font.setPixelSize(24)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#E2E8F0"))
        painter.drawText(pix.rect().adjusted(0, -2, 0, -6), Qt.AlignCenter, "A")
        for i, code in enumerate("ceab"):
            painter.fillRect(2 + i * 7, 26, 7, 5, QColor(MOTD_COLORS[code]))
        painter.end()
        return QIcon(pix)

    def open_motd_palette(self, line):
        """Colours and styles for the selected part of a description line, or for all of it."""
        menu = QMenu(self)
        menu.setStyleSheet("QMenu { background-color: #111322; border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 8px; }")
        panel = QWidget()
        panel.setStyleSheet("background: transparent;")
        grid = QGridLayout(panel)
        grid.setContentsMargins(10, 8, 10, 10)
        grid.setSpacing(6)
        hint = QLabel(tx("Select a part to format only that part", "Yalnız bir kısmı için önce o kısmı seç"))
        hint.setStyleSheet("font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #94A3B8; border: none;")
        grid.addWidget(hint, 0, 0, 1, 8)

        def _add(code, name, row, column, span, text, qss):
            btn = QPushButton(text)
            btn.setFixedHeight(26)
            btn.setFocusPolicy(Qt.NoFocus)  # the field keeps its selection
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(name)
            btn.setAccessibleName(name)
            btn.setStyleSheet("QPushButton { min-width: 24px; padding: 0; border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 5px; "
                              f"font-family: 'Segoe UI', sans-serif; font-size: 13px; color: #E2E8F0; {qss} }}"
                              "QPushButton:hover { border: 1px solid #FFFFFF; }")
            btn.clicked.connect(lambda checked=False: self._format_motd_line(line, code))
            grid.addWidget(btn, row, column, 1, span)

        names = tx("Black,Dark blue,Dark green,Dark aqua,Dark red,Purple,Gold,Gray,Dark gray,Blue,Green,Aqua,Red,Pink,Yellow,White",
                   "Siyah,Koyu mavi,Koyu yeşil,Koyu turkuaz,Koyu kırmızı,Mor,Altın,Gri,Koyu gri,Mavi,Yeşil,Turkuaz,Kırmızı,Pembe,Sarı,Beyaz").split(",")
        for i, (code, color) in enumerate(MOTD_COLORS.items()):
            _add(code, names[i], 1 + i // 8, i % 8, 1, "", f"background-color: {color};")
        for i, (code, name, text) in enumerate((("l", tx("Bold", "Kalın"), tx("B", "K")), ("o", tx("Italic", "Eğik"), tx("I", "E")),
                                                ("n", tx("Underline", "Altı çizili"), tx("U", "A")),
                                                ("m", tx("Strikethrough", "Üstü çizili"), tx("S", "Ü")))):
            _add(code, name, 3, i, 1, text, f"background-color: #171A2B; {MOTD_STYLES[code]};")
        _add("r", tx("Remove colour and style", "Rengi ve biçimi kaldır"), 3, 4, 4, tx("Clear", "Temizle"), "background-color: #171A2B;")

        action = QWidgetAction(menu)
        action.setDefaultWidget(panel)
        menu.addAction(action)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(line.mapToGlobal(QPoint(line.width() - menu.sizeHint().width(), line.height() + 4)))  # stays open: a colour and a style can be picked together

    @staticmethod
    def _format_motd_line(line, code):
        start = line.selectionStart()
        end = start + len(line.selectedText()) if start >= 0 else -1
        text, first, last = format_motd(line.text(), start, end, code)
        whole = start < 0
        line.selectAll()
        line.insert(text)  # not setText: Ctrl+Z keeps working
        if whole:
            line.setCursorPosition(len(text))
        else:
            line.setSelection(first, last - first)

    def _icon_bytes(self) -> bytes:
        try:
            with open(self._get_server_instance().icon_path, "rb") as f:
                return f.read()
        except OSError:
            return b""

    def choose_server_icon(self):
        if not self.server_dir or self._backup_in_progress():
            return
        path, _ = QFileDialog.getOpenFileName(self, tx("Choose Server Icon", "Sunucu Simgesi Seç"), "",
                                              tx("Images", "Görseller") + " (*.png *.jpg *.jpeg *.webp *.bmp *.gif)")
        if not path:
            return
        try:
            saved = self._get_server_instance().write_icon(path)
        except OSError as e:
            QMessageBox.warning(self, tx("Save failed", "Kaydedilemedi"), str(e))
            return
        if not saved:
            QMessageBox.warning(self, tx("Save failed", "Kaydedilemedi"),
                                tx("This file could not be read as a picture.", "Bu dosya resim olarak okunamadı."))
            return
        self._on_icon_changed(tx("[INFO] Server icon saved.", "[BİLGİ] Sunucu simgesi kaydedildi."))

    def remove_server_icon(self):
        if not self.server_dir or self._backup_in_progress():
            return
        try:
            os.remove(self._get_server_instance().icon_path)
        except FileNotFoundError:
            pass
        except OSError as e:
            QMessageBox.warning(self, tx("Could not remove", "Kaldırılamadı"), str(e))
            return
        self._on_icon_changed(tx("[INFO] Server icon removed.", "[BİLGİ] Sunucu simgesi kaldırıldı."))

    def _on_icon_changed(self, message):
        self.refresh_list_preview()
        self.log(message)
        if self.server_thread and self.server_thread.is_running:
            self._flash_save_button(tx("Icon changed — restart to apply", "Simge değişti — uygulamak için yeniden başlat"))
        else:  # names the icon: the text fields still need the save button
            self._flash_save_button(tx("Icon changed ✓", "Simge değişti ✓"))

    def save_server_properties(self):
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
            motd=self._motd_text(),
            spawn_protection=self.spin_spawn_protection.value(),
            simulation_distance=self.spin_sim_distance.value(),
            server_port=current.server_port,
        )
        if (
            getattr(self, "_last_saved_props", None) == (self.server_dir, props)
            and props == current
            and os.path.exists(os.path.join(self.server_dir, "server.properties"))
        ):
            self._flash_save_button(tx("No changes", "Değişiklik yok"))
            return
        try:
            inst.write_properties(props)
        except (OSError, UnicodeError) as e:
            self.log(tx(f"[ERROR] Could not save settings: {e}", f"[HATA] Ayarlar kaydedilemedi: {e}"))
            QMessageBox.warning(self, tx("Save failed", "Kaydedilemedi"), str(e))
            return
        self._last_saved_props = (self.server_dir, props)
        self.log(tx("[INFO] Settings saved.", "[BİLGİ] Ayarlar kaydedildi."))
        running = bool(self.server_thread and self.server_thread.is_running)
        self._flash_save_button(tx("Saved — restart to apply", "Kaydedildi — uygulamak için yeniden başlat")
                                if running else tx("Saved ✓", "Kaydedildi ✓"))
        self.update_dashboard_cards()

    def _flash_save_button(self, text):
        """The save button lives on the Settings tab, the log on Console; show the result where the click was."""
        btn = getattr(self, "btn_save_settings", None)
        if btn is None:
            return
        btn.setText(text)
        timer = getattr(self, "_save_flash_timer", None)
        if timer is None:  # one timer, restarted per click, so a second save isn't wiped early
            from PySide6.QtCore import QTimer
            timer = self._save_flash_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: btn.setText(tx("Save Settings", "Ayarları Kaydet")))
        timer.start(2500)

    def refresh_backup_list(self):
        self.backup_list.clear()
        if not self.server_dir: return
        for file in BackupManager.list_backups(self.server_dir):
            self.backup_list.addItem(file)
        self.update_dashboard_cards()

    def _backup_in_progress(self) -> bool:
        """True (and says so) while this server's files are being zipped: changing them now would spoil the backup."""
        if not self.server_dir or getattr(self, "_archiving_dir", None) != self.server_dir:
            return False
        QMessageBox.information(self, tx("Backup in progress", "Yedek alınıyor"),
                                tx("This server is being backed up. Try again when the backup file is ready.",
                                   "Bu sunucunun yedeği alınıyor. Yedek dosyası hazır olunca tekrar deneyin."))
        return True

    def _on_archive_done(self):
        self._archiving_dir = None

    def take_backup(self, checked=False):
        if not self.server_dir: return
        lang = getattr(self, "lang", "tr")
        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass
        self.btn_take_backup.setEnabled(False)
        self.log(tx("[INFO] Starting backup...", "[BİLGİ] Yedekleme başlatılıyor..."))
        
        if not hasattr(self, '_api_threads'): self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]
        
        # Progress Dialog
        from PySide6.QtWidgets import QProgressDialog
        self._backup_progress = QProgressDialog(
            tx("Preparing backup...", "Yedekleme hazırlanıyor..."),
            None, 0, 100, self
        )
        self._backup_progress.setWindowTitle(tx("Backup Operation", "Yedekleme İşlemi"))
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
        thread.archive_done.connect(self._on_archive_done)
        thread.backup_finished.connect(self.on_backup_finished)
        self._archiving_dir = self.server_dir
        thread.start()

    def on_backup_finished(self, success, message):
        self._archiving_dir = None
        self.btn_take_backup.setEnabled(True)
        if hasattr(self, '_backup_progress') and self._backup_progress:
            self._backup_progress.setValue(100)
            self._backup_progress.close()
            self._backup_progress = None
        if success:
            try:
                SoundManager.get_instance().play_levelup()
            except Exception:
                pass
            self.log(tx(f"[INFO] {message}", f"[BİLGİ] {message}"))
            self.refresh_backup_list()
        else:
            try:
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            self.log(tx(f"[ERROR] {message}", f"[HATA] {message}"))

    def restore_backup(self):
        if not self.server_dir or self._backup_in_progress(): return
        lang = getattr(self, "lang", "tr")
        if self.server_thread and (self.server_thread.isRunning() or getattr(self.server_thread, 'is_running', False)):
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("Cannot restore backup while the server is running. Please stop the server first.", "Sunucu çalışırken yedek geri yüklenemez. Lütfen önce sunucuyu durdurun.")
            )
            return

        if self._get_server_instance().is_world_locked():
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("Server world files are currently in use by another process. Please wait for the server to fully shut down.", "Sunucu dünya dosyaları başka bir işlem tarafından kilitlenmiş. Lütfen sunucunun tamamen kapanmasını bekleyin.")
            )
            return
            
        selected = self.backup_list.currentItem()
        if not selected:
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("Please select a backup to restore.", "Lütfen geri yüklenecek bir yedek seçin.")
            )
            return
        
        reply = QMessageBox.question(
            self,
            tx("Confirm", "Onay"),
            tx("The selected backup will be restored. The current world, mods and settings will be replaced by the ones in the backup. Are you sure?", "Seçilen yedek geri yüklenecek. Şu anki dünya, modlar ve ayarlar yedektekilerle değiştirilecek. Emin misiniz?"),
            QMessageBox.Yes | QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            try:
                SoundManager.get_instance().play_click()
            except Exception:
                pass
            self.btn_restore_backup.setEnabled(False)
            self._set_restore_lock(True)  # starting/switching/deleting mid-extract would corrupt the world
            self.log(tx(f"[INFO] Restoring {selected.text()}...", f"[BİLGİ] {selected.text()} geri yükleniyor..."))
            
            if not hasattr(self, '_api_threads'): self._api_threads = []
            self._api_threads = [t for t in self._api_threads if t.isRunning()]
            
            zip_path = os.path.join(self.server_dir, "backups", selected.text())
            thread = RestoreThread(self.server_dir, zip_path, lang=lang)
            self._api_threads.append(thread)
            thread.restore_finished.connect(self.on_restore_finished)
            thread.start()

    def delete_backup(self):
        if not self.server_dir:
            return
        selected = self.backup_list.currentItem()
        if not selected:
            QMessageBox.information(
                self,
                tx("No backup selected", "Yedek seçilmedi"),
                tx("Please select a backup to delete.", "Lütfen silinecek bir yedek seçin."),
            )
            return

        filename = selected.text().strip()
        backups_dir = os.path.join(self.server_dir, "backups")
        real_backups_dir = os.path.realpath(backups_dir)
        real_target = os.path.realpath(os.path.join(backups_dir, filename))
        in_backups = os.path.normcase(real_target).startswith(os.path.normcase(real_backups_dir + os.sep))
        if not in_backups or not real_target.lower().endswith(".zip") or not os.path.isfile(real_target):
            QMessageBox.warning(
                self,
                tx("Security Warning", "Güvenlik Uyarısı"),
                tx(
                    "Selected backup file is invalid or outside the backups folder.",
                    "Seçilen yedek dosyası geçersiz veya yedekler klasörü dışında.",
                ),
            )
            return

        reply = QMessageBox.question(
            self,
            tx("Delete Backup", "Yedeği Sil"),
            tx(
                f"Delete backup '{filename}' permanently? This action cannot be undone.",
                f"'{filename}' yedeği kalıcı olarak silinsin mi? Bu işlem geri alınamaz.",
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        try:
            os.remove(real_target)
            try:
                SoundManager.get_instance().play_break()
            except Exception:
                pass
            self.log(tx(f"[INFO] Backup deleted: {filename}", f"[BİLGİ] Yedek silindi: {filename}"))
            self.refresh_backup_list()
        except OSError as e:
            self.log(tx(f"[ERROR] Could not delete backup: {e}", f"[HATA] Yedek silinemedi: {e}"))
            QMessageBox.warning(
                self,
                tx("Error", "Hata"),
                tx(f"Could not delete backup:\n{e}", f"Yedek silinemedi:\n{e}"),
            )

    def _set_restore_lock(self, locked):
        for name in ("btn_start", "server_selector", "btn_delete_server", "btn_take_backup", "btn_delete_backup",
                     "btn_change_software", "btn_new_server", "btn_import_profile", "btn_save_settings",
                     "btn_download_mod", "btn_join_pack", "btn_remove_installed_mod"):
            w = getattr(self, name, None)
            if w is not None:
                w.setEnabled(not locked and (bool(self.server_dir) or name in ("btn_new_server", "btn_import_profile", "server_selector")))

    def on_restore_finished(self, success, message):
        self.btn_restore_backup.setEnabled(True)
        self._set_restore_lock(False)
        if success:
            try:
                SoundManager.get_instance().play_levelup()
            except Exception:
                pass
            self.log(tx(f"[INFO] {message}", f"[BİLGİ] {message}"))
            # The archive may have restored server.properties, mods and player files
            self.load_server_properties()
            self.refresh_installed_mods_list()
            self.refresh_player_list()
            self.update_dashboard_cards()
            QMessageBox.information(self, tx("Restore complete", "Geri yükleme tamamlandı"), message)
        else:
            try:
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            self.log(tx(f"[ERROR] {message}", f"[HATA] {message}"))
            QMessageBox.warning(self, tx("Restore failed", "Geri yükleme başarısız"), message)

    def search_modrinth(self):
        if not self.btn_search_mod.isEnabled(): return
        query = self.mod_search_input.text().strip()
        if not query: return
        
        project_type = "mod" if self.mod_type_combo.currentText() == "Mod" else "plugin"
        self.btn_search_mod.setEnabled(False)
        self.lbl_mod_status.setText(tx("Searching...", "Aranıyor..."))
        self.mod_result_list.clear()
        
        if not hasattr(self, '_api_threads'): self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]
        
        loader, version = detect_server_loader_and_version(self.server_dir)
        thread = ModrinthSearchThread(query, project_type, game_version=version, loader=loader)
        self._api_threads.append(thread)
        thread.search_finished.connect(self.on_search_finished)
        thread.start()

    def on_search_finished(self, results):
        self.btn_search_mod.setEnabled(True)
        if results is None:
            self.lbl_mod_status.setText(tx("Could not reach Modrinth. Check your internet connection.",
                                           "Modrinth'e ulaşılamadı. İnternet bağlantını kontrol et."))
            return
        if not results:
            self.lbl_mod_status.setText(tx("No results found.", "Sonuç bulunamadı."))
            return
        
        self.lbl_mod_status.setText(tx(f"{len(results)} results found.", f"{len(results)} sonuç bulundu."))
        for item in results:
            title = item.get("title", tx("Untitled", "İsimsiz"))
            author = item.get("author", tx("Unknown", "Bilinmiyor"))
            desc = item.get("description", "")
            project_id = item.get("project_id", "")
            
            display_text = f"{title} ({author}) - {desc}"
            list_item = QListWidgetItem(display_text)
            list_item.setData(Qt.UserRole, project_id)
            self.mod_result_list.addItem(list_item)

    def download_modrinth_project(self):
        if not self.server_dir or self._backup_in_progress(): return
        lang = getattr(self, "lang", "tr")
        selected = self.mod_result_list.currentItem()
        if not selected:
            try:
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx("Please select a mod/plugin to download.", "Lütfen indirilecek modu/eklentiyi seçin.")
            )
            return
            
        try:
            SoundManager.get_instance().play_click()
        except Exception:
            pass
            
        project_id = selected.data(Qt.UserRole)
        project_type = "mod" if self.mod_type_combo.currentText() == "Mod" else "plugin"
        
        self.btn_download_mod.setEnabled(False)
        proj_title = selected.text().split(' (')[0]
        self.lbl_mod_status.setText(tx(f"Downloading {proj_title}...", f"{proj_title} indiriliyor..."))
        
        if not hasattr(self, '_api_threads'): self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]
        
        loader, version = detect_server_loader_and_version(self.server_dir)
        thread = ModrinthDownloadThread(project_id, self.server_dir, project_type, game_version=version, loader=loader, lang=lang)
        self._api_threads.append(thread)
        thread.download_finished.connect(self.on_download_finished)
        thread.start()

    def on_download_finished(self, success, message):
        self.btn_download_mod.setEnabled(True)
        if success:
            try:
                SoundManager.get_instance().play_levelup()
            except Exception:
                pass
            note = message.partition("\n")[2]  # a warning, or the required mods that came along
            self.lbl_mod_status.setText(" ".join([tx("Download completed!", "İndirme tamamlandı!"), *note.split()]))
            self.log(tx(f"[INFO] {message}", f"[BİLGİ] {message}"))
            self.refresh_installed_mods_list()
            self.update_dashboard_cards()
        else:
            try:
                SoundManager.get_instance().play_error()
            except Exception:
                pass
            self.lbl_mod_status.setText(" ".join([tx("Download failed!", "İndirme başarısız!"), *message.split()]))
            self.log(tx(f"[ERROR] {message}", f"[HATA] {message}"))

    def _installed_mod_files(self) -> list[str]:
        """Jars in mods/ and plugins/: a Purpur server made from a profile or from Fabric has both folders."""
        found = []
        for sub in ("mods", "plugins"):
            folder = os.path.join(self.server_dir or "", sub)
            if self.server_dir and os.path.isdir(folder):
                found += [p for f in os.listdir(folder) if f.lower().endswith((".jar", ".jar.disabled"))
                          and os.path.isfile(p := os.path.join(folder, f))]
        return sorted(found, key=lambda p: os.path.basename(p).lower())

    def refresh_installed_mods_list(self):
        if not hasattr(self, "installed_mod_list"):
            return
        self.installed_mod_list.clear()
        try:
            entries = self._installed_mod_files()
        except OSError:
            entries = []
        from urllib.parse import unquote
        for path in entries:
            fname = os.path.basename(path)
            disabled = fname.lower().endswith(".disabled")
            # CurseForge/Modrinth downloads keep URL escapes (%5B, %20) in file names
            shown = unquote(fname[:-len(".jar.disabled")] if disabled else fname[:-len(".jar")])
            if disabled:
                shown += "  " + tx("(disabled)", "(kapalı)")
            item = QListWidgetItem(shown)
            item.setToolTip(fname)
            item.setData(Qt.UserRole, path)
            self.installed_mod_list.addItem(item)
        if hasattr(self, "lbl_installed_mods_title"):
            self.lbl_installed_mods_title.setText(
                f"{tx('Installed Mods / Plugins', 'Yüklü Modlar / Eklentiler')} ({len(entries)})")

    def open_installed_mods_folder(self):
        if not self.server_dir or not os.path.isdir(self.server_dir):
            return
        files = self._installed_mod_files()
        target = os.path.dirname(files[0]) if files else next(
            (d for d in (os.path.join(self.server_dir, s) for s in ("mods", "plugins")) if os.path.isdir(d)), self.server_dir)
        from ui_components import safe_open_path
        safe_open_path(target)

    def remove_installed_mod(self):
        if not self.server_dir:
            return
        th = getattr(self, "server_thread", None)
        if th and (getattr(th, "is_running", False) or (hasattr(th, "isRunning") and th.isRunning())):
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx(
                    "Cannot remove mods/plugins while the server is running. Please stop the server first.",
                    "Sunucu çalışırken mod/eklenti kaldırılamaz. Lütfen önce sunucuyu durdurun.",
                ),
            )
            return

        selected = self.installed_mod_list.currentItem()
        if not selected:
            QMessageBox.information(
                self,
                tx("No mod selected", "Mod seçilmedi"),
                tx(
                    "Please select an installed mod or plugin to remove.",
                    "Lütfen kaldırılacak yüklü bir mod veya eklenti seçin.",
                ),
            )
            return

        filename = selected.text().strip()
        real_target = os.path.realpath(selected.data(Qt.UserRole) or "")
        in_dir = any(
            os.path.normcase(real_target).startswith(os.path.normcase(os.path.realpath(os.path.join(self.server_dir, s)) + os.sep))
            for s in ("mods", "plugins"))
        if not in_dir or not real_target.lower().endswith((".jar", ".jar.disabled")) or not os.path.isfile(real_target):
            QMessageBox.warning(
                self,
                tx("Security Warning", "Güvenlik Uyarısı"),
                tx(
                    "Selected file is invalid or outside the mods/plugins folder.",
                    "Seçilen dosya geçersiz veya mods/plugins klasörü dışında.",
                ),
            )
            return

        reply = QMessageBox.question(
            self,
            tx("Remove Mod / Plugin", "Modu / Eklentiyi Kaldır"),
            tx(
                f"Remove '{filename}' from this server? This action cannot be undone.",
                f"'{filename}' bu sunucudan kaldırılsın mı? Bu işlem geri alınamaz.",
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        try:
            os.remove(real_target)
            try:
                SoundManager.get_instance().play_break()
            except Exception:
                pass
            self.log(tx(f"[INFO] Mod/plugin removed: {filename}", f"[BİLGİ] Mod/eklenti kaldırıldı: {filename}"))
            self.refresh_installed_mods_list()
            self.update_dashboard_cards()
        except OSError as e:
            self.log(tx(f"[ERROR] Could not remove mod/plugin: {e}", f"[HATA] Mod/eklenti kaldırılamadı: {e}"))
            QMessageBox.warning(
                self,
                tx("Error", "Hata"),
                tx(f"Could not remove mod/plugin:\n{e}", f"Mod/eklenti kaldırılamadı:\n{e}"),
            )

    def open_software_dialog(self):
        if not self.server_dir:
            self.log(tx("[ERROR] Please select or create a server first.", "[HATA] Lütfen önce bir sunucu seçin veya oluşturun."))
            return
        if self._backup_in_progress():
            return

        dialog = ServerSoftwareDialog(self, self.server_dir)
        dialog.exec()
        self.update_dashboard_cards()

    def open_server_folder(self):
        if not self.server_dir or not os.path.exists(self.server_dir):
            self.log(tx("[ERROR] Please select or create a server first.", "[HATA] Lütfen önce bir sunucu seçin veya oluşturun."))
            return
        from ui_components import safe_open_path
        if not safe_open_path(self.server_dir):
            return
        self.log(
            tx("[INFO] Server folder opened. You can drag mods into 'mods' and plugins into 'plugins'.", "[BİLGİ] Sunucu klasörü açıldı. Modlarınızı 'mods', eklentilerinizi 'plugins' klasörüne sürükleyebilirsiniz.")
        )
