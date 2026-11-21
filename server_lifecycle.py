import os
from PySide6.QtCore import QTimer
from server_thread import MinecraftServerThread
from sound_manager import SoundManager
from server_process_coordinator import ServerProcessCoordinator

class ServerLifecycleMixin:
    def start_server(self):
        en = getattr(self, "lang", "tr") == "en"
        self._user_stopped = False
        if not os.path.exists(self.server_dir):
            self.log(f"[ERROR] Server folder not found: {self.server_dir}" if en else f"[HATA] Sunucu klasörü bulunamadı: {self.server_dir}")
            return
            
        try:
            store = self._get_profile_store()
            server_name = os.path.basename(self.server_dir)
            matched_profile = store.find_client_profile_for_server(server_name)
            if matched_profile:
                client_path = matched_profile.get("path", "")
                diff = self._get_server_instance().sync_mods_from_client(client_path)
                if diff.added > 0 or diff.removed > 0:
                    self.log(
                        f"[INFO] Sync completed: {diff.added} added, {diff.removed} removed."
                        if en else
                        f"[BİLGİ] Senkronizasyon tamamlandı: {diff.added} eklendi, {diff.removed} kaldırıldı."
                    )
        except Exception as e:
            self.log(f"[ERROR] Profile sync read error: {e}" if en else f"[HATA] Profil senkronizasyon okuma hatası: {e}")

        self._do_start_server()

    def _do_start_server(self):
        en = getattr(self, "lang", "tr") == "en"
        inst = self._get_server_instance()
        if not inst.has_launch_artifact():
            self.log(
                "[ERROR] Launch file not found (server.jar or run.bat)."
                if en else
                "[HATA] Başlatma dosyası bulunamadı (server.jar veya run.bat)."
            )
            self.log(
                "[INFO] Please install the server engine first using 'Change Software'."
                if en else
                "[BİLGİ] Lütfen önce 'Yazılım Değiştir' ile sunucu motorunu kurun."
            )
            return

        # Zero-restart first launch: ensure eula.txt and server.properties exist before launching
        inst.ensure_boot_ready()
            
        self.log("[INFO] Starting server..." if en else "[BİLGİ] Sunucu başlatılıyor...")
        if hasattr(self, 'lbl_server_status'):
            self.lbl_server_status.setText("🟡 Status: Starting..." if en else "🟡 Durum: Başlatılıyor...")
            self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #DAA520; margin-top: 10px; margin-bottom: 10px;")
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_stop.setText("Stop Server" if en else "Sunucuyu Durdur")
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
        self.server_thread = MinecraftServerThread(
            server_dir=self.server_dir,
            ram_gb=self.ram_spinbox.value(),
            jar_name="server.jar",
            java_path=configured_java,
            parent=None,
            lang=getattr(self, "lang", "tr"),
            coordinator=self.process_coordinator,
        )
        self._api_threads.append(self.server_thread)
        self.process_coordinator.attach_thread(self.server_thread)
        
        self.server_thread.log_ready.connect(self.log)
        self.server_thread.server_stopped.connect(self.on_server_stopped)
        self.server_thread.player_joined.connect(self.on_player_joined)
        self.server_thread.player_left.connect(self.on_player_left)
        
        self._resource_widget.setVisible(True)
        self._resource_timer.start()
        
        try:
            from sound_manager import SoundManager
            SoundManager.get_instance().play_beacon_activate()
        except Exception:
            pass
        self.server_thread.start()

    def stop_server(self):
        en = getattr(self, "lang", "tr") == "en"
        self._user_stopped = True
        if self.server_thread and self.server_thread.is_running:
            if not hasattr(self, "process_coordinator"):
                self.process_coordinator = ServerProcessCoordinator(parser=getattr(self, "console_parser", None))
            if self.process_coordinator._thread is not self.server_thread:
                self.process_coordinator.attach_thread(self.server_thread)
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_beacon_deactivate()
            except Exception:
                pass
            if self.btn_stop.text() in ("Kapatmaya Zorla", "Force Stop"):
                self.log("[INFO] Force stopping server..." if en else "[BİLGİ] Sunucu zorla kapatılıyor...")
                self.force_kill_server()
                self.btn_stop.setEnabled(False)
                return

            self.log("[INFO] Sending stop signal to server..." if en else "[BİLGİ] Sunucuya kapatma sinyali gönderiliyor...")
            if hasattr(self, 'lbl_server_status'):
                self.lbl_server_status.setText("🟡 Status: Stopping..." if en else "🟡 Durum: Kapatılıyor...")
                self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #DAA520; margin-top: 10px; margin-bottom: 10px;")
            self.btn_stop.setEnabled(False)
            self.btn_stop.setText("Stopping..." if en else "Kapatılıyor...")
            self.process_coordinator.stop(timeout_sec=10.0)
            self._start_stop_watchdog(timeout_ms=10000)
            from PySide6.QtCore import QTimer
            QTimer.singleShot(3000, self._arm_force_stop)

    def _arm_force_stop(self):
        if hasattr(self, 'server_thread') and self.server_thread and self.server_thread.is_running:
            en = getattr(self, "lang", "tr") == "en"
            if hasattr(self, 'btn_stop') and self.btn_stop:
                self.btn_stop.setText("Force Stop" if en else "Kapatmaya Zorla")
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
            en = getattr(self, "lang", "tr") == "en"
            self.log(
                "[INFO] Server shutdown finalized. Terminating inactive background threads..."
                if en else
                "[BİLGİ] Sunucu kapanışı tamamlandı. Kalan arka plan süreçleri güvenle sonlandırılıyor..."
            )
            self.force_kill_server()

    def on_server_stopped(self):
        if hasattr(self, '_stop_watchdog_timer') and self._stop_watchdog_timer.isActive():
            self._stop_watchdog_timer.stop()
        en = getattr(self, "lang", "tr") == "en"
        if not getattr(self, "_user_stopped", False):
            self.log(
                "\n[WARNING] Server crashed unexpectedly! Please check the logs.\n"
                if en else
                "\n[UYARI] Sunucu beklenmedik şekilde çöktü! Lütfen logları kontrol edin.\n"
            )
            try:
                from sound_manager import SoundManager
                SoundManager.get_instance().play_error()
            except Exception:
                pass
        self._user_stopped = False
        if hasattr(self, 'process_coordinator'):
            self.process_coordinator.on_process_exited()
        self.log("[INFO] Server stopped." if en else "[BİLGİ] Sunucu kapandı.")
        self.lbl_server_status.setText("🔴 Status: Offline" if en else "🔴 Durum: Kapalı")
        self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #CD5C5C; margin-top: 10px; margin-bottom: 10px;")
        
        self._resource_timer.stop()
        self._resource_widget.setVisible(False)
        
        # Reset online players and refresh list to show everyone as offline
        self.online_players = set()
        self.refresh_player_list()
        
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.btn_stop.setText("Stop Server" if en else "Sunucuyu Durdur")
        self.ram_spinbox.setEnabled(True)
        self.server_selector.setEnabled(True)
        self.btn_new_server.setEnabled(True)
        self.btn_change_software.setEnabled(True)
        self.btn_import_profile.setEnabled(True)
        self.btn_delete_server.setEnabled(True)

    def force_kill_server(self):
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
            pid = self.server_thread.process.pid
            proc = psutil.Process(pid)
            mem_info = proc.memory_info()
            ram_mb = mem_info.rss / (1024 * 1024)
            # Calculate RAM percentage based on allocated server RAM
            ram_max = self.ram_spinbox.value() * 1024  # GB to MB
            ram_pct = min(int((ram_mb / ram_max) * 100), 100) if ram_max > 0 else 0
            cpu_pct = min(int(proc.cpu_percent(interval=0)), 100)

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
