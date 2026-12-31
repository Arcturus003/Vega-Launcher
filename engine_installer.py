from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QPushButton, 
                               QLabel, QComboBox, QProgressBar, QMessageBox)
from mc_versions import extract_base_version, get_supported_loaders, is_loader_supported_for_version
from runtime_provisioner import RuntimeSpec, RuntimeInstallThread
from i18n import tx
from sound_manager import ui_sound

class EngineInstallDialog(QDialog):
    def __init__(self, profile_data, profile_id, main_window, parent=None, lang=None):
        super().__init__(parent)
        self.profile_data = profile_data
        self.profile_id = profile_id
        self.main_window = main_window # To update config and UI
        if lang is None:
            if main_window and hasattr(main_window, "settings") and isinstance(main_window.settings, dict):
                lang = main_window.settings.get("language", "tr")
            elif parent and hasattr(parent, "lang"):
                lang = parent.lang
            else:
                lang = "tr"
        self.lang = lang
        
        # Orijinal sürüm adını al (örn: 1.20.1, fabric-loader-0.14.22-1.20.1 vb.)
        self.current_version = profile_data.get("version", "")
        # Saf minecraft sürümünü ayıkla (eğer zaten fabric/forge ise baz versiyonu bulur)
        self.base_mc_version = (
            profile_data.get("game_version")
            or self.extract_base_version(self.current_version)
            or "1.20.1"
        )
        
        self.setWindowTitle(tx(f"Engine Installer - {profile_data.get('name')}", f"Motor Kurucu - {profile_data.get('name')}"))
        self.setFixedSize(460, 310)
        
        theme_key = "electric_amethyst"
        if main_window and hasattr(main_window, "settings") and isinstance(main_window.settings, dict):
            theme_key = main_window.settings.get("theme", "electric_amethyst")
        try:
            import theme_manager
            t = theme_manager.get_theme(theme_key)
            r, g, b = t["rgb"]
            glow = t["glow"]
            primary = t["primary"]
            prim_light = t["primary_light"]
            grad_start = t["gradient_start"]
            sec = t.get("secondary", "#06B6D4")
        except Exception:
            glow = "#C084FC"
            primary = "#8B5CF6"
            prim_light = "#A855F7"
            grad_start = "#7C3AED"
            sec = "#06B6D4"
            r, g, b = (139, 92, 246)

        self.setStyleSheet(f"QDialog {{ background-color: #12121A; border: 1px solid rgba({r}, {g}, {b}, 0.45); border-radius: 12px; }}")
        
        layout = QVBoxLayout(self)
        
        info_lbl = QLabel(tx(f"Game Version: {self.base_mc_version}", f"Oyun Sürümü: {self.base_mc_version}"))
        info_lbl.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {glow};")
        layout.addWidget(info_lbl)
        
        desc = QLabel(
            tx("Select the mod loader (engine) to install for this profile.\nLoaders allow you to run external mods (.jar).", "Bu profile kurulacak motoru (Loader) seçin.\nMotorlar harici modları (.jar) çalıştırmanızı sağlar.")
        )
        desc.setStyleSheet("color: #CCC;")
        layout.addWidget(desc)
        
        supported = get_supported_loaders(self.base_mc_version) or ["Forge"]

        self.engine_combo = QComboBox()
        for ldr in supported:
            self.engine_combo.addItem(ldr)
        self.engine_combo.setStyleSheet(f"padding: 8px; font-size: 14px; background: #1A1A26; color: white; border: 1px solid rgba({r}, {g}, {b}, 0.35); border-radius: 6px;")
        layout.addWidget(self.engine_combo)

        # Select initial loader
        current_loader = str(profile_data.get("loader") or "").strip().lower()
        matched_idx = -1
        for i in range(self.engine_combo.count()):
            if self.engine_combo.itemText(i).lower() == current_loader:
                matched_idx = i
                break

        was_incompatible = False
        if matched_idx >= 0:
            self.engine_combo.setCurrentIndex(matched_idx)
        else:
            if current_loader == "neoforge" and "NeoForge" not in supported:
                was_incompatible = True
            forge_idx = self.engine_combo.findText("Forge")
            self.engine_combo.setCurrentIndex(forge_idx if forge_idx >= 0 else 0)

        if was_incompatible:
            warn_lbl = QLabel(
                tx(f"⚠️ NeoForge only supports MC 1.20.2+. For {self.base_mc_version}, Forge or Fabric is selected.", f"⚠️ NeoForge yalnızca 1.20.2 ve üzerini destekler. {self.base_mc_version} için Forge veya Fabric seçildi.")
            )
            warn_lbl.setStyleSheet("color: #FBBF24; font-size: 11px; margin-top: 2px;")
            warn_lbl.setWordWrap(True)
            layout.addWidget(warn_lbl)

        self.hint_lbl = QLabel("")
        self.hint_lbl.setStyleSheet("color: #9CA3AF; font-size: 11px; margin-top: 2px;")
        self.hint_lbl.setWordWrap(True)
        layout.addWidget(self.hint_lbl)

        def _update_hint():
            ldr = self.engine_combo.currentText().lower()
            if ldr == "forge":
                self.hint_lbl.setText(tx("Wide mod ecosystem and reliable Forge compatibility.", "Geniş mod ekosistemi ve güvenilir Forge uyumluluğu."))
            elif ldr == "fabric":
                self.hint_lbl.setText(tx("High-performance, lightweight modern mod loader.", "Yüksek FPS ve hızlı yükleme sunan modern mod motoru."))
            elif ldr == "neoforge":
                self.hint_lbl.setText(tx("Next-gen modern Forge engine for 1.20.2+.", "1.20.2+ için modern mimarili yeni nesil Forge motoru."))
            elif ldr == "quilt":
                self.hint_lbl.setText(tx("Runs Quilt mods and most Fabric mods.", "Quilt modlarını ve çoğu Fabric modunu çalıştırır."))
            elif ldr == "optifine":
                self.hint_lbl.setText(tx("Higher FPS and shaders; does not load .jar mods.", "Daha yüksek FPS ve shader desteği; .jar modları çalıştırmaz."))
            else:
                self.hint_lbl.setText("")

        self.engine_combo.currentIndexChanged.connect(lambda idx=None: _update_hint())
        _update_hint()
        
        self.progress_bar = QProgressBar()
        self.progress_bar.setStyleSheet(f"QProgressBar {{ border: 1px solid rgba({r}, {g}, {b}, 0.35); border-radius: 5px; text-align: center; background: #111; }} QProgressBar::chunk {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {grad_start}, stop:0.7 {prim_light}, stop:1 {sec}); border-radius: 3px; }}")
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)
        
        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color: #888;")
        layout.addWidget(self.status_lbl)
        
        btn_layout = QHBoxLayout()
        self.install_btn = QPushButton(tx("Install", "Kur"))
        self.install_btn.setObjectName("PrimaryAccentButton")
        from PySide6.QtCore import Qt
        self.install_btn.setCursor(Qt.PointingHandCursor)
        self.install_btn.clicked.connect(self.start_install)
        btn_layout.addWidget(self.install_btn)
        
        self.cancel_btn = QPushButton(tx("Cancel", "İptal"))
        self.cancel_btn.setStyleSheet("background-color: #E53935; color: white; padding: 8px; font-weight: bold; border-radius: 6px;")
        def _on_cancel():
            ui_sound("click")
            if not self._installing:
                self.reject()
                return
            self._cancelled = True
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText(tx("Cancelling...", "İptal ediliyor..."))
            self.thread.cancel()  # on_install_finished follows when the installer has stopped
        self.cancel_btn.clicked.connect(_on_cancel)
        btn_layout.addWidget(self.cancel_btn)
        
        layout.addLayout(btn_layout)
        self.thread = None
        self._installing = self._cancelled = False

    def closeEvent(self, event):
        if self._installing:
            QMessageBox.warning(self, tx("Warning", "Uyarı"), tx("Installation in progress. Press Cancel to stop it.", "Kurulum devam ediyor. Durdurmak için İptal'e basın."))
            event.ignore()
        else:
            event.accept()

    def reject(self):
        if self._installing:
            QMessageBox.warning(self, tx("Warning", "Uyarı"), tx("Installation in progress. Press Cancel to stop it.", "Kurulum devam ediyor. Durdurmak için İptal'e basın."))
            return
        super().reject()

    def extract_base_version(self, ver_str):
        return extract_base_version(ver_str)

    def start_install(self):
        engine = self.engine_combo.currentText()
        if not is_loader_supported_for_version(engine, self.base_mc_version):
            QMessageBox.warning(
                self,
                tx("Warning", "Uyarı"),
                tx(f"{engine} does not support Minecraft {self.base_mc_version}.", f"{engine} motoru Minecraft {self.base_mc_version} sürümünü desteklemez. Lütfen uyumlu bir motor seçin.")
            )
            return

        mc_dir = self.main_window.mc_dir
        
        if hasattr(self.main_window, 'sound_mgr') and self.main_window.sound_mgr:
            self.main_window.sound_mgr.play_click()
            
        self._installing, self._cancelled = True, False
        self.install_btn.setEnabled(False)
        self.engine_combo.setEnabled(False)
        self.progress_bar.show()
        
        spec = RuntimeSpec(mc_version=self.base_mc_version, loader=engine.lower())
        self.thread = RuntimeInstallThread(spec, mc_dir=mc_dir, lang=self.lang)
        self.progress_bar.setRange(0, 100)
        self.thread.progress_val.connect(self.progress_bar.setValue)
        self.thread.progress_update.connect(self.status_lbl.setText)
        self.thread.task_finished.connect(self.on_install_finished)
        self.thread.start()
        
        # Keep reference to prevent GC
        self.main_window._api_threads = [
            t for t in getattr(self.main_window, '_api_threads', []) if t.isRunning()
        ]
        self.main_window._api_threads.append(self.thread)
        
    def on_install_finished(self, success, result):
        self._installing = False
        if self._cancelled:
            self._allow_install(tx("Installation cancelled.", "Kurulum iptal edildi."))
        elif success:
            if hasattr(self.main_window, 'sound_mgr') and self.main_window.sound_mgr:
                self.main_window.sound_mgr.play_levelup()
            QMessageBox.information(
                self,
                tx("Success", "Başarılı"),
                tx(f"Engine installed successfully!\nNew Version: {result}", f"Motor başarıyla kuruldu!\nYeni Sürüm: {result}")
            )
            # Update config and UI
            loader_val = self.engine_combo.currentText().lower()
            if hasattr(self.main_window, "update_profile_runtime"):
                self.main_window.update_profile_runtime(self.profile_id, result, loader_val)
            else:
                self.main_window.profiles[self.profile_id]["version"] = result
                self.main_window.profiles[self.profile_id]["loader"] = loader_val
                self.main_window.save_config()
                self.main_window.on_profile_selected()
            self.accept()
        else:
            if hasattr(self.main_window, 'sound_mgr') and self.main_window.sound_mgr:
                self.main_window.sound_mgr.play_error()
            QMessageBox.critical(
                self,
                tx("Error", "Hata"),
                tx(f"Installation failed:\n{result}", f"Kurulum başarısız oldu:\n{result}")
            )
            self._allow_install(tx("An error occurred.", "Hata oluştu."))

    def _allow_install(self, status):
        self.install_btn.setEnabled(True)
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setText(tx("Cancel", "İptal"))
        self.engine_combo.setEnabled(True)
        self.progress_bar.hide()
        self.status_lbl.setText(status)
