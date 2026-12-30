import os
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from server_thread import MinecraftServerThread
from sound_manager import SoundManager
from server_process_coordinator import ServerProcessCoordinator
from server_net import UpnpWorkerThread, close_port_upnp, UPNP_TIMEOUT_SEC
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
        for sub in ("mods", "plugins"):
            d = os.path.join(self.server_dir, sub)
            if os.path.isdir(d) and any("playit" in n.lower() for n in os.listdir(d)):
                return True
        return False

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
                self._pending_sync_client_path = matched_profile.get("path", "") or None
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
        if not self._has_playit():
            self.log(tx(
                "[WARNING] Playit is not installed on this server (it may have no build for this Minecraft version), so no internet "
                "address will appear. Friends on your network can still join with your local IP. For an internet address, run the "
                "Playit app (https://playit.gg/download) and add a Minecraft Java tunnel to port 25565.",
                "[UYARI] Bu sunucuda Playit kurulu değil (bu Minecraft sürümü için yapısı olmayabilir), bu yüzden internet adresi "
                "çıkmayacak. Aynı ağdaki arkadaşların yerel IP adresinle yine bağlanabilir. İnternet adresi için Playit uygulamasını "
                "(https://playit.gg/download) çalıştırıp 25565 portuna bir Minecraft Java tüneli ekle."))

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
        
        try:
            SoundManager.get_instance().play_beacon_activate()
        except Exception:
            pass
        self.server_thread.start()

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
            try:
                SoundManager.get_instance().play_beacon_deactivate()
            except Exception:
                pass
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
            waited = time.monotonic() - getattr(self, "_stop_requested_at", 0.0)
            if not getattr(self, "_world_saved_since_stop", True) and waited < 120:
                # Big modpacks can take far longer than 10 s to save; killing mid-save corrupts chunks
                self._stop_watchdog_timer.start(5000)
                return
            self.log(
                tx("[INFO] Server shutdown finalized. Terminating inactive background threads...", "[BİLGİ] Sunucu kapanışı tamamlandı. Kalan arka plan süreçleri güvenle sonlandırılıyor...")
            )
            # Modded servers often hang after saving; this kill is part of a normal stop, so a requested restart still happens
            self.force_kill_server(keep_restart=True)

    def on_server_stopped(self):
        if hasattr(self, '_stop_watchdog_timer') and self._stop_watchdog_timer.isActive():
            self._stop_watchdog_timer.stop()
        was_user_stopped = bool(getattr(self, "_user_stopped", False))
        if not was_user_stopped:
            self.log(
                tx("\n[WARNING] Server crashed unexpectedly! Please check the logs.\n", "\n[UYARI] Sunucu beklenmedik şekilde çöktü! Lütfen logları kontrol edin.\n")
            )
            try:
                SoundManager.get_instance().play_error()
            except Exception:
                pass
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

    def cleanup_upnp_mapping(self):
        mapping = getattr(self, "_active_upnp_mapping", None)
        if mapping is None:
            return
        self._active_upnp_mapping = None
        try:
            close_port_upnp(mapping, timeout=1.5, lang=getattr(self, "lang", "tr"))
        except Exception:
            pass
