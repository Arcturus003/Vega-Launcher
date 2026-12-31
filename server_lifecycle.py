import json
import os
import time
from dataclasses import asdict
from typing import Optional
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QMessageBox
import playit_agent
from mc_versions import parse_mc_semver
from runtime_provisioner import RuntimeProvisioner
from server_downloader import ServerSoftwareDialog
from server_thread import MinecraftServerThread
from sound_manager import ui_sound
from server_process_coordinator import ServerProcessCoordinator
from server_net import UpnpMapping, UpnpWorkerThread, close_port_upnp, UPNP_TIMEOUT_SEC
from i18n import tx

class ServerLifecycleMixin:
    def _detect_tps_support(self) -> bool:
        """Detect Paper/Purpur/Spigot-family servers that support the `tps` command."""
        sdir = getattr(self, "server_dir", "") or ""
        if not sdir or not os.path.isdir(sdir):
            return False
        bukkit_markers = (
            os.path.join(sdir, "spigot.yml"),
            os.path.join(sdir, "bukkit.yml"),
            os.path.join(sdir, "paper.yml"),
            os.path.join(sdir, "purpur.yml"),
            os.path.join(sdir, "config", "paper-global.yml"),
            os.path.join(sdir, "config", "paper-world-defaults.yml"),
        )
        if any(os.path.exists(p) for p in bukkit_markers):
            return True
        has_plugins = os.path.isdir(os.path.join(sdir, "plugins"))
        has_modloader = any(
            os.path.exists(p) for p in (
                os.path.join(sdir, "libraries", "net", "minecraftforge"),
                os.path.join(sdir, "libraries", "net", "neoforged"),
                os.path.join(sdir, "fabric-server-launch.jar"),
                os.path.join(sdir, ".fabric"),
            )
        )
        return has_plugins and not has_modloader

    def _has_playit(self) -> bool:
        """A Playit mod or plugin from an older launcher version or the user: a second tunnel would only confuse."""
        for sub in ("mods", "plugins"):
            d = os.path.join(self.server_dir, sub)
            if os.path.isdir(d) and any("playit" in n.lower() for n in os.listdir(d)):
                return True
        return False

    def _playit_folder(self) -> str:
        return os.path.join(os.path.dirname(self.servers_dir), "playit")

    def _is_open_door(self) -> bool:
        """Any name may join and nobody checks who it is."""
        from join_pack import read_server_properties
        props = read_server_properties(self.server_dir)
        return props.get("online-mode", "true").lower() == "false" and props.get("white-list", "false").lower() != "true"

    def _refuse_log4j_hole(self) -> bool:
        """True, with the reason in the console, for a server that must not be reachable from the internet."""
        if self._get_server_instance().has_log4j_hole():
            self.log(tx("[WARNING] No internet address: this Forge version has a known security hole (Log4Shell) that lets anyone who "
                        "can reach the server run programs on your computer. Install the newest Forge for this Minecraft version with "
                        "'Change Software'. Old Minecraft versions may have no fixed Forge.",
                        "[UYARI] İnternet adresi yok: bu Forge sürümünde bilinen bir güvenlik açığı (Log4Shell) var, sunucuya ulaşabilen "
                        "herkes bilgisayarında program çalıştırabilir. 'Yazılım Değiştir' ile bu Minecraft sürümünün en yeni Forge'unu "
                        "kur. Çok eski Minecraft sürümlerinde düzeltilmiş Forge olmayabilir."))
            return True
        return False

    def _accept_open_door(self, question: str, title: str = "") -> bool:
        """Asked once per server while the server stays reachable, so a restart does not ask again."""
        if not self._is_open_door() or self._open_door_ok_for == self.server_dir:
            return True
        if QMessageBox.warning(self, title or tx("Open port (UPnP)", "Port aç (UPnP)"), playit_agent.open_door_warning() + "\n\n" + question,
                               QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        self._open_door_ok_for = self.server_dir
        return True

    def _allow_start_with_open_port(self) -> bool:
        """The router port may have been opened for another server, or before this one's settings changed."""
        inst = self._get_server_instance()
        if self._upnp_busy:
            if not inst.has_log4j_hole() and (not self._is_open_door() or self._open_door_ok_for == self.server_dir):
                return True
            self.log(tx("[WARNING] The server was not started: the router port is being changed right now. Try again in a few seconds.",
                        "[UYARI] Sunucu başlatılmadı: modem portu şu an değiştiriliyor. Birkaç saniye sonra yeniden dene."))
            return False
        mapping = self._active_upnp_mapping
        if mapping is None or str(mapping.port) != str(inst.read_properties().server_port).strip():
            return True
        if self._refuse_log4j_hole():
            self.toggle_upnp_port()
            self.log(tx("[WARNING] The server was not started: its port is open to the internet and is being closed. "
                        "Start it again when the port is closed.",
                        "[UYARI] Sunucu başlatılmadı: portu internete açık, şimdi kapatılıyor. Port kapanınca yeniden başlat."))
            return False
        if not self._accept_open_door(tx("The router port is still open. Keep it open for this server?",
                                         "Modem portu hâlâ açık. Bu sunucu için de açık kalsın mı?")):
            self.toggle_upnp_port()
        return True

    def _allow_playit_agent(self) -> bool:
        if self._refuse_log4j_hole():
            return False
        if playit_agent.ask_consent(self, self._playit_folder(), self.server_dir, self._is_open_door()):
            return True
        self.log(tx("[INFO] No internet address: Playit is not allowed for this server. Friends on your network can still join with "
                    "your local IP. To be asked again, use the Playit button in Settings > Storage & Updates.",
                    "[BİLGİ] İnternet adresi yok: Playit'e bu sunucu için izin verilmedi. Aynı ağdaki arkadaşların yerel IP adresinle "
                    "yine bağlanabilir. Yeniden sorulması için Ayarlar > Depolama & Güncelleme bölümündeki Playit düğmesini kullan."))
        return False

    def _start_playit_agent(self) -> None:
        self._playit_thread = playit_agent.PlayitAgentThread(
            self._playit_folder(), int(self._get_server_instance().read_properties().server_port), getattr(self, "lang", "tr"))
        self._api_threads.append(self._playit_thread)
        self._playit_thread.log_ready.connect(self.log)
        self._playit_thread.address_ready.connect(self._on_playit_address)
        self._playit_thread.start()

    def _on_playit_address(self, address: str) -> None:
        self._detected_tunnel_addr = address
        self.update_dashboard_cards()
        self.log(tx(f"[SYSTEM] Address for your friends: {address} (it can take a minute to work)",
                    f"[SİSTEM] Arkadaşlarının bağlanacağı adres: {address} (çalışması bir dakika sürebilir)"))
        if self._is_open_door():
            self.log(tx("[WARNING] ", "[UYARI] ") + playit_agent.open_door_warning())

    def start_server(self):
        if self._backup_in_progress():
            return
        self._user_stopped = False
        if not os.path.exists(self.server_dir):
            self.log(tx(f"[ERROR] Server folder not found: {self.server_dir}", f"[HATA] Sunucu klasörü bulunamadı: {self.server_dir}"))
            return

        self._pending_sync_client_path = None
        try:
            store = self._get_profile_store()
            server_name = os.path.basename(self.server_dir)
            inst = self._get_server_instance()
            tied_id = inst.read_profile_id()
            profile_id, matched_profile = store.find_client_profile_for_server(server_name, tied_id)
            if matched_profile:
                sync = self._follow_profile_version(store, matched_profile)
                if sync is None:
                    return
                self._pending_sync_client_path = (matched_profile.get("path", "") or None) if sync else None
                if not tied_id:
                    inst.write_profile_id(profile_id)
            elif tied_id:
                self.log(tx("[WARNING] The profile this server was made from no longer exists, so its mods are not synced. "
                            "To tie the server to a profile by name again, delete vega_server.json in the server folder.",
                            "[UYARI] Bu sunucunun bağlı olduğu profil artık yok, bu yüzden modlar eşitlenmiyor. "
                            "Sunucuyu yeniden adıyla bir profile bağlamak için sunucu klasöründeki vega_server.json dosyasını silin."))
        except Exception as e:
            self.log(tx(f"[ERROR] Profile sync read error: {e}", f"[HATA] Profil senkronizasyon okuma hatası: {e}"))

        self._do_start_server()

    def _follow_profile_version(self, store, profile) -> Optional[bool]:
        """A pack update can move the profile to a newer Minecraft version, and its new mods stop this server's old engine
        from starting. True: copy the profile's mods; False: start with the server's own; None: do not start."""
        server = RuntimeProvisioner.active_server_engine(self.server_dir)
        wanted = RuntimeProvisioner.detect_client_runtime(profile)
        label = {"fabric": "Fabric", "quilt": "Fabric", "forge": "Forge", "neoforge": "NeoForge"}.get(wanted.loader)
        if (not label or not (profile.get("version") or profile.get("game_version"))
                or not server or not server.mc_version or server.loader not in ("fabric", "forge", "neoforge")
                or parse_mc_semver(wanted.mc_version) <= parse_mc_semver(server.mc_version)
                # the import may have chosen the version of the mods over the profile's own record
                or RuntimeProvisioner.guess_mc_version_from_mods(os.path.join(profile.get("path") or "", "mods")) == server.mc_version):
            return True
        old, new = server.mc_version, wanted.mc_version
        answer = QMessageBox.question(
            self, tx("The modpack has a new Minecraft version", "Modpaketi yeni Minecraft sürümüne geçmiş"),
            tx(f"The profile now uses Minecraft {new}, but this server runs {old}. Players with the updated pack cannot join it.\n\n"
               f"Yes: update the server to {new} and copy the new mods. The world is converted and cannot go back, so take a backup first.\n"
               f"No: start with the old version and the server's current mods.\n"
               f"Cancel: do not start.",
               f"Profil artık Minecraft {new} kullanıyor, bu sunucu ise {old}. Paketi güncelleyen oyuncular sunucuya giremez.\n\n"
               f"Evet: sunucuyu {new} sürümüne geçir ve yeni modları kopyala. Dünya dönüştürülür ve geri alınamaz, önce yedek al.\n"
               f"Hayır: eski sürümle ve sunucudaki modlarla başlat.\n"
               f"İptal: başlatma."),
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer != QMessageBox.Yes:
            return False if answer == QMessageBox.No else None
        dialog = ServerSoftwareDialog(self, self.server_dir, auto_software=f"{label} (Mod)", auto_version=new,
                                      profile_engine=store._launchable_version(profile, store.mc_dir))
        if dialog.exec() == QDialog.Accepted:
            return True
        self.log(tx("[ERROR] The server was not started: its software could not be updated.",
                    "[HATA] Sunucu başlatılmadı: yazılımı güncellenemedi."))
        return None

    def _do_start_server(self):
        inst = self._get_server_instance()
        if not inst.has_launch_artifact():
            self.log(
                tx("[ERROR] Launch file not found (server.jar or run.bat).", "[HATA] Başlatma dosyası bulunamadı (server.jar veya run.bat).")
            )
            self.log(
                tx("[INFO] Please install the server engine first using 'Change Software'.", "[BİLGİ] Lütfen önce 'Yazılım Değiştir' ile sunucu motorunu kurun.")
            )
            return

        if not inst.eula_accepted():
            answer = QMessageBox.question(
                self, tx("Minecraft EULA", "Minecraft Sözleşmesi"),
                tx("To run a server you must agree to the "
                   "<a href='https://aka.ms/MinecraftEULA'>Minecraft End User License Agreement (EULA)</a>.<br><br>Do you agree?",
                   "Sunucu çalıştırmak için "
                   "<a href='https://aka.ms/MinecraftEULA'>Minecraft Son Kullanıcı Lisans Sözleşmesi'ni (EULA)</a> "
                   "kabul etmen gerekir.<br><br>Kabul ediyor musun?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                self.log(tx("[INFO] The server was not started: the Minecraft EULA was not accepted.",
                            "[BİLGİ] Sunucu başlatılmadı: Minecraft sözleşmesi kabul edilmedi."))
                return
        try:
            if not inst.eula_accepted():
                inst.accept_eula()
            # Zero-restart first launch: ensure server.properties exists before launching
            inst.ensure_boot_ready()
        except OSError as e:
            self.log(tx(f"[ERROR] The server was not started: a file in its folder could not be written. {e}",
                        f"[HATA] Sunucu başlatılmadı: klasöründeki bir dosyaya yazılamadı. {e}"))
            return
        if not self._allow_start_with_open_port():
            return
        has_playit = self._has_playit()
        if has_playit and self._refuse_log4j_hole():  # that mod opens its own tunnel as soon as the server runs
            self.log(tx("[ERROR] The server was not started: the Playit mod in its folder would open it to the internet. Remove that "
                        "mod or install a fixed Forge, then start again.",
                        "[HATA] Sunucu başlatılmadı: klasöründeki Playit modu onu internete açar. Bu modu kaldır veya düzeltilmiş "
                        "bir Forge kur, sonra yeniden başlat."))
            return
        if has_playit and not self._accept_open_door(
                tx("The Playit mod in this server's folder opens it to the internet. Start the server anyway?",
                   "Bu sunucunun klasöründeki Playit modu onu internete açar. Sunucu yine de başlatılsın mı?"), title="Playit"):
            self.log(tx("[INFO] The server was not started.", "[BİLGİ] Sunucu başlatılmadı."))
            return
        use_playit_agent = not has_playit and self._allow_playit_agent()

        self.log(tx("[INFO] Starting server...", "[BİLGİ] Sunucu başlatılıyor..."))
        if hasattr(self, 'lbl_server_status'):
            self.lbl_server_status.setText(tx("🟡 Status: Starting...", "🟡 Durum: Başlatılıyor..."))
            self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #DAA520; margin-top: 10px; margin-bottom: 10px;")
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        if hasattr(self, "btn_restart"):
            self.btn_restart.setEnabled(True)
        self.btn_stop.setText(tx("Stop Server", "Sunucuyu Durdur"))
        self.ram_spinbox.setEnabled(False)
        self.server_selector.setEnabled(False)
        self.btn_new_server.setEnabled(False)
        self.btn_change_software.setEnabled(False)
        self.btn_import_profile.setEnabled(False)
        self.btn_delete_server.setEnabled(False)
        
        # Thread Garbage Collection rule
        if hasattr(self, '_api_threads'):
            self._api_threads = [t for t in self._api_threads if t.isRunning()]
        else:
            self._api_threads = []
            
        configured_java = (self._get_profile_store().get_setting("java_path", "") or "").strip() or None
        if not hasattr(self, 'process_coordinator'):
            self.process_coordinator = ServerProcessCoordinator(parser=self.console_parser)
        sync_client_path = getattr(self, "_pending_sync_client_path", None)
        self._pending_sync_client_path = None
        self.server_thread = MinecraftServerThread(
            server_dir=self.server_dir,
            ram_gb=self.ram_spinbox.value(),
            jar_name="server.jar",
            java_path=configured_java,
            parent=None,
            lang=getattr(self, "lang", "tr"),
            coordinator=self.process_coordinator,
            sync_client_path=sync_client_path,
        )
        self._api_threads.append(self.server_thread)
        self.process_coordinator.attach_thread(self.server_thread)
        
        self.server_thread.log_ready.connect(self.log)
        self.server_thread.server_stopped.connect(self.on_server_stopped)
        self.server_thread.restarting.connect(self.on_server_restarting)
        self.server_thread.player_joined.connect(self.on_player_joined)
        self.server_thread.player_left.connect(self.on_player_left)
        
        self._server_is_online = False
        self._last_tps_value = None
        self._overload_events = []
        self._pending_silent_tps_until = 0.0
        self._supports_tps_cmd = self._detect_tps_support()
        if hasattr(self, "_tps_timer") and self._tps_timer.isActive():
            self._tps_timer.stop()
        if hasattr(self, "_update_tps_card"):
            self._update_tps_card()

        self._resource_widget.setVisible(True)
        self._resource_timer.start()
        
        ui_sound("beacon_activate")
        self.server_thread.start()
        if use_playit_agent:
            self._start_playit_agent()

    def restart_server(self):
        if not (self.server_thread and self.server_thread.is_running):
            self._pending_restart = False
            return
        if hasattr(self, "btn_stop") and self.btn_stop.text() in ("Kapatmaya Zorla", "Force Stop"):
            self._pending_restart = False
            return
        if self._backup_in_progress():
            return
        self._pending_restart = True
        self.log(tx("[INFO] Restarting server...", "[BİLGİ] Sunucu yeniden başlatılıyor..."))
        try:
            self.stop_server()
        except Exception:
            self._pending_restart = False
            raise

    def stop_server(self):
        self._user_stopped = True
        if self.server_thread and self.server_thread.is_running:
            if not hasattr(self, "process_coordinator"):
                self.process_coordinator = ServerProcessCoordinator(parser=getattr(self, "console_parser", None))
            if self.process_coordinator._thread is not self.server_thread:
                self.process_coordinator.attach_thread(self.server_thread)
            ui_sound("beacon_deactivate")
            if self.btn_stop.text() in ("Kapatmaya Zorla", "Force Stop"):
                self._pending_restart = False
                self.log(tx("[INFO] Force stopping server...", "[BİLGİ] Sunucu zorla kapatılıyor..."))
                self.force_kill_server()
                self.btn_stop.setEnabled(False)
                if hasattr(self, "btn_restart"):
                    self.btn_restart.setEnabled(False)
                return

            self.log(tx("[INFO] Sending stop signal to server...", "[BİLGİ] Sunucuya kapatma sinyali gönderiliyor..."))
            if hasattr(self, 'lbl_server_status'):
                self.lbl_server_status.setText(tx("🟡 Status: Stopping...", "🟡 Durum: Kapatılıyor..."))
                self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #DAA520; margin-top: 10px; margin-bottom: 10px;")
            self.btn_stop.setEnabled(False)
            if hasattr(self, "btn_restart"):
                self.btn_restart.setEnabled(False)
            self.btn_stop.setText(tx("Stopping...", "Kapatılıyor..."))
            self._world_saved_since_stop = False
            self._stop_requested_at = time.monotonic()
            self.process_coordinator.stop()
            self._start_stop_watchdog(timeout_ms=10000)
            from PySide6.QtCore import QTimer
            QTimer.singleShot(3000, lambda t=self.server_thread: self._arm_force_stop(t))
        else:
            self._pending_restart = False

    def _arm_force_stop(self, thread=None):
        # Only the thread that was being stopped: after a quick restart a new server must keep its normal Stop button.
        if thread is not None and thread is not getattr(self, 'server_thread', None):
            return
        if hasattr(self, 'server_thread') and self.server_thread and self.server_thread.is_running:
            if hasattr(self, 'btn_stop') and self.btn_stop:
                self.btn_stop.setText(tx("Force Stop", "Kapatmaya Zorla"))
                self.btn_stop.setEnabled(True)

    def _start_stop_watchdog(self, timeout_ms=10000):
        if hasattr(self, '_stop_watchdog_timer') and self._stop_watchdog_timer.isActive():
            rem = self._stop_watchdog_timer.remainingTime()
            if rem > timeout_ms or rem < 0:
                self._stop_watchdog_timer.stop()
                self._stop_watchdog_timer.start(timeout_ms)
            return

        from PySide6.QtCore import QTimer
        self._stop_watchdog_timer = QTimer(self)
        self._stop_watchdog_timer.setSingleShot(True)
        self._stop_watchdog_timer.timeout.connect(self._on_stop_watchdog_timeout)
        self._stop_watchdog_timer.start(timeout_ms)

    def _on_stop_watchdog_timeout(self):
        if self.server_thread and self.server_thread.is_running:
            process = getattr(self.server_thread, "process", None)
            if process is not None and process.poll() is not None:
                self._stop_watchdog_timer.start(5000)  # already gone; its thread may be repairing a crash to start again
                return
            waited = time.monotonic() - getattr(self, "_stop_requested_at", 0.0)
            if not getattr(self, "_world_saved_since_stop", True):
                # Big modpacks can take minutes to save; killing mid-save corrupts chunks, so only the user may do that
                if 120 <= waited < 125:  # once: this runs every 5 s
                    self.log(tx("[WARNING] The server is still saving its world. If it hangs, use 'Force Stop'; unsaved changes would be lost.",
                                "[UYARI] Sunucu hâlâ dünyasını kaydediyor. Takıldıysa 'Kapatmaya Zorla' düğmesini kullan; kaydedilmemiş değişiklikler kaybolur."))
                self._stop_watchdog_timer.start(5000)
                return
            self.log(
                tx("[INFO] Server shutdown finalized. Terminating inactive background threads...", "[BİLGİ] Sunucu kapanışı tamamlandı. Kalan arka plan süreçleri güvenle sonlandırılıyor...")
            )
            # Modded servers often hang after saving; this kill is part of a normal stop, so a requested restart still happens
            self.force_kill_server(keep_restart=True)

    def on_server_restarting(self):
        """Undo what the crashed server's own "Stopping server" line began, or the stop watchdog kills the new one."""
        if hasattr(self, '_stop_watchdog_timer'):
            self._stop_watchdog_timer.stop()
        self._user_stopped = False
        self._server_is_online = False
        self.process_coordinator.mark_starting()
        self.lbl_server_status.setText(tx("🟡 Status: Starting...", "🟡 Durum: Başlatılıyor..."))
        self.btn_stop.setText(tx("Stop Server", "Sunucuyu Durdur"))
        self.btn_stop.setEnabled(True)
        if hasattr(self, "btn_restart"):
            self.btn_restart.setEnabled(True)
        if hasattr(self, "_sync_status_ui"):
            self._sync_status_ui()

    def on_server_stopped(self):
        if getattr(self, "_playit_thread", None):
            self._playit_thread.cancel()
        if hasattr(self, '_stop_watchdog_timer') and self._stop_watchdog_timer.isActive():
            self._stop_watchdog_timer.stop()
        was_user_stopped = bool(getattr(self, "_user_stopped", False))
        if not was_user_stopped:
            if getattr(self.server_thread, "start_refused", False) is not True:  # the reason is already in the console
                self.log(
                    tx("\n[WARNING] Server crashed unexpectedly! Please check the logs.\n", "\n[UYARI] Sunucu beklenmedik şekilde çöktü! Lütfen logları kontrol edin.\n")
                )
            ui_sound("error")
        self._user_stopped = False
        self.log(tx("[INFO] Server stopped.", "[BİLGİ] Sunucu kapandı."))
        self.lbl_server_status.setText(tx("🔴 Status: Offline", "🔴 Durum: Kapalı"))
        self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #CD5C5C; margin-top: 10px; margin-bottom: 10px;")
        
        self._resource_timer.stop()
        self._resource_widget.setVisible(False)
        if hasattr(self, "_tps_timer") and self._tps_timer.isActive():
            self._tps_timer.stop()
        self._server_is_online = False
        self._last_tps_value = None
        self._overload_events = []
        self._pending_silent_tps_until = 0.0
        if hasattr(self, "_update_tps_card"):
            self._update_tps_card()
        
        # Reset online players and refresh list to show everyone as offline
        self.online_players = set()
        self.refresh_player_list()
        
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        if hasattr(self, "btn_restart"):
            self.btn_restart.setEnabled(False)
        self.btn_stop.setText(tx("Stop Server", "Sunucuyu Durdur"))
        self.ram_spinbox.setEnabled(True)
        self.server_selector.setEnabled(True)
        self.btn_new_server.setEnabled(True)
        self.btn_change_software.setEnabled(True)
        self.btn_import_profile.setEnabled(True)
        self.btn_delete_server.setEnabled(True)

        should_restart = bool(getattr(self, "_pending_restart", False))
        self._pending_restart = False
        if should_restart and was_user_stopped and self.server_dir and os.path.exists(self.server_dir):
            self.start_server()

    def force_kill_server(self, keep_restart=False):
        if not keep_restart:
            self._pending_restart = False
        if not hasattr(self, "process_coordinator"):
            self.process_coordinator = ServerProcessCoordinator(parser=getattr(self, "console_parser", None))
        if self.server_thread and self.process_coordinator._thread is not self.server_thread:
            self.process_coordinator.attach_thread(self.server_thread)
        self.process_coordinator.force_kill()
        if self.server_thread and self.server_thread.isRunning():
            self.server_thread.wait(2000)

    def _update_resource_usage(self):
        """Update RAM and CPU progress bars for the running server process."""
        try:
            import psutil
        except ImportError:
            self.progress_ram.setValue(0)
            self.progress_cpu.setValue(0)
            self.lbl_ram_usage.setText("RAM: N/A")
            self.lbl_cpu_usage.setText("CPU: N/A")
            return

        if not self.server_thread or not self.server_thread.is_running or not self.server_thread.process:
            self.progress_ram.setValue(0)
            self.progress_cpu.setValue(0)
            self.lbl_ram_usage.setText("RAM: -")
            self.lbl_cpu_usage.setText("CPU: -")
            return

        try:
            root_pid = self.server_thread.process.pid
            cache_root, cache = getattr(self, "_psutil_cache", (None, {}))
            if cache_root != root_pid:
                cache = {}
            root = cache.get(root_pid) or psutil.Process(root_pid)
            # Reuse Process objects: cpu_percent(interval=0) measures since the previous call on the same object.
            # Children count too: run.bat servers are cmd.exe -> java.exe.
            procs = {p.pid: cache.get(p.pid, p) for p in [root, *root.children(recursive=True)]}
            self._psutil_cache = (root_pid, procs)
            ram_mb = sum(p.memory_info().rss for p in procs.values()) / (1024 * 1024)
            # Calculate RAM percentage based on allocated server RAM
            ram_max = self.ram_spinbox.value() * 1024  # GB to MB
            ram_pct = min(int((ram_mb / ram_max) * 100), 100) if ram_max > 0 else 0
            cpu_total = sum(p.cpu_percent(interval=0) for p in procs.values())
            cpu_pct = min(int(cpu_total / (psutil.cpu_count() or 1)), 100)

            self.progress_ram.setValue(ram_pct)
            self.progress_cpu.setValue(cpu_pct)
            self.lbl_ram_usage.setText(f"RAM: {int(ram_mb)} MB / {ram_max} MB")
            self.lbl_cpu_usage.setText(f"CPU: {cpu_pct}%")
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            self.progress_ram.setValue(0)
            self.progress_cpu.setValue(0)
            self.lbl_ram_usage.setText("RAM: -")
            self.lbl_cpu_usage.setText("CPU: -")
        except Exception:
            pass

    def toggle_upnp_port(self):
        if getattr(self, "_upnp_busy", False):
            return
        lang = getattr(self, "lang", "tr")
        mapping = getattr(self, "_active_upnp_mapping", None)
        if mapping is None and self.server_dir:
            if self._refuse_log4j_hole():
                return
            self._open_door_ok_for = None
            if not self._accept_open_door(tx("Open the port anyway?", "Port yine de açılsın mı?")):
                return

        if not hasattr(self, "_api_threads"):
            self._api_threads = []
        self._api_threads = [t for t in self._api_threads if t.isRunning()]

        self._upnp_busy = True
        if hasattr(self, "btn_upnp_toggle"):
            self.btn_upnp_toggle.setEnabled(False)
        if hasattr(self, "lbl_upnp_status"):
            self.lbl_upnp_status.setText("")
            self.lbl_upnp_status.setVisible(False)

        if mapping is None:
            port_str = self._get_server_instance().read_properties().server_port if self.server_dir else "25565"
            try:
                port = int(str(port_str).strip())
            except ValueError:
                port = 25565
            local_ip = self._get_local_ip_cached() if hasattr(self, "_get_local_ip_cached") else ""
            if hasattr(self, "lbl_external_address"):
                self.lbl_external_address.setText(tx("Opening port (UPnP)...", "Port açılıyor (UPnP)...", lang))
            worker = UpnpWorkerThread(
                action="open",
                port=port,
                local_ip=local_ip,
                timeout=UPNP_TIMEOUT_SEC,
                lang=lang,
            )
        else:
            if hasattr(self, "lbl_external_address"):
                self.lbl_external_address.setText(tx("Closing port (UPnP)...", "Port kapatılıyor (UPnP)...", lang))
            worker = UpnpWorkerThread(
                action="close",
                mapping=mapping,
                timeout=UPNP_TIMEOUT_SEC,
                lang=lang,
            )

        self._api_threads.append(worker)
        worker.upnp_finished.connect(self._on_upnp_finished)
        worker.start()

    def _on_upnp_finished(self, action, ok, mapping, message):
        self._upnp_busy = False
        if hasattr(self, "btn_upnp_toggle"):
            self.btn_upnp_toggle.setEnabled(True)

        if action == "open":
            if ok and mapping is not None:
                self._active_upnp_mapping = mapping
                self._remember_upnp_port(mapping)
                self.log(f"[INFO] {message}")
                if hasattr(self, "lbl_upnp_status"):
                    self.lbl_upnp_status.setText("")
                    self.lbl_upnp_status.setVisible(False)
            else:
                self._active_upnp_mapping = None
                if message:
                    self.log(f"[ERROR] {message}")
                    if hasattr(self, "lbl_upnp_status"):
                        self.lbl_upnp_status.setText(message)
                        self.lbl_upnp_status.setStyleSheet(
                            "font-family: 'Segoe UI', sans-serif; font-size: 11px; color: #F87171; "
                            "background: transparent; border: none;"
                        )
                        self.lbl_upnp_status.setVisible(True)
        elif action == "close":
            if ok:
                self._active_upnp_mapping = None
                self._remember_upnp_port(None)
                if message:
                    self.log(f"[INFO] {message}")
                if hasattr(self, "lbl_upnp_status"):
                    self.lbl_upnp_status.setText("")
                    self.lbl_upnp_status.setVisible(False)
            else:
                if message:
                    self.log(f"[ERROR] {message}")
                    if hasattr(self, "lbl_upnp_status"):
                        self.lbl_upnp_status.setText(message)
                        self.lbl_upnp_status.setStyleSheet(
                            "font-family: 'Segoe UI', sans-serif; font-size: 11px; color: #F87171; "
                            "background: transparent; border: none;"
                        )
                        self.lbl_upnp_status.setVisible(True)

        if hasattr(self, "_sync_upnp_ui"):
            self._sync_upnp_ui()

    def _upnp_record(self) -> str:
        return os.path.join(os.path.dirname(self.servers_dir), "upnp_open_port.json")

    def _remember_upnp_port(self, mapping) -> None:
        """The router keeps the port open after a crash; the next start closes what is written here."""
        try:
            if mapping is None:
                os.remove(self._upnp_record())
            else:
                with open(self._upnp_record(), "w", encoding="utf-8") as f:
                    json.dump(asdict(mapping), f)
        except OSError:
            pass

    def _close_leftover_upnp_port(self) -> None:
        try:
            with open(self._upnp_record(), encoding="utf-8") as f:
                mapping = UpnpMapping(**json.load(f))
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError):
            self._remember_upnp_port(None)
            return
        self._upnp_busy = True
        self.btn_upnp_toggle.setEnabled(False)
        worker = UpnpWorkerThread(action="close", mapping=mapping, lang=self.lang)
        self._api_threads.append(worker)
        worker.upnp_finished.connect(self._on_leftover_upnp_closed)
        worker.start()

    def _on_leftover_upnp_closed(self, _action, ok, mapping, message):
        self._upnp_busy = False
        self.btn_upnp_toggle.setEnabled(True)
        if ok:
            self._remember_upnp_port(None)
            self.log(tx("[INFO] The port left open in your router last time was closed.",
                        "[BİLGİ] Geçen seferden modemde açık kalan port kapatıldı."))
        else:  # the record stays, so the next start tries again
            self.log(tx(f"[WARNING] Port {mapping.port} may still be open in your router from last time. Close it in the router "
                        f"settings, or open and close the port here once. {message}",
                        f"[UYARI] {mapping.port} portu geçen seferden modemde açık kalmış olabilir. Modem ayarlarından kapat ya da "
                        f"portu buradan bir kez açıp kapat. {message}"))

    def cleanup_upnp_mapping(self):
        mapping = getattr(self, "_active_upnp_mapping", None)
        if mapping is None:
            return
        self._active_upnp_mapping = None
        try:
            close_port_upnp(mapping, timeout=1.5, lang=getattr(self, "lang", "tr"))
            self._remember_upnp_port(None)
        except Exception:
            pass
