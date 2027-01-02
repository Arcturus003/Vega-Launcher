"""Internet address for servers of any Minecraft version: Playit's own background program, run next
to the server. Nothing is downloaded or started before the user allowed it for that server."""
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import threading
import webbrowser

from net import requests
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QMessageBox

from i18n import tx

# Pinned: every user runs exactly the file that was checked. A new version means a new URL and a new hash.
VERSION = "2.1.1"
URL = f"https://github.com/playit-cloud/playit-agent/releases/download/v{VERSION}/playitd-windows-x86_64-signed.exe"
SHA256 = "7b39d362b045b929e93c52a389172bfc0f323c4e0578255854391a9478d0b636"
API = "https://api.playit.gg"


class PlayitError(Exception):
    """The API refused; str() is its short reason, e.g. "RequiresVerifiedAccount"."""


class PlayitKeyError(PlayitError):
    """The stored key is no longer valid: the user removed this computer from their Playit account."""


def exe_path(folder: str) -> str:
    return os.path.join(folder, "playitd.exe")


def secret_path(folder: str) -> str:
    return os.path.join(folder, "playit_secret.txt")


def is_verified(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest() == SHA256
    except OSError:
        return False


def download(folder: str, is_cancelled=lambda: False) -> None:
    os.makedirs(folder, exist_ok=True)
    part = exe_path(folder) + ".part"
    try:
        with requests.get(URL, stream=True, timeout=20) as r:
            r.raise_for_status()
            with open(part, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    if is_cancelled():
                        return
                    f.write(chunk)
        if not is_verified(part):
            raise PlayitError("hash mismatch")
        os.replace(part, exe_path(folder))
    finally:
        try:
            os.remove(part)
        except OSError:
            pass


def call(path: str, body: dict, secret: str = ""):
    r = requests.post(API + path, json=body, timeout=15, headers={"Authorization": f"Agent-Key {secret}"} if secret else {})
    if r.status_code == 429:
        raise requests.ConnectionError("too many requests")
    answer = r.json()
    if answer.get("status") != "success":
        data = answer.get("data")
        if isinstance(data, dict):
            raise (PlayitKeyError if data.get("type") == "auth" else PlayitError)(str(data.get("message") or data))
        raise PlayitError(str(data))
    return answer.get("data")


def new_claim_code() -> str:
    return secrets.token_hex(5)


def claim_url(code: str) -> str:
    return f"https://playit.gg/claim/{code}"


def claim_state(code: str) -> str:
    """WaitingForUserVisit, WaitingForUser, UserAccepted or UserRejected."""
    return call("/claim/setup", {"code": code, "agent_type": "self-managed", "version": f"Vega Launcher (playitd {VERSION})"})


def save_secret(folder: str, code: str) -> None:
    """Plain text like Playit's own secret file: the program has to read it, and its command line is visible to others."""
    secret = call("/claim/exchange", {"code": code})["secret_key"]
    with open(secret_path(folder), "w", encoding="utf-8") as f:
        f.write(secret)


def read_secret(folder: str) -> str:
    try:
        with open(secret_path(folder), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _is_for(tunnel: dict, port: int) -> bool:
    fields = {f["name"]: f["value"] for f in (tunnel.get("agent_config") or {}).get("fields") or []}
    return tunnel.get("tunnel_type") == "minecraft-java" and str(fields.get("local_port") or 25565) == str(port)


def find_address(run_data: dict, port: int) -> str:
    return next((t["display_address"] for t in run_data["tunnels"] if _is_for(t, port) and not t.get("disabled_reason")), "")


def create_tunnel(secret: str, agent_id: str, port: int) -> None:
    call("/tunnels/create", {  # /v1/tunnels/create refuses the body its own client describes (tried 2026-12-30)
        "name": f"Vega Launcher {port}", "tunnel_type": "minecraft-java", "port_type": "tcp", "port_count": 1,
        "origin": {"type": "agent", "data": {"agent_id": agent_id, "local_ip": "127.0.0.1", "local_port": port}},
        "enabled": True, "alloc": None, "firewall_id": None, "proxy_protocol": None,
    }, secret)


def start(folder: str) -> subprocess.Popen:
    """Ends by itself when our end of its stdin closes, so it never outlives the launcher, not even after a crash."""
    return subprocess.Popen(
        [exe_path(folder), "--secret-path", secret_path(folder), "--ipc", "stdio", "--log-path", os.path.join(folder, "playitd.log")],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=folder,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _consent_file(folder: str) -> str:
    return os.path.join(folder, "allowed_servers.json")


def _server_key(server_dir: str) -> str:
    return os.path.normcase(os.path.abspath(server_dir))


def read_consent(folder: str, server_dir: str):
    """True, False, or None when the user was not asked for this server yet."""
    try:
        with open(_consent_file(folder), encoding="utf-8") as f:
            answer = json.load(f).get(_server_key(server_dir))
        return answer if isinstance(answer, bool) else None
    except (OSError, ValueError, AttributeError):
        return None


def write_consent(folder: str, server_dir: str, allowed: bool | None) -> None:
    try:
        with open(_consent_file(folder), encoding="utf-8") as f:
            answers = dict(json.load(f))
    except (OSError, ValueError, TypeError):
        answers = {}
    answers[_server_key(server_dir)] = allowed
    os.makedirs(folder, exist_ok=True)
    with open(_consent_file(folder), "w", encoding="utf-8") as f:
        json.dump(answers, f)


def forget_consent(folder: str, server_dir: str) -> None:
    """The server was deleted: a new one in a folder of the same name is asked about again."""
    if read_consent(folder, server_dir) is not None:
        write_consent(folder, server_dir, None)


def open_door_warning() -> str:
    return tx("This server accepts any player name (online-mode is off) and has no whitelist: anyone who knows the address "
              "can join, even under your name. Use the Whitelist button in the Players tab.",
              "Bu sunucu her oyuncu adını kabul ediyor (online-mode kapalı) ve beyaz listesi yok: adresi bilen herkes, senin "
              "adınla bile girebilir. Oyuncular sekmesindeki Beyaz Liste düğmesini kullan.")


def ask_consent(parent, folder: str, server_dir: str, open_door: bool) -> bool:
    """The user's answer for this server; asked once, "No" is the default."""
    known = read_consent(folder, server_dir)
    if known is not None:
        return known
    name = os.path.basename(os.path.normpath(server_dir))
    text = tx(
        f"To give your friends an internet address for \"{name}\", Vega Launcher can use Playit's own background program.\n\n"
        "If you allow it:\n"
        "• playitd.exe (about 8 MB, made by Playit) is downloaded from Playit's official GitHub page. Nothing is installed; "
        "the file stays in the launcher's folder.\n"
        "• It runs only while this server is running.\n"
        "• A Playit page opens in your browser, where you link your own account.\n"
        "• A tunnel is created in your Playit account. Anyone who knows its address can reach this server from the internet.",
        f"\"{name}\" sunucusu için arkadaşlarına internet adresi verebilmen adına Vega Launcher, Playit'in kendi arka plan programını "
        "kullanabilir.\n\n"
        "İzin verirsen:\n"
        "• playitd.exe (yaklaşık 8 MB, yapımcısı Playit) Playit'in resmî GitHub sayfasından indirilir. Kurulum yapılmaz; dosya "
        "launcher klasöründe kalır.\n"
        "• Yalnızca bu sunucu açıkken çalışır.\n"
        "• Tarayıcında bir Playit sayfası açılır, kendi hesabını orada bağlarsın.\n"
        "• Playit hesabında bir tünel oluşturulur. Adresini bilen herkes bu sunucuya internetten ulaşabilir.")
    if open_door:
        text += "\n\n" + tx("WARNING: ", "DİKKAT: ") + open_door_warning()
    text += "\n\n" + tx(
        "If you say no, the server still starts and friends on your network can join. You can change your mind in "
        "Settings > Storage & Updates.\n\nDo you allow it for this server?",
        "Hayır dersen sunucu yine açılır, aynı ağdaki arkadaşların bağlanabilir. Kararını Ayarlar > Depolama & Güncelleme "
        "bölümünden değiştirebilirsin.\n\nBu sunucu için izin veriyor musun?")
    allowed = QMessageBox.warning(parent, tx("Internet address (Playit)", "İnternet adresi (Playit)"), text,
                                  QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
    write_consent(folder, server_dir, allowed)
    return allowed


def revoke(parent, folder: str) -> None:
    """Settings button: forget every answer, the program and the account key."""
    title = tx("Internet address (Playit)", "İnternet adresi (Playit)")
    if not os.path.isdir(folder):
        QMessageBox.information(parent, title, tx("Playit's program was never allowed or refused, so there is nothing to remove.",
                                                  "Playit programı için hiç izin verilmemiş ya da reddedilmemiş, silinecek bir şey yok."))
        return
    if QMessageBox.question(
            parent, title,
            tx("Delete Playit's program, the key of your Playit account on this computer and your permissions? "
               "The launcher asks again the next time such a server starts.",
               "Playit programı, Playit hesabının bu bilgisayardaki anahtarı ve verdiğin izinler silinsin mi? "
               "Böyle bir sunucu yeniden başlatıldığında launcher tekrar sorar."),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
        return
    try:
        if os.path.exists(exe_path(folder)):
            os.remove(exe_path(folder))  # first: it fails while the program runs, and then nothing is half deleted
        shutil.rmtree(folder)
    except OSError:
        QMessageBox.warning(parent, title, tx("Playit is running. Stop the server first, then try again.",
                                              "Playit şu an çalışıyor. Önce sunucuyu durdur, sonra tekrar dene."))
        return
    QMessageBox.information(parent, title, tx(
        "Deleted. The tunnel stays in your Playit account; you can delete it at playit.gg.",
        "Silindi. Tünel Playit hesabında durur; istersen playit.gg üzerinden silebilirsin."))


class PlayitAgentThread(QThread):
    log_ready = Signal(str)
    address_ready = Signal(str)

    def __init__(self, folder: str, port: int, lang: str = "tr"):
        super().__init__()
        self.folder, self.port, self.lang = folder, port, lang
        self._stop = threading.Event()
        self._process = None

    def cancel(self) -> None:
        self._stop.set()
        self._close_stdin()

    def _close_stdin(self) -> None:
        try:
            if self._process:
                self._process.stdin.close()
        except OSError:
            pass

    def run(self) -> None:
        try:
            self._run()
        except (PlayitError, requests.RequestException, OSError, ValueError, KeyError) as e:
            if not self._stop.is_set():
                self.log_ready.emit(tx(f"[WARNING] No internet address: Playit failed ({e}). The server itself keeps running.",
                                       f"[UYARI] İnternet adresi alınamadı: Playit hata verdi ({e}). Sunucu çalışmaya devam ediyor.", self.lang))
        finally:
            self._close_stdin()
            if self._process:
                try:
                    self._process.wait(5)
                except subprocess.TimeoutExpired:
                    self._process.kill()

    def _run(self) -> None:
        if not is_verified(exe_path(self.folder)):
            self.log_ready.emit(tx("[INFO] Downloading Playit's program...", "[BİLGİ] Playit programı indiriliyor...", self.lang))
            download(self.folder, self._stop.is_set)
        run_data = None
        while run_data is None and not self._stop.is_set():
            if not read_secret(self.folder) and not self._link_account():
                return
            try:
                run_data = self._retry(lambda: call("/v1/agents/rundata", {}, read_secret(self.folder)))
            except PlayitKeyError:
                os.remove(secret_path(self.folder))
        if self._stop.is_set():
            return
        self._process = start(self.folder)
        if self._stop.is_set():
            return
        secret, created, tries = read_secret(self.folder), False, 0
        while not (address := find_address(run_data, self.port)):
            if not created and not run_data["pending"]:
                try:
                    create_tunnel(secret, run_data["agent_id"], self.port)
                    created = True
                except PlayitError as e:  # a new account link gets this until playitd has reported in, about 2 s after start
                    tries += 1
                    if str(e) != "AgentVersionTooOld" or tries >= 10:
                        raise
            if self._stop.wait(3):
                return
            run_data = self._retry(lambda: call("/v1/agents/rundata", {}, secret))
            if run_data is None:
                return
        self.address_ready.emit(address)
        while not self._stop.wait(2):
            if self._process.poll() is not None:
                raise PlayitError(f"playitd exit code {self._process.returncode}")

    def _retry(self, request):
        """The answer, or None when stopped meanwhile. A lost connection is waited out, a refusal is not."""
        while not self._stop.is_set():
            try:
                return request()
            except requests.RequestException:
                self._stop.wait(5)
        return None

    def _link_account(self) -> bool:
        code, opened = new_claim_code(), False
        while not self._stop.is_set():
            try:
                state = self._retry(lambda: claim_state(code))
                if state == "UserAccepted":
                    save_secret(self.folder, code)
                    return True
            except PlayitError as e:
                if str(e) == "CodeExpired":
                    code, opened = new_claim_code(), False
                elif str(e) not in ("NotAccepted", "NotSetup"):  # accepted a moment ago: the key is not ready yet
                    raise
                state = ""
            if state == "UserRejected":
                self.log_ready.emit(tx("[INFO] You refused the link on Playit's page, so there is no internet address.",
                                       "[BİLGİ] Playit sayfasında bağlantıyı reddettin, bu yüzden internet adresi yok.", self.lang))
                return False
            if state and not opened:
                opened = True
                webbrowser.open(claim_url(code))
                self.log_ready.emit(tx(f"[SYSTEM] Link your Playit account in the browser page that opened: {claim_url(code)}",
                                       f"[SİSTEM] Açılan tarayıcı sayfasında Playit hesabını bağla: {claim_url(code)}", self.lang))
            self._stop.wait(3)
        return False
