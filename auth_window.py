import hashlib
import os
import re
import threading
import time
import uuid
from pathlib import Path

from net import requests
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QLineEdit, QStackedWidget, QWidget, QApplication
)
from PySide6.QtCore import QUrl, Qt, QThread, Signal, QTimer
from PySide6.QtGui import QColor, QDesktopServices, QImage, QLinearGradient, QPainter, QPixmap

import auth_vault
import theme_manager
from i18n import tx
from particle_overlay import get_particles_dir
from ui_components import SkinPreviewThread, park_thread


def create_offline_account(username: str, game_dirs=()) -> dict:
    """Offline account with the UUID Minecraft itself gives the name, so inventories follow a world to an offline server.
    Versions up to 3.0.2 used another UUID: it is kept while a world in game_dirs has this player's data under it."""
    name = (username or "").strip()
    if not name:
        name = "Player"
    # Java's nameUUIDFromBytes: MD5 without a namespace
    player = uuid.UUID(bytes=hashlib.md5(f"OfflinePlayer:{name}".encode()).digest(), version=3)
    old = uuid.uuid3(uuid.NAMESPACE_DNS, f"OfflinePlayer:{name}")
    if any(next(Path(d, "saves").glob(f"*/{sub}/{old}.dat"), None)
           for d in game_dirs for sub in ("playerdata", "players/data")):  # the second one is 26.1's layout
        player = old
    offline_uuid = player.hex
    return {
        "type": "offline",
        "name": name,
        "id": offline_uuid,
        "access_token": "0",
        "refresh_token": None,
        "skins": [{
            "id": offline_uuid,
            "state": "ACTIVE",
            "url": f"https://minotar.net/skin/{name}",
            "variant": "CLASSIC",
            "alias": "STEVE"
        }],
        "capes": []
    }


class SkinUploadThread(QThread):
    """Renews the session if needed, then uploads the skin."""
    upload_finished = Signal(str, object)  # error text ("" = done), renewed account data or None

    def __init__(self, account: dict, png: bytes, variant: str, lang: str = "tr", parent=None):
        super().__init__(parent)
        self.account, self.png, self.variant, self.lang = dict(account), png, variant, lang

    def run(self):
        renewed, error = None, ""
        try:
            vault = auth_vault.AuthenticationVault
            res = vault.validate_or_refresh_session(self.account)
            renewed = res["refreshed_login"]
            if res["status"] == "need_login":
                error = tx("Your session has expired. Sign in again, then change the skin.",
                           "Oturumunuzun süresi dolmuş. Yeniden giriş yapıp skini tekrar değiştirin.", self.lang)
            elif res["status"] != "ok":
                error = tx(f"Could not reach Minecraft services: {res['error_msg']}",
                           f"Minecraft servislerine ulaşılamadı: {res['error_msg']}", self.lang)
            else:
                account = renewed or vault.unprotect_account_for_runtime(self.account)
                auth_vault.upload_skin(account["access_token"], self.png, self.variant, self.lang)
        except Exception as e:
            error = str(e) or type(e).__name__
        self.upload_finished.emit(error, renewed)


class LoginWorkerThread(QThread):
    """Device-code sign-in: get a code, wait until the user has entered it on microsoft.com, then log in to Minecraft."""
    code_ready = Signal(str, str)  # code, page address
    code_accepted = Signal()
    finished_login = Signal(bool, object, str)

    def __init__(self, lang: str = "tr", parent=None):
        super().__init__(parent)
        self.lang = lang
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        try:
            tokens = self._wait_for_user()
            if tokens:
                self.code_accepted.emit()
                self.finished_login.emit(True, auth_vault.complete_login(tokens, self.lang), "")
        except Exception as e:
            self.finished_login.emit(False, None, str(e))

    def _wait_for_user(self):
        """Microsoft's tokens, or None when cancelled."""
        info = auth_vault.request_device_code()
        self.code_ready.emit(info["user_code"], info["verification_uri"])
        interval = int(info.get("interval") or 5)
        deadline = time.monotonic() + int(info.get("expires_in") or 900)
        while time.monotonic() < deadline:
            if self._cancel.wait(interval):
                return None
            try:
                tokens, error = auth_vault.poll_device_code(info["device_code"])
            except requests.exceptions.RequestException:
                continue  # a short connection drop must not cost the user the code
            if tokens:
                return tokens
            if error == "slow_down":
                interval += 5
            elif error in ("authorization_declined", "access_denied"):
                raise auth_vault.LoginError(tx("The sign-in was declined on the Microsoft page.",
                                               "Giriş, Microsoft sayfasında reddedildi.", self.lang))
            elif error in ("expired_token", "code_expired"):
                break
            elif error != "authorization_pending":
                raise auth_vault.LoginError(f"Microsoft: {error}")
        raise auth_vault.LoginError(tx("The code expired. Start the sign-in again.",
                                       "Kodun süresi doldu. Girişi yeniden başlatın.", self.lang))


class AccountLoginDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.login_data = None
        self._login_worker = None
        self._preview_worker = None
        self._user_code = ""
        self._page_url = ""

        lang, theme_key = "tr", "electric_amethyst"
        p = parent
        while p:
            if hasattr(p, "settings") and isinstance(p.settings, dict):
                lang = p.settings.get("language", "tr")
                theme_key = p.settings.get("theme", theme_key)
                break
            if hasattr(p, "lang") and isinstance(p.lang, str):
                lang = p.lang
                break
            p = getattr(p, "parent", lambda: None)()
        self.lang = lang
        self._theme = theme_manager.get_theme(theme_key)

        # the server screen's parts, imported late: that screen is heavy and not needed to open this module
        from server_pages import _btn_neutral_qss, _input_qss
        from server_widget import ServerTabBar
        accent = self._theme["primary_light"]
        self._neutral_qss = _btn_neutral_qss(accent=accent, height=44)
        self._primary_qss = f"""
            QPushButton {{
                background-color: {self._theme["primary"]};
                color: #FFFFFF;
                border: none;
                border-top: 1px solid {self._theme["bevel_top"]};
                border-radius: 12px;
                padding: 0 14px;
                min-height: 43px;
                font-size: 14px;
                font-weight: 700;
            }}
            QPushButton:hover {{ background-color: {accent}; }}
            QPushButton:pressed {{ background-color: {self._theme["pressed"]}; }}
            QPushButton:disabled {{ background-color: #171A2B; color: #64748B; border: 1px solid rgba(255, 255, 255, 0.07); }}
        """

        self.setWindowTitle(tx("Sign In", "Giriş Yap"))
        self.setFixedSize(700, 380)
        self.setStyleSheet("""
            QDialog { background-color: #111322; border: none; border-radius: 0; }
            QLabel { background: transparent; border: none; font-family: 'Segoe UI', sans-serif; font-size: 13px; color: #94A3B8; }
            QLabel#LoginTitle { font-size: 22px; font-weight: 700; color: #F1F5F9; }
            QLabel#LoginField { font-size: 12px; font-weight: 600; color: #94A3B8; }
        """)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.lbl_art = QLabel()
        self.lbl_art.setFixedSize(250, 380)
        root.addWidget(self.lbl_art)
        art = [self._load_art("microsoft"), self._load_art("offline")]  # in tab order

        body = QVBoxLayout()
        body.setContentsMargins(20, 24, 28, 28)
        body.setSpacing(24)
        root.addLayout(body, 1)

        self.tabs = ServerTabBar([tx("Microsoft", "Microsoft"), tx("Offline", "Çevrimdışı")], self)
        self.tabs.set_accent(accent)
        body.addWidget(self.tabs)
        pages = QStackedWidget()
        pages.addWidget(self._make_microsoft_page(_btn_neutral_qss(accent=accent, height=46)))
        pages.addWidget(self._make_offline_page(_input_qss(accent=accent, height=46)))
        body.addWidget(pages, 1)
        self.tabs.currentRowChanged.connect(pages.setCurrentIndex)
        self.tabs.currentRowChanged.connect(lambda row: self.lbl_art.setPixmap(art[row]))
        self.tabs.setCurrentRow(0)

    def _load_art(self, name: str) -> QPixmap:
        """A tab's picture from assets/login, faded into the window on its right side."""
        pix = QPixmap(os.path.join(get_particles_dir(), "..", "login", f"{name}.jpg"))
        if pix.isNull():
            return pix
        ratio = self.devicePixelRatioF()
        pix = pix.scaled(self.lbl_art.size() * ratio, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        fade = QLinearGradient(0, 0, pix.width(), 0)
        fade.setColorAt(0.8, QColor(17, 19, 34, 0))
        fade.setColorAt(1.0, QColor(17, 19, 34, 255))
        painter = QPainter(pix)
        painter.fillRect(pix.rect(), fade)
        painter.end()
        pix.setDevicePixelRatio(ratio)
        return pix

    @staticmethod
    def _make_page(title: str, text: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("LoginTitle")
        lay.addWidget(lbl_title)
        lbl_text = QLabel(text)
        lbl_text.setWordWrap(True)
        lay.addWidget(lbl_text)
        lay.addStretch()
        return page, lay

    def _make_microsoft_page(self, copy_qss: str) -> QWidget:
        page, lay = self._make_page(
            tx("Sign in with Microsoft", "Microsoft ile giriş yap"),
            tx("You sign in on Microsoft's own page, in your browser. Vega never sees your password.",
               "Girişi tarayıcında, Microsoft'un kendi sayfasında yaparsın. Vega parolanı görmez."))

        self.code_row = QWidget()
        code_lay = QVBoxLayout(self.code_row)
        code_lay.setContentsMargins(0, 0, 0, 0)
        code_lay.setSpacing(6)
        lbl_field = QLabel(tx("If the page asks for a code", "Sayfa kod isterse"))
        lbl_field.setObjectName("LoginField")
        code_lay.addWidget(lbl_field)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.lbl_code = QLabel("")
        self.lbl_code.setFixedHeight(48)
        self.lbl_code.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_code.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 22px; font-weight: 700; letter-spacing: 3px; color: #F1F5F9; "
            "background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; padding: 0 14px;")
        row.addWidget(self.lbl_code, 1)
        self.btn_copy_code = QPushButton(tx("Copy", "Kopyala"))
        self.btn_copy_code.setCursor(Qt.PointingHandCursor)
        self.btn_copy_code.setStyleSheet(copy_qss)
        self.btn_copy_code.clicked.connect(self._copy_code)
        row.addWidget(self.btn_copy_code)
        code_lay.addLayout(row)
        self.code_row.hide()
        lay.addWidget(self.code_row)

        status = QHBoxLayout()
        status.setSpacing(8)
        self.status_dot = QLabel()
        self.status_dot.setFixedSize(8, 8)
        status.addWidget(self.status_dot)
        self.lbl_ms_status = QLabel("")
        self.lbl_ms_status.setWordWrap(True)
        status.addWidget(self.lbl_ms_status, 1)
        lay.addSpacing(4)
        lay.addLayout(status)
        self.status_dot.hide()
        lay.addSpacing(8)

        self.btn_open_browser = QPushButton(tx("Sign in", "Giriş yap"))
        self.btn_open_browser.setCursor(Qt.PointingHandCursor)
        self.btn_open_browser.setStyleSheet(self._primary_qss)
        self.btn_open_browser.clicked.connect(self._on_open_browser_clicked)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.btn_open_browser, 1)
        self.btn_other_account = QPushButton(tx("Use another account", "Başka hesap kullan"))
        self.btn_other_account.setCursor(Qt.PointingHandCursor)
        self.btn_other_account.setStyleSheet(self._neutral_qss)
        self.btn_other_account.clicked.connect(self._on_other_account_clicked)
        self.btn_other_account.hide()
        buttons.addWidget(self.btn_other_account, 1)
        lay.addLayout(buttons)
        return page

    def _make_offline_page(self, input_qss: str) -> QWidget:
        page, lay = self._make_page(
            tx("Play offline", "Çevrimdışı oyna"),
            tx("No account needed, just a name. Works in single-player worlds and on servers that do not check accounts.",
               "Hesap gerekmez, bir ad yeter. Tek oyunculu dünyalarda ve hesap doğrulamayan sunucularda çalışır."))

        lbl_nick = QLabel(tx("Player name", "Oyuncu adı"))
        lbl_nick.setObjectName("LoginField")
        lay.addWidget(lbl_nick)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.lbl_avatar = QLabel("?")
        self.lbl_avatar.setFixedSize(48, 48)
        self.lbl_avatar.setAlignment(Qt.AlignCenter)
        self.lbl_avatar.setStyleSheet(
            "background-color: #0D0E18; border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px; "
            "font-size: 18px; font-weight: 700; color: #94A3B8;")
        row.addWidget(self.lbl_avatar)
        self.txt_offline_name = QLineEdit()
        self.txt_offline_name.setMaxLength(16)
        self.txt_offline_name.setPlaceholderText("Steve")
        self.txt_offline_name.setStyleSheet(input_qss)
        self.txt_offline_name.textChanged.connect(self._on_offline_name_changed)
        self.txt_offline_name.returnPressed.connect(self._on_offline_submit_clicked)
        row.addWidget(self.txt_offline_name, 1)
        lay.addLayout(row)
        self.lbl_name_error = QLabel("")
        self.lbl_name_error.setFixedHeight(18)  # the field must not move when the message comes and goes
        self.lbl_name_error.setStyleSheet("font-size: 12px; color: #FCA5A5;")
        lay.addWidget(self.lbl_name_error)
        lay.addSpacing(4)

        self.btn_offline_submit = QPushButton(tx("Play with this name", "Bu adla oyna"))
        self.btn_offline_submit.setAutoDefault(False)  # Enter in the name field already submits
        self.btn_offline_submit.setCursor(Qt.PointingHandCursor)
        self.btn_offline_submit.setStyleSheet(self._primary_qss)
        self.btn_offline_submit.clicked.connect(self._on_offline_submit_clicked)
        lay.addWidget(self.btn_offline_submit)

        # Avatar debounce timer
        self._skin_timer = QTimer(self)
        self._skin_timer.setSingleShot(True)
        self._skin_timer.setInterval(500)
        self._skin_timer.timeout.connect(self._fetch_avatar_preview)
        return page

    def _set_status(self, text: str, error: bool = False):
        self.lbl_ms_status.setText(text)
        self.lbl_ms_status.setStyleSheet("color: #FCA5A5;" if error else "color: #CBD5E1;")
        self.status_dot.setStyleSheet(f"background-color: {'#EF4444' if error else '#F59E0B'}; border-radius: 4px;")
        self.status_dot.show()

    def _on_open_browser_clicked(self):
        if self._user_code:
            self._open_microsoft_page()
            return
        self.btn_open_browser.setEnabled(False)
        self._set_status(tx("Getting a code from Microsoft...", "Microsoft'tan kod alınıyor..."))
        self._login_worker = LoginWorkerThread(self.lang, parent=self)
        self._login_worker.code_ready.connect(self._on_code_ready)
        self._login_worker.code_accepted.connect(self._on_code_accepted)
        self._login_worker.finished_login.connect(self._on_login_finished)
        self._login_worker.start()

    def _sign_in_link(self) -> str:
        return f"{self._page_url}?otc={self._user_code}"  # otc fills the code in

    def _open_microsoft_page(self):
        QDesktopServices.openUrl(QUrl(self._sign_in_link()))

    def _on_other_account_clicked(self):
        # Microsoft's page takes the account the browser is signed in to; a private window has none
        QApplication.clipboard().setText(self._sign_in_link())
        self._set_status(tx("Link copied. Paste it into a private (incognito) browser window.",
                            "Bağlantı kopyalandı. Tarayıcıda gizli pencere açıp yapıştır."))

    def _copy_code(self):
        QApplication.clipboard().setText(self._user_code)
        self.btn_copy_code.setText(tx("Copied", "Kopyalandı"))

    def _on_code_ready(self, code: str, page_url: str):
        self._user_code, self._page_url = code, page_url
        self.lbl_code.setText(code)
        self.btn_copy_code.setText(tx("Copy", "Kopyala"))
        self.code_row.show()
        self.btn_other_account.show()
        # the next step is in the browser, so the button here steps back
        self.btn_open_browser.setText(tx("Open the page again", "Sayfayı yeniden aç"))
        self.btn_open_browser.setStyleSheet(self._neutral_qss)
        self.btn_open_browser.setEnabled(True)
        self._set_status(tx("Waiting for your sign-in in the browser", "Tarayıcıda giriş yapman bekleniyor"))
        self._open_microsoft_page()

    def _on_code_accepted(self):
        self.code_row.hide()
        self.btn_other_account.hide()
        self.btn_open_browser.setEnabled(False)
        self._set_status(tx("Signed in, connecting to Minecraft...", "Giriş yapıldı, Minecraft'a bağlanılıyor..."))

    def _on_login_finished(self, success: bool, data: object, error_msg: str):
        if success and data:
            self.login_data = data
            self.accept()
            return
        self._user_code = ""
        self.code_row.hide()
        self.btn_other_account.hide()
        self.btn_open_browser.setText(tx("Try again", "Tekrar dene"))
        self.btn_open_browser.setStyleSheet(self._primary_qss)
        self.btn_open_browser.setEnabled(True)
        self._set_status(error_msg, error=True)

    def _on_offline_name_changed(self, text: str):
        self.lbl_name_error.clear()
        self.lbl_avatar.setText(text[:1].upper() or "?")  # until the skin's face arrives
        self._skin_timer.start()

    def _fetch_avatar_preview(self):
        name = self.txt_offline_name.text().strip()
        if len(name) >= 3:
            if self._preview_worker:
                # dropping a running thread here aborted the app while typing during a slow fetch
                park_thread(self._preview_worker, self._preview_worker.preview_loaded)
            self._preview_worker = SkinPreviewThread(name, parent=self)
            self._preview_worker.preview_loaded.connect(self._on_avatar_loaded)
            self._preview_worker.start()

    def _on_avatar_loaded(self, username: str, image_bytes: bytes):
        if self.txt_offline_name.text().strip().lower() == username.lower():
            img = QImage()
            if img.loadFromData(image_bytes):
                pix = QPixmap.fromImage(img).scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.lbl_avatar.setPixmap(pix)

    def _on_offline_submit_clicked(self):
        name = self.txt_offline_name.text().strip()
        if not re.match(r"^[a-zA-Z0-9_]{3,16}$", name):
            self.lbl_name_error.setText(tx("3-16 characters: letters, digits and underscores only.",
                                           "3-16 karakter: harf, rakam ve alt çizgi. Boşluk ve Türkçe harf olmaz."))
            return

        profiles = getattr(self.parent(), "profiles", None) or {}
        self.login_data = create_offline_account(name, [p["path"] for p in profiles.values()
                                                        if isinstance(p, dict) and p.get("path")])
        self.accept()

    def _cleanup_worker(self):
        if hasattr(self, "_skin_timer") and self._skin_timer.isActive():
            self._skin_timer.stop()
        if self._preview_worker:
            park_thread(self._preview_worker, self._preview_worker.preview_loaded)
            self._preview_worker = None
        if self._login_worker:
            self._login_worker.cancel()
            park_thread(self._login_worker, self._login_worker.code_ready, self._login_worker.finished_login)
            self._login_worker = None

    def accept(self):
        self._cleanup_worker()
        super().accept()

    def reject(self):
        self._cleanup_worker()
        super().reject()

    def closeEvent(self, event):
        self._cleanup_worker()
        super().closeEvent(event)

    def get_account_data(self):
        return self.login_data


# Backwards compatibility alias
MicrosoftLoginDialog = AccountLoginDialog
