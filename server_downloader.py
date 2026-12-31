import os
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QComboBox, 
                               QPushButton, QProgressBar, QMessageBox)
from sound_manager import ui_sound
from prism_meta_provider import DEFAULT_META_PROVIDER, MetaFetchWorker
from mc_versions import parse_mc_semver
from runtime_provisioner import RuntimeProvisioner, DEFAULT_PROVISIONER
from server_instance import ServerInstance
from i18n import tx, is_en

_active_download_threads = []

def _keep_thread(thread, parent_widget):
    """Strong references that outlive the dialog: the module's list and the server page's."""
    _active_download_threads[:] = [t for t in _active_download_threads if t.isRunning()] + [thread]
    if hasattr(parent_widget, '_api_threads'):
        parent_widget._api_threads = [t for t in parent_widget._api_threads if t.isRunning()] + [thread]

class ServerDownloadThread(QThread):
    progress = Signal(int)
    log_msg = Signal(str)
    finished_dl = Signal(bool)

    def __init__(self, software, version, target_path, parent=None, provisioner: RuntimeProvisioner = None, lang: str = "tr",
                 loader_version=None):
        super().__init__(parent)
        self.software = software
        self.version = version
        self.target_path = target_path
        self.provisioner = provisioner or DEFAULT_PROVISIONER
        self.lang = lang
        self.loader_version = loader_version
        self.is_downloading = False

    def run(self):
        # Server download and provisioning delegating to RuntimeProvisioner using headers=ModrinthAPI.HEADERS
        self.is_downloading = True
        try:
            self.provisioner.provision_server_runtime(
                self.software,
                self.version,
                self.target_path,
                on_progress=self.progress.emit,
                on_log=self.log_msg.emit,
                is_cancelled=lambda: not self.is_downloading,
                lang=self.lang,
                loader_version=self.loader_version,
            )
            self.finished_dl.emit(True)
        except Exception as e:
            self.log_msg.emit(tx(f"[ERROR] Download failed: {e}", f"[HATA] İndirme başarısız: {e}", self.lang))
            self.finished_dl.emit(False)
        finally:
            self.is_downloading = False

class ServerSoftwareDialog(QDialog):
    def __init__(self, parent=None, server_dir=None, auto_software=None, auto_version=None, profile_engine=None):
        super().__init__(parent)
        from PySide6.QtCore import Qt
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.server_dir = server_dir
        self._profile_engine = profile_engine  # the client profile's engine id: its mods are tested with that build
        self.dl_thread = None
        self._version_thread = None
        self._fixed_version = bool(auto_version)
        self._current = None  # the engine this server runs now; None for a new server or an automatic install
        if server_dir and not auto_version and ServerInstance(server_dir).has_launch_artifact():
            self._current = RuntimeProvisioner.active_server_engine(server_dir) or RuntimeProvisioner.detect_server_runtime(server_dir)

        self.lang = "tr"
        p = parent
        while p:
            if hasattr(p, "settings") and isinstance(p.settings, dict):
                self.lang = p.settings.get("language", "tr")
                break
            if hasattr(p, "lang") and isinstance(p.lang, str):
                self.lang = p.lang
                break
            p = getattr(p, "parent", lambda: None)()
        en = is_en()

        self.setWindowTitle(tx("Change Server Software / Engine", "Yazılım / Motor Değiştir"))
        self.setFixedSize(400, 290)
        self.setStyleSheet("background-color: #2D2D30; color: white;")
        
        layout = QVBoxLayout(self)
        
        lbl = QLabel(tx("Server Software (Mod/Plugin Framework):", "Sunucu Yazılımı (Mod/Eklenti Altyapısı):"))
        layout.addWidget(lbl)
        
        self.combo_software = QComboBox()
        self.combo_software.addItems(
            ["Purpur (Plugin)", "Fabric (Mod)", "Forge (Mod)", "NeoForge (Mod)"]
            if en else
            ["Purpur (Eklenti)", "Fabric (Mod)", "Forge (Mod)", "NeoForge (Mod)"]
        )
        self.combo_software.setStyleSheet("padding: 5px; background: #1E1E1E;")
        if self._current:
            self.combo_software.setCurrentIndex(self._engine_index(self._current.loader))
        layout.addWidget(self.combo_software)
        
        lbl2 = QLabel(tx("Version:", "Sürüm:"))
        layout.addWidget(lbl2)
        
        self.combo_version = QComboBox()
        self._fill_versions()
        self.combo_version.setStyleSheet("padding: 5px; background: #1E1E1E;")
        layout.addWidget(self.combo_version)
        
        self.progress = QProgressBar()
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        
        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        layout.addWidget(self.lbl_status)
        
        self.btn_install = QPushButton(tx("Install Software", "Yazılımı Kur"))
        self.btn_install.setObjectName("PrimaryAccentButton")
        self.btn_install.setCursor(Qt.PointingHandCursor)
        self.btn_install.clicked.connect(self.install_software)
        layout.addWidget(self.btn_install)

        if auto_version:
            if self.combo_version.findText(auto_version) == -1:
                self.combo_version.addItem(auto_version)
            self.combo_version.setCurrentText(auto_version)
            
        if auto_software:
            if en and auto_software == "Purpur (Eklenti)":
                auto_software = "Purpur (Plugin)"
            self.combo_software.setCurrentText(auto_software)
            
        if auto_version and auto_software:
            lbl.hide()
            self.combo_software.hide()
            lbl2.hide()
            self.combo_version.hide()
            self.btn_install.hide()
            self.setFixedSize(400, 140)
            self.setWindowTitle(tx("Automatic Installation", "Otomatik Kurulum"))
            
            from PySide6.QtCore import QTimer
            self._auto_install_timer = QTimer(self)
            self._auto_install_timer.setSingleShot(True)
            self._auto_install_timer.timeout.connect(self.install_software)
            self._auto_install_timer.start(500)
        
    @staticmethod
    def _engine_index(loader):
        return {"fabric": 1, "forge": 2, "neoforge": 3}.get(loader, 0)  # Paper and Spigot worlds move to Purpur as they are

    def _confirm_risky_switch(self, version):
        """Another engine or an older version can delete parts of the world for good: ask first."""
        cur, parse = self._current, parse_mc_semver
        if not cur:
            return True
        other_engine = self.combo_software.currentIndex() != self._engine_index(cur.loader)
        older = bool(cur.mc_version) and parse(version) < parse(cur.mc_version)
        if not other_engine and not older:
            return True
        name = {'neoforge': 'NeoForge'}.get(cur.loader, cur.loader.capitalize())
        now = f"{name} {cur.mc_version or ''}".strip()
        new = f"{self.combo_software.currentText().split(' (')[0]} {version}"
        return QMessageBox.question(
            self, tx("Change software", "Yazılımı değiştir"),
            tx(f"This server runs {now}. With {new}, blocks and items the new software does not know can be deleted from the world "
               "for good, and an older version may not open the world at all.\n\nTake a backup first. Continue?",
               f"Bu sunucu {now} kullanıyor. {new} ile, yeni yazılımın tanımadığı bloklar ve eşyalar dünyadan kalıcı olarak "
               "silinebilir; daha eski bir sürüm dünyayı hiç açamayabilir.\n\nÖnce yedek al. Devam edilsin mi?"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _fill_versions(self, _versions=None):
        """Releases from 1.16.5 up, newest first; the server's own version, or one picked meanwhile, stays selected."""
        picked = self.combo_version.currentText() if self.combo_version.currentIndex() > 0 or self._current else ""
        picked = picked or (self._current.mc_version if self._current else "") or ""
        parse = parse_mc_semver
        versions = [v for v in DEFAULT_META_PROVIDER.filter_versions() if parse(v) >= (1, 16, 5)]
        self.combo_version.clear()
        self.combo_version.addItems(sorted(versions, key=parse, reverse=True))
        if picked:
            if self.combo_version.findText(picked) == -1:
                self.combo_version.addItem(picked)
            self.combo_version.setCurrentText(picked)

    def showEvent(self, event):
        super().showEvent(event)
        if self._version_thread is None and not self._fixed_version:
            thread = self._version_thread = MetaFetchWorker(DEFAULT_META_PROVIDER)
            _keep_thread(thread, self.parent())
            thread.versions_ready.connect(self._on_versions_ready)
            thread.start()

    def _on_versions_ready(self, versions):
        if self.btn_install.isEnabled():  # not while an install of the shown version runs
            self._fill_versions(versions)

    def closeEvent(self, event):
        if self.dl_thread and self.dl_thread.is_downloading:
            QMessageBox.warning(self, tx("Warning", "Uyarı"), tx("Download in progress, please wait!", "İndirme işlemi devam ediyor, lütfen bekleyin!"))
            event.ignore()
        else:
            event.accept()

    def reject(self):
        if self.dl_thread and self.dl_thread.is_downloading:
            QMessageBox.warning(self, tx("Warning", "Uyarı"), tx("Download in progress, please wait!", "İndirme işlemi devam ediyor, lütfen bekleyin!"))
            return
        super().reject()
            
    def install_software(self):
        if not self.server_dir:
            self.lbl_status.setText(tx("No valid server selected!", "Geçerli bir sunucu seçili değil!"))
            return
        if not self._confirm_risky_switch(self.combo_version.currentText()):
            return

        ui_sound("click")

        software = self.combo_software.currentText()
        version = self.combo_version.currentText()
        target_jar = os.path.join(self.server_dir, "server.jar")
        
        self.btn_install.setEnabled(False)
        self.lbl_status.setText(tx(f"Downloading {software} {version}...", f"{software} {version} indiriliyor..."))
        self.progress.setValue(0)
        
        self.dl_thread = ServerDownloadThread(software, version, target_jar, parent=None, lang=self.lang,
                                              loader_version=RuntimeProvisioner.loader_build(software, version, self._profile_engine))
        
        _keep_thread(self.dl_thread, self.parent())
        self.dl_thread.progress.connect(self._on_progress)
        self.dl_thread.log_msg.connect(self.lbl_status.setText)
        self.dl_thread.finished_dl.connect(self.on_finished)
        self.dl_thread.start()
        
    def _on_progress(self, pct):
        if pct < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(pct)

    def on_finished(self, success):
        self.progress.setRange(0, 100)
        if success:
            self.progress.setValue(100)
        self.btn_install.setEnabled(True)
        ui_sound("levelup" if success else "error")
        if success:
            QMessageBox.information(
                self,
                tx("Success", "Başarılı"),
                tx("Software updated successfully!\nYou can check your mods or plugins folder.", "Yazılım başarıyla güncellendi!\nMods veya Plugins klasörünüzü kontrol edebilirsiniz.")
            )
            self.accept()
        else:
            if not self.btn_install.isVisible():
                QMessageBox.warning(
                    self,
                    tx("Error", "Hata"),
                    self.lbl_status.text() or tx("Installation failed or unsupported software.", "Kurulum başarısız oldu veya desteklenmeyen yazılım.")
                )
                self.reject()
