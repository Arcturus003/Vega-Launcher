import os
import subprocess
import time
import traceback

from PySide6.QtWidgets import QDialog, QMessageBox, QProgressDialog
from PySide6.QtCore import Qt, QThread, QTimer, Signal

from auth_window import MicrosoftLoginDialog
from mc_versions import extract_base_version
from runtime_provisioner import RuntimeSpec, RuntimeInstallThread
from playtime_tracker import PlaytimeTrackerThread
from profile_dialogs import TokenValidationThread
import i18n
from i18n import tx
from version_info import __version__


class ModScanThread(QThread):
    """Opens every jar of the profile twice (30+ s for a big pack on a cold disk), so never on the GUI thread."""
    scan_finished = Signal(object, object, int, str)  # moved packs, (mod, required loader) or None, Java the mods need or 0, error

    def __init__(self, profile_dir, loader="", loader_version=""):
        super().__init__()
        self.profile_dir, self.loader, self.loader_version = profile_dir, loader, loader_version

    def run(self):
        try:
            from mod_compat import loader_upgrade_needed
            from mod_manager import relocate_misplaced_packs
            from mod_metadata import mods_min_java
            moved = relocate_misplaced_packs(self.profile_dir)  # repairs profiles installed before the fix
            needed = loader_upgrade_needed(os.path.join(self.profile_dir, "mods"), self.loader, self.loader_version, side="CLIENT")
            min_java = mods_min_java(os.path.join(self.profile_dir, "mods")) if self.loader in ("fabric", "quilt") else 0
        except Exception:
            self.scan_finished.emit([], None, 0, traceback.format_exc())
        else:
            self.scan_finished.emit(moved, needed, min_java, "")


class LaunchFlowMixin:
    def _reset_play_button(self, error_sound: bool = False):
        """Leave the "launching" state and give the user a working Play button back."""
        self._is_launching = False
        if error_sound and getattr(self, 'sound_mgr', None):
            self.sound_mgr.play_error()
        if hasattr(self, 'action_bar'):
            self.action_bar.play_btn.setEnabled(True)
            self.action_bar.play_btn.setText(tx("PLAY", "OYNA"))

    def prewarm_launch(self):
        """Pay the first-Play costs (minecraft_launcher_lib import ~0.5 s, `java -version` ~0.7 s)
        in the background after startup instead of freezing the window when Play is pressed.
        Touches no widgets; results land in module/import caches."""
        import threading
        versions = {p.get("version") for p in (getattr(self, "profiles", {}) or {}).values() if p.get("version")}
        mc_dir = getattr(self, "mc_dir", None)

        def work():
            try:
                import minecraft_launcher_lib  # noqa: F401
                from java_provisioner import DEFAULT_JAVA_PROVISIONER
                for v in versions:
                    DEFAULT_JAVA_PROVISIONER.resolve_java_runtime(mc_version=v, mc_dir=mc_dir)
            except Exception:
                pass  # best effort: Play does the same work itself

        threading.Thread(target=work, name="launch-prewarm", daemon=True).start()

    def on_play(self):
        if getattr(self, "_is_launching", False) is True or getattr(self, "_is_game_running", False) is True:
            return
        self._is_launching = True
        try:
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_click()
            pid, pdata = self.get_selected_profile()
            if not pid:
                self._is_launching = False
                if hasattr(self, 'sound_mgr') and self.sound_mgr:
                    self.sound_mgr.play_error()
                QMessageBox.warning(
                    self,
                    tx("Warning", "Uyarı"),
                    tx("Please select a profile.", "Lütfen bir profil seçin.")
                )
                return

            panel = getattr(self, "installed_mods_panel", None)
            if panel and panel.is_updating_mods(pdata.get("path", "")):
                self._is_launching = False
                QMessageBox.information(self, tx("Info", "Bilgi"),
                                        tx("The mods of this profile are being updated. Please wait.",
                                           "Bu profilin modları güncelleniyor. Lütfen bekleyin."))
                return

            if self._download_busy():  # a pack update moves mods/ away; the desktop shortcut gets past its window
                self._is_launching = False
                return

            if hasattr(self, 'action_bar'):
                self.action_bar.play_btn.setEnabled(False)

            if not hasattr(self, 'ms_login') or not self.ms_login:
                dialog = MicrosoftLoginDialog(self)
                if dialog.exec() == QDialog.Accepted:
                    self.ms_login = dialog.get_account_data()
                    self.save_config()
                    if hasattr(self, "_refresh_account_status_label"):
                        self._refresh_account_status_label()  # nav user card still said "Guest"
                    self._continue_launch(pid, pdata)
                else:
                    self._reset_play_button()
                return

            # Fast offline check: if network is down, avoid HTTP timeouts and launch immediately with cached session
            if self.ms_login.get("type") == "offline":
                self.statusBar().showMessage(
                    tx("Launching in offline mode...", "Çevrimdışı modda başlatılıyor..."),
                    2000
                )
                self._continue_launch(pid, pdata)
                return
            if hasattr(self, 'action_bar'):
                self.action_bar.play_btn.setEnabled(False)
                self.action_bar.play_btn.setText(tx("Validating login...", "Giriş doğrulanıyor..."))
            self.statusBar().showMessage(tx("Validating login...", "Giriş doğrulanıyor..."))

            self._token_val_thread = TokenValidationThread(self.ms_login, parent=self)
            self._active_threads = [t for t in self._active_threads if t.isRunning()]
            self._active_threads.append(self._token_val_thread)
            self._token_val_thread.validation_finished.connect(lambda res: self._on_token_validated(res, pid, pdata))
            self._token_val_thread.start()
        except Exception as e:
            self._reset_play_button(error_sound=True)
            QMessageBox.critical(self, tx("Critical Error", "Kritik Hata"), f"Error in on_play:\n{str(e)}\n\n{traceback.format_exc()}")

    def _on_token_validated(self, res, pid, pdata):
        self.statusBar().clearMessage()

        checked = getattr(getattr(self, "_token_val_thread", None), "ms_login", None)
        if checked is not None and self.ms_login is not checked:  # signed out or switched while the check ran
            self._reset_play_button()
            self.statusBar().showMessage(tx("The account was changed, so the game was not started. Press Play again.",
                                            "Hesap değişti, bu yüzden oyun başlatılmadı. Tekrar Oyna'ya basın."))
            return

        status = res.get("status")
        if status == "ok":
            if res.get("refreshed_login"):
                self.ms_login.update(res["refreshed_login"])
                self.save_config()
            self._continue_launch(pid, pdata)
        elif status == "offline":
            self.statusBar().showMessage(
                tx("Offline mode: Launching with cached credentials...", "Çevrimdışı mod: Kayıtlı oturumla başlatılıyor..."),
                3000
            )
            self._continue_launch(pid, pdata)
        elif status == "network_error":
            self.statusBar().showMessage(
                tx("Network error: Session could not be verified, launching with existing credentials...", "Ağ hatası: Oturum doğrulanamadı, mevcut bilgilerle başlatılıyor..."),
                4000
            )
            self._continue_launch(pid, pdata)
        elif status == "network_error_abort":
            self._reset_play_button(error_sound=True)
            QMessageBox.warning(
                self,
                tx("Connection Error", "Bağlantı Hatası"),
                f"{tx('Session expired and could not be refreshed because no internet connection could be established:', 'Oturum süresi dolmuş ancak internet bağlantısı kurulamadığı için yenilenemedi:')}\n{res.get('error_msg')}"
            )
        elif status == "need_login":
            dialog = MicrosoftLoginDialog(self)
            if dialog.exec() == QDialog.Accepted:
                self.ms_login = dialog.get_account_data()
                self.save_config()
                if hasattr(self, "_refresh_account_status_label"):
                    self._refresh_account_status_label()  # nav user card still said "Guest"
                self._continue_launch(pid, pdata)
            else:
                self._reset_play_button()
        else:
            self._reset_play_button(error_sound=bool(res.get("error_msg")))
            if res.get("error_msg"):
                self.statusBar().showMessage(tx(f"Login check failed: {res['error_msg']}", f"Giriş doğrulanamadı: {res['error_msg']}"))

    def _continue_launch(self, pid, pdata):
        try:
            mc_dir = self.mc_dir
            os.makedirs(mc_dir, exist_ok=True)
            version = pdata["version"]
            # Profiles store the base game version ("1.21.1") plus a loader; launching that id as-is
            # started vanilla Minecraft without the profile's mods.
            loader = (pdata.get("loader") or "").lower()
            needs_engine = False
            if loader in ("fabric", "forge", "neoforge", "quilt", "optifine") and not self.launch_pipeline.is_loader_version(version):
                engine = self._find_installed_engine_version(version, loader)
                if engine:
                    version = engine
                    pdata = {**pdata, "version": engine}
                else:
                    needs_engine = True

            eff_loader = cur_ver = ""
            if not needs_engine and self.launch_pipeline.is_loader_version(version) and self.launch_pipeline.is_engine_installed(version):
                from mod_compat import platform_versions
                eff_loader = loader if loader in ("fabric", "forge", "neoforge", "quilt", "optifine") else self.launch_pipeline.detect_loader_type(version)
                cur_ver = next((v for v in platform_versions(eff_loader, version).values() if v), "")

            if hasattr(self, 'action_bar'):
                self.action_bar.play_btn.setEnabled(False)
                self.action_bar.play_btn.setText(tx("Checking mods...", "Modlar denetleniyor..."))
            self.mod_scan_thread = ModScanThread(pdata["path"], eff_loader, cur_ver)
            self._active_threads = [t for t in self._active_threads if t.isRunning()]
            self._active_threads.append(self.mod_scan_thread)
            self.mod_scan_thread.scan_finished.connect(
                lambda moved, needed, min_java, error: self._launch_after_scan(
                    pid, pdata, version, eff_loader, needs_engine, moved, needed, min_java, error))
            self.mod_scan_thread.start()
        except Exception as e:
            self._launch_failed(e)

    def _launch_failed(self, e):
        self._reset_play_button(error_sound=True)
        QMessageBox.critical(
            self,
            tx("Critical Error", "Kritik Hata"),
            tx(f"Error during on_play:\n{str(e)}\n\n{traceback.format_exc()}", f"on_play sırasında hata:\n{str(e)}\n\n{traceback.format_exc()}")
        )

    def _launch_after_scan(self, pid, pdata, version, eff_loader, needs_engine, moved, needed, min_java, error):
        if getattr(self, "_is_closing", False):
            return  # closeEvent still delivers events; the game must not start behind it
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        mc_dir = self.mc_dir
        try:
            if error:
                raise RuntimeError(error)
            if moved:
                self.statusBar().showMessage(tx(f"Moved {len(moved)} shader/resource pack(s) out of the mods folder.",
                                                f"{len(moved)} shader/kaynak paketi mods klasöründen kendi klasörüne taşındı."), 5000)
            from java_provisioner import DEFAULT_JAVA_PROVISIONER
            user_java = (getattr(self, "settings", {}) or {}).get("java_path", "").strip() or None
            req_major, resolved_java = DEFAULT_JAVA_PROVISIONER.resolve_java_runtime(
                mc_version=version,
                mc_dir=mc_dir,
                custom_java=user_java,
                min_major=min_java,
            )

            if not resolved_java:
                reply = QMessageBox.question(
                    self,
                    tx("Java Runtime Required", "Java Çalışma Ortamı Gerekli"),
                    tx(f"Minecraft {version} requires Java {req_major}.\n"
                     f"No compatible Java was found on your system.\n\n"
                     f"Would you like to automatically download and install portable Adoptium Temurin Java {req_major} now?", f"Minecraft {version} için Java {req_major} gerekiyor.\n"
                     f"Sisteminizde uyumlu bir Java bulunamadı.\n\n"
                     f"Dahili Adoptium Temurin Java {req_major} şimdi otomatik olarak indirilip kurulsun mu?"),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if reply != QMessageBox.Yes:
                    self._reset_play_button()
                    return

                self._download_temurin_and_continue(pid, pdata, req_major)
                return

            def_ram = int((getattr(self, "settings", {}) or {}).get("default_ram", 4096) or 4096)
            ram_mb = int(pdata.get("ram", def_ram) or def_ram)
            options = self.launch_pipeline.build_launch_options(
                auth_session=self.ms_login or {},
                game_directory=pdata["path"],
                ram_mb=ram_mb,
                extra_jvm=(getattr(self, "settings", {}) or {}).get("jvm_args", "").strip(),
                java_path=resolved_java,
                launcher_version=__version__,
            )

            if needs_engine or not self.launch_pipeline.is_engine_installed(version):
                if needs_engine or self.launch_pipeline.is_loader_version(version):
                    self._is_launching = False
                    if hasattr(self, 'sound_mgr') and self.sound_mgr:
                        self.sound_mgr.play_error()
                    reply = QMessageBox.question(
                        self,
                        tx("Engine Missing", "Motor Eksik"),
                        tx(f"The engine selected for this profile ({version}) was not found in the .minecraft folder.\n"
                         f"Would you like to download and install it automatically now?", f"Bu profil için seçilen motor ({version}) .minecraft klasöründe bulunamadı.\n"
                              f"Şimdi otomatik olarak indirilip kurulsun mu?"),
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.Yes
                    )
                    if reply == QMessageBox.Yes:
                        # "vanilla" on a profile whose version is a loader id must not reinstall plain vanilla
                        saved_loader = (pdata.get("loader") or "").lower()
                        loader_type = saved_loader if saved_loader not in ("", "vanilla") else self.launch_pipeline.detect_loader_type(version)
                        base_ver = pdata.get("game_version") or extract_base_version(version, default=version)
                        self.install_engine_for_profile(pid, base_ver, loader_type)
                    if hasattr(self, 'action_bar'):
                        self.action_bar.play_btn.setEnabled(True)
                        self.action_bar.play_btn.setText(tx("PLAY", "OYNA"))
                    return
                self.vanilla_thread = RuntimeInstallThread(RuntimeSpec(mc_version=version, loader="vanilla"), mc_dir=mc_dir, lang=lang)
                self._active_threads = [t for t in self._active_threads if t.isRunning()]
                self._active_threads.append(self.vanilla_thread)

                if hasattr(self, 'action_bar'):
                    self.action_bar.play_btn.setEnabled(False)
                    self.action_bar.play_btn.setText(tx("Downloading...", "İndiriliyor..."))
                    self.action_bar.progress.setVisible(True)
                    self.action_bar.progress.setRange(0, 100)
                    self.action_bar.progress.setValue(0)
                    self.vanilla_thread.progress_val.connect(self.action_bar.progress.setValue)

                self.progress_dlg = QProgressDialog(
                    tx(f"Downloading Minecraft {version}...", f"Minecraft {version} indiriliyor..."),
                    tx("Cancel", "İptal"),
                    0,
                    100,
                    self
                )
                self.progress_dlg.setWindowTitle(tx("Download", "İndirme"))
                self.progress_dlg.setWindowModality(Qt.WindowModal)
                self.progress_dlg.setAutoClose(False)
                self.progress_dlg.setAutoReset(False)

                self.vanilla_thread.progress_update.connect(self.progress_dlg.setLabelText)
                self.vanilla_thread.progress_update.connect(
                    lambda s: self.statusBar().showMessage(tx(f"Downloading: {s}", f"İndiriliyor: {s}"))
                )
                self.vanilla_thread.progress_val.connect(self.progress_dlg.setValue)
                self.progress_dlg.canceled.connect(self.vanilla_thread.cancel)

                def _launch_after_vanilla(success, msg):
                    # read before close(): QProgressDialog.closeEvent emits canceled -> thread.cancel()
                    cancelled = getattr(self.vanilla_thread, '_is_cancelled', False)
                    self.progress_dlg.close()
                    if hasattr(self, 'action_bar'):
                        self.action_bar.progress.setVisible(False)
                    if cancelled:
                        self._reset_play_button()
                        self.statusBar().showMessage(
                            tx("Download cancelled by user.", "İndirme kullanıcı tarafından iptal edildi."),
                            3000
                        )
                        return
                    if success:
                        if hasattr(self, 'sound_mgr') and self.sound_mgr:
                            self.sound_mgr.play_levelup()
                        self._do_launch(options, version, mc_dir, pid, pdata)
                    else:
                        self._reset_play_button(error_sound=True)
                        self.statusBar().showMessage(tx(f"Download error: {msg}", f"İndirme hatası: {msg}"))
                        QMessageBox.critical(self, tx("Download Error", "İndirme Hatası"), msg)

                self.vanilla_thread.task_finished.connect(_launch_after_vanilla)
                if hasattr(self, 'sound_mgr') and self.sound_mgr:
                    self.sound_mgr.play_click()
                self.vanilla_thread.start()
                self.progress_dlg.exec()
            else:
                # No build may satisfy the mod (a jar for another Minecraft version): then the game's own error says so
                if needed and pdata.get("loader_upgrade_tried") != [version, needed[1]]:
                    self._upgrade_loader_and_launch(pid, pdata, options, version, eff_loader, needed, mc_dir, lang)
                    return
                self._do_launch(options, version, mc_dir, pid, pdata)
        except Exception as e:
            self._launch_failed(e)

    def _upgrade_loader_and_launch(self, pid, pdata, options, version, eff_loader, needed, mc_dir, lang):
        """Install the latest build of `eff_loader` for this MC version when a mod requires a newer one, then launch."""
        mod_name, spec = needed
        base_ver = pdata.get("game_version") or extract_base_version(version, default=version)
        label = "NeoForge" if eff_loader == "neoforge" else eff_loader.capitalize()
        self.loader_upgrade_thread = RuntimeInstallThread(
            RuntimeSpec(mc_version=base_ver, loader=eff_loader), mc_dir=mc_dir, lang=lang
        )
        self._active_threads = [t for t in getattr(self, "_active_threads", []) if t.isRunning()]
        self._active_threads.append(self.loader_upgrade_thread)

        if hasattr(self, "action_bar"):
            self.action_bar.play_btn.setEnabled(False)
            self.action_bar.play_btn.setText(tx("Updating...", "Güncelleniyor..."))
            self.action_bar.progress.setVisible(True)
            self.action_bar.progress.setRange(0, 100)
            self.action_bar.progress.setValue(0)
            self.loader_upgrade_thread.progress_val.connect(self.action_bar.progress.setValue)

        self.progress_dlg = QProgressDialog(
            tx(
                f"Mod '{mod_name}' requires a newer {label} ({spec}). Updating {label} for {base_ver}...",
                f"'{mod_name}' modu daha yeni {label} istiyor ({spec}). {base_ver} için {label} güncelleniyor...",
            ),
            tx("Cancel", "İptal"),
            0,
            100,
            self,
        )
        self.progress_dlg.setWindowTitle(tx("Engine Update", "Motor Güncelleme"))
        self.progress_dlg.setWindowModality(Qt.WindowModal)
        self.progress_dlg.setAutoClose(False)
        self.progress_dlg.setAutoReset(False)

        self.loader_upgrade_thread.progress_update.connect(self.progress_dlg.setLabelText)
        self.loader_upgrade_thread.progress_val.connect(self.progress_dlg.setValue)
        self.progress_dlg.canceled.connect(self.loader_upgrade_thread.cancel)

        def _after_upgrade(success, result):
            cancelled = getattr(self.loader_upgrade_thread, "_is_cancelled", False)
            self.progress_dlg.close()
            if hasattr(self, "action_bar"):
                self.action_bar.progress.setVisible(False)
            if cancelled:
                self._reset_play_button()
                self.statusBar().showMessage(tx("Engine update cancelled.", "Motor güncellemesi iptal edildi."), 3000)
                return
            if success and result:
                if hasattr(self, "sound_mgr") and self.sound_mgr:
                    self.sound_mgr.play_levelup()
                if pid in getattr(self, "profiles", {}) and self.launch_pipeline.is_loader_version(self.profiles[pid].get("version", "")):
                    self.profiles[pid]["version"] = result
                if pid in getattr(self, "profiles", {}):
                    self.profiles[pid]["loader_upgrade_tried"] = [result, spec]
                if hasattr(self, "save_config"):
                    self.save_config()  # also lists the profile in the official launcher, now that its engine exists
                self._do_launch(options, result, mc_dir, pid, {**pdata, "version": result})
            else:
                self._reset_play_button(error_sound=True)
                self.statusBar().showMessage(tx(f"Engine update error: {result}", f"Motor güncelleme hatası: {result}"))
                QMessageBox.critical(self, tx("Engine Update Error", "Motor Güncelleme Hatası"), str(result))

        self.loader_upgrade_thread.task_finished.connect(_after_upgrade)
        self.loader_upgrade_thread.start()
        self.progress_dlg.exec()

    def _download_temurin_and_continue(self, pid, pdata, req_major: int):
        from java_provisioner import JavaDownloadThread
        self.java_dl_thread = JavaDownloadThread(
            target_major=req_major,
            mc_dir=self.mc_dir,
            lang=i18n.current(),
            parent=self,
        )
        self._active_threads = [t for t in self._active_threads if t.isRunning()]
        self._active_threads.append(self.java_dl_thread)

        if hasattr(self, 'action_bar'):
            self.action_bar.play_btn.setEnabled(False)
            self.action_bar.play_btn.setText(tx("Downloading...", "İndiriliyor..."))
            self.action_bar.progress.setVisible(True)
            self.action_bar.progress.setRange(0, 100)
            self.action_bar.progress.setValue(0)
            self.java_dl_thread.progress_val.connect(
                lambda cur, tot: self.action_bar.progress.setValue(int(cur * 100 / tot) if tot > 0 else 0)
            )

        self.java_progress_dlg = QProgressDialog(
            tx(f"Downloading Adoptium Temurin Java {req_major}...", f"Adoptium Temurin Java {req_major} indiriliyor..."),
            tx("Cancel", "İptal"),
            0,
            100,
            self,
        )
        self.java_progress_dlg.setWindowTitle(tx("Java Provisioner", "Java İndirici"))
        self.java_progress_dlg.setWindowModality(Qt.WindowModal)
        self.java_progress_dlg.setAutoClose(False)
        self.java_progress_dlg.setAutoReset(False)

        self.java_dl_thread.progress_status.connect(self.java_progress_dlg.setLabelText)
        self.java_dl_thread.progress_status.connect(
            lambda s: self.statusBar().showMessage(s, 2000)
        )
        self.java_dl_thread.progress_val.connect(
            lambda cur, tot: self.java_progress_dlg.setValue(int(cur * 100 / tot) if tot > 0 else 0)
        )
        self.java_progress_dlg.canceled.connect(self.java_dl_thread.cancel)

        def _on_java_dl_finished(success: bool, path_or_err: str):
            # read before close(): QProgressDialog.closeEvent emits canceled -> thread.cancel()
            cancelled = getattr(self.java_dl_thread, '_is_cancelled', False)
            self.java_progress_dlg.close()
            if hasattr(self, 'action_bar'):
                self.action_bar.progress.setVisible(False)
            if cancelled:
                self._reset_play_button()
                self.statusBar().showMessage(tx("Java download cancelled.", "Java indirmesi iptal edildi."), 3000)
                return
            if success:
                self.statusBar().showMessage(
                    tx(f"Java {req_major} installed successfully!", f"Java {req_major} başarıyla kuruldu!"),
                    4000
                )
                if hasattr(self, "_refresh_temurin_ui"):
                    self._refresh_temurin_ui()
                self._continue_launch(pid, pdata)
            else:
                self._reset_play_button(error_sound=True)
                QMessageBox.critical(
                    self,
                    tx("Java Download Error", "Java İndirme Hatası"),
                    tx(f"Failed to install Java {req_major}:\n{path_or_err}", f"Java {req_major} kurulumu başarısız:\n{path_or_err}")
                )

        self.java_dl_thread.download_finished.connect(_on_java_dl_finished)
        self.java_dl_thread.start()
        self.java_progress_dlg.exec()

    def _do_launch(self, options, version, mc_dir, pid, pdata):
        import minecraft_launcher_lib
        try:
            self._is_game_running = True
            if hasattr(self, 'particle_overlay') and self.particle_overlay:
                self.particle_overlay.pause()
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_launch()

            if hasattr(self, 'action_bar'):
                self.action_bar.play_btn.setEnabled(False)
                self.action_bar.play_btn.setText(tx("Starting...", "Başlatılıyor..."))
            # RAM can be above the profile setting (recommended_ram_mb floor), so say what is used.
            xmx = next((a[4:] for a in options.get("jvmArguments", []) if a.startswith("-Xmx")), "")
            self.statusBar().showMessage(
                tx(f"Starting Minecraft {version}... (RAM {xmx})", f"Minecraft {version} başlatılıyor... (RAM {xmx})")
            )

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            session = self.launch_pipeline.launch(
                profile_id=pid,
                profile_data=pdata,
                options=options,
                creationflags=creationflags,
            )
            self._is_launching = False
            process = session.process

            game_dir = (pdata or {}).get("path") or mc_dir
            self.tracker_thread = PlaytimeTrackerThread(
                process, pid, log_path=os.path.join(game_dir, "logs", "latest.log") if game_dir else None
            )
            self._active_threads = [t for t in self._active_threads if t.isRunning()]
            self._active_threads.append(self.tracker_thread)
            self.tracker_thread.tracking_finished.connect(self.on_game_closed)
            self.tracker_thread.loader_error.connect(self.on_loader_error)
            self.tracker_thread.start()

            QTimer.singleShot(1500, self.on_game_started)
        except Exception as e:
            self._is_launching = False
            self._is_game_running = False
            if hasattr(self, 'particle_overlay') and self.particle_overlay:
                if self.isVisible() and not self.isMinimized():
                    self.particle_overlay.resume()
            if hasattr(self, 'sound_mgr') and self.sound_mgr:
                self.sound_mgr.play_error()
            if hasattr(self, 'action_bar'):
                self.action_bar.play_btn.setEnabled(True)
                self.action_bar.play_btn.setText(tx("PLAY", "OYNA"))
            self.statusBar().showMessage(tx(f"Launch error: {e}", f"Başlatma hatası: {e}"))
            QMessageBox.critical(
                self,
                tx("Launch Error", "Başlatma Hatası"),
                tx(f"Failed to launch game:\n{str(e)}\n\n{traceback.format_exc()}", f"Oyun başlatılamadı:\n{str(e)}\n\n{traceback.format_exc()}")
            )

    def on_game_started(self):
        if getattr(self, "_is_game_running", True) is False:
            return
        self._is_launching = False
        self._is_game_running = True
        if hasattr(self, 'particle_overlay') and self.particle_overlay:
            self.particle_overlay.pause()
        if hasattr(self, 'action_bar'):
            self.action_bar.play_btn.setText(tx("IN GAME", "OYUNDA"))
        self.statusBar().showMessage(tx("Game is running...", "Oyun çalışıyor..."))
        on_launch = (getattr(self, "settings", {}) or {}).get("on_launch", "minimize")
        if on_launch == "hide":
            self._hidden_for_game = True
            self.hide()
        elif on_launch == "minimize":
            self.showMinimized()

    def on_loader_error(self, marker):
        """Mod loader refused to start and is showing its own error window."""
        if not getattr(self, "_is_game_running", False):
            return
        if getattr(self, "_hidden_for_game", False):
            self._hidden_for_game = False
            self.show()
        if self.isMinimized():
            self.showNormal()
        if hasattr(self, 'action_bar'):
            self.action_bar.play_btn.setText(tx("MOD ERROR", "MOD HATASI"))
        self.statusBar().showMessage(tx(
            "The mod loader found incompatible mods. Close its error window to see the crash analysis.",
            "Mod yükleyici uyumsuz mod buldu. Çökme analizini görmek için hata penceresini kapat.",
        ))

    def on_game_closed(self, pid, elapsed_seconds):
        lang = (getattr(self, "settings", {}) or {}).get("language", "tr")
        self._is_launching = False
        self._is_game_running = False
        if hasattr(self, 'particle_overlay') and self.particle_overlay:
            if self.isVisible() and not self.isMinimized() and not getattr(self, '_is_closing', False):
                self.particle_overlay.resume()
        if hasattr(self, 'action_bar'):
            self.action_bar.play_btn.setText(tx("PLAY", "OYNA"))
            self.action_bar.play_btn.setEnabled(True)
            self.action_bar.progress.setVisible(False)
        self.statusBar().showMessage(
            tx("Game closed. Playtime saved.", "Oyun kapandı. Toplam oynama süresi kaydedildi.")
        )

        was_hidden = getattr(self, "_hidden_for_game", False)
        self._hidden_for_game = False

        if (not self.isVisible() and not was_hidden) or getattr(self, '_is_closing', False):
            self.profile_session.add_playtime(pid, elapsed_seconds, self.ms_login, self.settings)
            return

        self.showNormal()
        self.show()
        self.profile_session.add_playtime(pid, elapsed_seconds, self.ms_login, self.settings)
        exit_code = getattr(getattr(self, "tracker_thread", None), "exit_code", 0) or 0
        crashed_item = self._get_profile_item(pid) if exit_code != 0 else None
        if crashed_item:  # the panel below must show the crashed profile, not one picked while playing
            self.profile_list.setCurrentItem(crashed_item)
        self.on_profile_selected(force=True)

        if exit_code != 0:
            started_at = time.time() - elapsed_seconds - 10  # a little slack; older reports belong to other runs
            pdata = self.profiles.get(pid, {})
            profile_path = pdata.get("path")
            if profile_path and os.path.exists(profile_path):
                try:
                    from crash_analyzer import CrashAnalyzer, VegaCrashDetectiveModal
                    report = CrashAnalyzer.analyze_profile(profile_path, exit_code=exit_code, lang=lang, since=started_at)
                    self.crash_modal = VegaCrashDetectiveModal(report, parent=self, lang=lang)
                    self.crash_modal.show()
                except Exception as diag_err:
                    print(f"[CrashDetective] Error launching modal: {diag_err}")
            if crashed_item:
                self.installed_mods_panel.show_crash_analysis(exit_code=exit_code, since=started_at)
            self.statusBar().showMessage(
                tx(f"Game crashed (Code: {exit_code}) — Crash Detective opened.", f"Oyun hata ile kapandı (Kod: {exit_code}) — Kaza Dedektifi açıldı.")
            )
