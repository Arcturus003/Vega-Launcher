import datetime
import glob
import json
import mmap
import os
import re
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from auth_vault import AuthenticationVault
from i18n import tx
from profile_store import long_path

protect_token = AuthenticationVault.encrypt_secret
unprotect_token = AuthenticationVault.decrypt_secret
needs_rebind_token = AuthenticationVault.needs_rebind
_GOOGLE_DRIVE_DEPS_LOADED = False
RESTORE_JOURNAL = ".vega_restore.json"  # inside .before_restore_*: the restore has not finished


def _ensure_google_drive():
    global _GOOGLE_DRIVE_DEPS_LOADED
    if _GOOGLE_DRIVE_DEPS_LOADED:
        return
    _GOOGLE_DRIVE_DEPS_LOADED = True
    try:
        from google.auth.transport.requests import Request as _Request
        from google.oauth2.credentials import Credentials as _Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow as _Flow
        from googleapiclient.discovery import build as _build
        from googleapiclient.http import MediaFileUpload as _Upload
        globals()["Request"] = _Request
        globals()["Credentials"] = _Credentials
        globals()["InstalledAppFlow"] = _Flow
        globals()["build"] = _build
        globals()["MediaFileUpload"] = _Upload
    except ImportError:
        globals()["Request"] = None
        globals()["Credentials"] = None
        globals()["InstalledAppFlow"] = None
        globals()["build"] = None
        globals()["MediaFileUpload"] = None


def __getattr__(name: str):
    if name in ("Request", "Credentials", "InstalledAppFlow", "build", "MediaFileUpload"):
        _ensure_google_drive()
        return globals().get(name)
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")



def get_base_dir() -> str:
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    data_dir = os.path.join(appdata, ".vega_launcher")
    os.makedirs(data_dir, exist_ok=True)
    return data_dir


@dataclass(frozen=True)
class CloudUploadResult:
    success: bool
    message: str


class GoogleDriveBackupAdapter:
    SCOPES = ["https://www.googleapis.com/auth/drive.file"]

    def __init__(self, base_dir: Optional[str] = None, app_dir: Optional[str] = None):
        self.base_dir = base_dir or get_base_dir()
        self.app_dir = app_dir or os.path.dirname(os.path.abspath(__file__))

    def _find_credentials(self) -> Tuple[Optional[str], bool]:
        candidate_paths = [
            os.path.join(self.base_dir, "credentials.json"),
            os.path.join(self.app_dir, "credentials.json"),
        ]
        if getattr(sys, "frozen", False):
            candidate_paths.append(
                os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "credentials.json")
            )

        unique_candidates: List[str] = []
        for cp in candidate_paths:
            norm_cp = os.path.normpath(cp)
            if norm_cp not in unique_candidates:
                unique_candidates.append(norm_cp)

        invalid_creds_found = False
        for cand in unique_candidates:
            if os.path.exists(cand):
                try:
                    with open(cand, "r", encoding="utf-8") as cf:
                        creds_data = json.load(cf)
                    if isinstance(creds_data, dict) and ("installed" in creds_data or "web" in creds_data):
                        return cand, invalid_creds_found
                    invalid_creds_found = True
                except Exception:
                    invalid_creds_found = True
        return None, invalid_creds_found

    @staticmethod
    def _write_protected_token(token_path: str, raw_token_json: str) -> bool:
        protected = protect_token(raw_token_json)
        if not protected:
            return False
        tmp_path = token_path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as tf:
                tf.write(protected)
            os.replace(tmp_path, token_path)
            return True
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def upload_archive(
        self,
        zip_path: str,
        on_stage: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int], None]] = None,
        lang: str = "tr",
    ) -> CloudUploadResult:
        creds_path, invalid_creds_found = self._find_credentials()
        if not creds_path:
            if invalid_creds_found:
                if on_stage:
                    on_stage(tx("credentials.json invalid — skipping Drive", "credentials.json geçersiz — Drive atlanıyor", lang))
                if on_progress:
                    on_progress(100)
                return CloudUploadResult(
                    False,
                    tx(" (Drive upload skipped: credentials.json invalid)", " (Drive yüklemesi atlandı: credentials.json geçersiz)", lang)
                )
            if on_stage:
                on_stage(tx("credentials.json not found — skipping Drive", "credentials.json bulunamadı — Drive atlanıyor", lang))
            if on_progress:
                on_progress(100)
            return CloudUploadResult(
                False,
                tx(" (Drive upload skipped: credentials.json not found)", " (Drive yüklemesi atlandı: credentials.json bulunamadı)", lang)
            )

        token_path = os.path.join(self.base_dir, "token.json")
        media = None
        _ensure_google_drive()
        try:
            if on_stage:
                on_stage(tx("Connecting to Google Drive...", "Google Drive'a bağlanılıyor...", lang))
            if on_progress:
                on_progress(55)

            creds = None
            if os.path.exists(token_path):
                try:
                    with open(token_path, "r", encoding="utf-8") as f:
                        token_content = f.read().strip()
                    if token_content.startswith("dpapi:"):
                        decrypted_json = unprotect_token(token_content)
                        token_info = json.loads(decrypted_json)
                        creds = Credentials.from_authorized_user_info(token_info, self.SCOPES)
                        if needs_rebind_token(token_content) and sys.platform == "win32":
                            try:
                                if not self._write_protected_token(token_path, decrypted_json):
                                    print("[BackupManager] Warning: could not re-encrypt Google Drive token with DPAPI.")
                            except Exception as e:
                                print(f"[BackupManager] Warning: token rebind failed: {e}")
                    else:
                        creds = Credentials.from_authorized_user_file(token_path, self.SCOPES)
                        if creds and creds.valid and sys.platform == "win32":
                            try:
                                if not self._write_protected_token(token_path, token_content):
                                    print("[BackupManager] Warning: could not migrate Google Drive token to DPAPI.")
                            except Exception as e:
                                print(f"[BackupManager] Warning: token migration failed: {e}")
                except Exception:
                    creds = None

            token_save_note = ""
            if not creds or not creds.valid:
                login_msg = tx("Sign in with your Google account (opening browser)...", "Google hesabınızla giriş yapın (tarayıcı açılıyor)...", lang)
                flow_err = None
                if creds and creds.expired and creds.refresh_token:
                    try:
                        creds.refresh(Request())
                    except Exception as e:
                        from google.auth.exceptions import RefreshError
                        if not isinstance(e, RefreshError) or e.retryable:  # offline or Google is down: signing in again cannot help
                            return CloudUploadResult(False, tx(" (Drive upload skipped: Google could not be reached)",
                                                               " (Drive yüklemesi atlandı: Google'a ulaşılamadı)", lang))
                        if on_stage:
                            on_stage(login_msg)
                        try:
                            flow = InstalledAppFlow.from_client_secrets_file(creds_path, self.SCOPES)
                            creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=180)
                        except Exception as e:
                            flow_err = str(e)
                else:
                    if on_stage:
                        on_stage(login_msg)
                    try:
                        flow = InstalledAppFlow.from_client_secrets_file(creds_path, self.SCOPES)
                        creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=180)
                    except Exception as e:
                        flow_err = str(e)

                if flow_err or not creds or not getattr(creds, "valid", False):
                    err_detail = tx(" (Google Drive sign-in failed)", " (Google Drive girişi başarısız oldu)", lang)
                    if flow_err:
                        err_detail = tx(f" (Google Drive sign-in failed: {flow_err})",
                                        f" (Google Drive girişi başarısız oldu: {flow_err})", lang)
                    if on_stage:
                        on_stage(tx("Google Drive sign-in failed", "Google Drive girişi başarısız oldu", lang))
                    return CloudUploadResult(False, err_detail)

                try:
                    token_str = creds.to_json()
                    if not self._write_protected_token(token_path, token_str):
                        print("[BackupManager] Warning: Google Drive token could not be protected with DPAPI; sign-in will be required again.")
                        token_save_note = tx(
                            " (Note: session could not be saved securely; you may need to sign in again next time)",
                            " (Not: oturum güvenli kaydedilemedi; bir sonraki yedekte tekrar giriş gerekebilir)",
                            lang,
                        )
                except Exception as e:
                    print(f"[BackupManager] Error saving protected token: {e}")
                    token_save_note = tx(
                        " (Note: session could not be saved; you may need to sign in again next time)",
                        " (Not: oturum kaydedilemedi; bir sonraki yedekte tekrar giriş gerekebilir)",
                        lang,
                    )

            service = build("drive", "v3", credentials=creds)

            folder_name = "mc server"
            query = f"name='{folder_name}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
            response = service.files().list(q=query, spaces="drive", fields="files(id, name)").execute()
            folders = response.get("files", [])

            if not folders:
                folder_metadata = {
                    "name": folder_name,
                    "mimeType": "application/vnd.google-apps.folder",
                }
                folder = service.files().create(body=folder_metadata, fields="id").execute()
                folder_id = folder.get("id")
            else:
                folder_id = folders[0].get("id")

            file_metadata = {
                "name": os.path.basename(zip_path),
                "parents": [folder_id],
            }
            media = MediaFileUpload(zip_path, mimetype="application/zip", resumable=True)

            if on_stage:
                on_stage(tx("Uploading to Google Drive...", "Google Drive'a yükleniyor...", lang))
            if on_progress:
                on_progress(60)

            request = service.files().create(body=file_metadata, media_body=media, fields="id")
            import httplib2
            response, drops = None, 0
            while response is None:
                try:
                    status, response = request.next_chunk(num_retries=5)  # its retries cover only error answers from Google
                    drops = 0
                except (OSError, httplib2.HttpLib2Error):  # connection lost: the next call goes on where the upload stopped
                    drops += 1
                    if drops > 5:
                        raise
                    time.sleep(2 ** drops)
                    continue
                if status:
                    upload_pct = int(status.progress() * 40)
                    if on_progress:
                        on_progress(60 + upload_pct)
                    if on_stage:
                        on_stage(
                            tx(f"Uploading to Google Drive... {60 + upload_pct}%", f"Google Drive'a yükleniyor... %{60 + upload_pct}", lang)
                        )

            if on_progress:
                on_progress(100)
            return CloudUploadResult(True, token_save_note)
        except Exception as e:
            return CloudUploadResult(
                False,
                tx(f" (Drive upload failed: {str(e)})", f" (Drive yüklemesi başarısız: {str(e)})", lang)
            )
        finally:
            if media is not None:
                for stream_attr in ("_fd", "_stream", "stream"):
                    st = getattr(media, stream_attr, None)
                    if st and hasattr(st, "close"):
                        try:
                            st.close()
                        except Exception:
                            pass
            media = None


# A running game holds a mandatory lock on this file: reading it fails, and it carries no world data.
SESSION_LOCK = "session.lock"


def is_world_dir_locked(world_dir: str) -> bool:
    """True while a game or server holds the world. Windows lets a locked file be opened, only reading it fails."""
    try:
        with open(os.path.join(world_dir, SESSION_LOCK), "rb") as f:
            f.read(1)
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _walk(folder: str):
    """os.walk that stops at a folder it cannot read: a backup without the world's blocks must not count as done."""
    def stop(error: OSError):
        raise error
    return os.walk(folder, onerror=stop)


def _add_to_zip(zipf: zipfile.ZipFile, path: str, arcname: str) -> None:
    """Add one file, also a database that a running plugin holds locked (LuckPerms): Windows refuses to read it,
    but not to map it into memory."""
    with open(path, "rb") as f:
        try:
            f.read(1)
        except PermissionError:
            info = zipfile.ZipInfo.from_file(path, arcname, strict_timestamps=False)
            info.compress_type = zipf.compression
            data = b""
            if info.file_size:
                # shortcut: the whole file goes through memory, since a mapping kept open stops the plugin from
                # shrinking its file; copy in parts if locked databases of several GB turn up
                with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as view:
                    data = view[:]
            zipf.writestr(info, data)
            return
    zipf.write(path, arcname)


class BackupManager:
    """Deep module encapsulating server/world ZIP backup creation, ZipSlip-safe restore, and cloud upload coordination."""

    @staticmethod
    def write_zip(files: List[Tuple[str, str]], zip_path: str, on_file: Optional[Callable[[int], None]] = None,
                  comment: str = "") -> int:
        """Zip (path, arcname) pairs through a .part file: an unreadable file raises and leaves no half backup behind.
        A file deleted since it was listed is left out (a plugin's temporary file), unless the world needs it (a mod too)."""
        os.makedirs(os.path.dirname(os.path.abspath(zip_path)), exist_ok=True)
        part = zip_path + ".part"
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as zipf:
                zipf.comment = comment.encode("utf-8")
                for i, (file_path, arcname) in enumerate(files):
                    try:
                        _add_to_zip(zipf, file_path, arcname)
                    except FileNotFoundError:
                        if arcname.lower().endswith((".mca", "level.dat", ".jar")):
                            raise
                    if on_file:
                        on_file(i + 1)
            os.replace(part, zip_path)
        except BaseException:
            try:
                os.remove(part)
            except OSError:
                pass
            raise
        return len(files)

    @staticmethod
    def collect_server_backup_files(server_dir: str) -> List[Tuple[str, str]]:
        files_to_zip: List[Tuple[str, str]] = []
        if not server_dir or not os.path.exists(server_dir):
            return files_to_zip
        server_dir = long_path(server_dir)
        from server_instance import PACK_DIRS, ServerInstance
        inst = ServerInstance(server_dir)
        content_dirs = {"plugins", "mods", *PACK_DIRS, *inst.synced_dirs()}
        level = inst.read_properties().level_name or "world"
        level = os.path.normpath(level).split(os.sep)[0]  # "saves/myworld" lives in the top folder "saves"
        for item in os.listdir(server_dir):
            item_path = os.path.join(server_dir, item)
            if os.path.isdir(item_path):
                is_world = item.startswith("world") or item == level or item.startswith(level + "_") \
                    or os.path.isfile(os.path.join(item_path, "level.dat"))  # worlds a plugin made have any name
                if is_world or item in content_dirs:
                    for root, _, files in _walk(item_path):
                        for file in files:
                            if file == SESSION_LOCK:
                                continue
                            file_path = os.path.join(root, file)
                            arcname = os.path.relpath(file_path, server_dir)
                            files_to_zip.append((file_path, arcname))
            else:
                if item.lower().endswith((".json", ".properties", ".yml")) or item == "server-icon.png":
                    files_to_zip.append((item_path, item))
        return files_to_zip

    @classmethod
    def create_server_archive(
        cls,
        server_dir: str,
        timestamp: Optional[str] = None,
        on_stage: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int], None]] = None,
        lang: str = "tr",
    ) -> str:
        backups_dir = os.path.join(server_dir, "backups")
        os.makedirs(backups_dir, exist_ok=True)
        stamp = timestamp or datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        server_name = os.path.basename(os.path.normpath(server_dir))
        zip_path = os.path.join(backups_dir, f"{server_name}_{stamp}.zip")

        if on_stage:
            on_stage(tx("Scanning files...", "Dosyalar taranıyor...", lang))
        if on_progress:
            on_progress(0)

        files_to_zip = cls.collect_server_backup_files(server_dir)
        total_files = len(files_to_zip)
        if on_stage:
            on_stage(tx(f"Creating ZIP... (0/{total_files})", f"ZIP oluşturuluyor... (0/{total_files})", lang))

        def _on_file(done: int) -> None:
            if on_progress:
                on_progress(int(done / total_files * 50))
            if on_stage and (done % 50 == 0 or done == total_files):
                on_stage(tx(f"Creating ZIP... ({done}/{total_files})", f"ZIP oluşturuluyor... ({done}/{total_files})", lang))

        cls.write_zip(files_to_zip, zip_path, _on_file, comment=cls.server_engine(server_dir))
        return zip_path

    @staticmethod
    def server_engine(server_dir: str) -> str:
        """Like "Fabric 1.20.1", or "" when unknown. A backup keeps it as its zip comment, since it leaves the engine out."""
        from runtime_provisioner import RuntimeProvisioner
        engine = RuntimeProvisioner.active_server_engine(server_dir)
        if not engine or not engine.mc_version:
            return ""
        return f"{ {'neoforge': 'NeoForge'}.get(engine.loader, engine.loader.capitalize())} {engine.mc_version}"

    @staticmethod
    def backup_engine(zip_path: str) -> str:
        """server_engine() at the time of the backup; "" for a backup made before this was recorded."""
        try:
            with zipfile.ZipFile(zip_path) as z:
                return z.comment.decode("utf-8", "replace")
        except (OSError, zipfile.BadZipFile):
            return ""

    @classmethod
    def run_server_backup(
        cls,
        server_dir: str,
        delete_local: bool = False,
        on_stage: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int], None]] = None,
        before_archive: Optional[Callable[[], None]] = None,
        after_archive: Optional[Callable[[], None]] = None,
        cloud_adapter: Optional[GoogleDriveBackupAdapter] = None,
        lang: str = "tr",
    ) -> Tuple[bool, str]:
        try:
            if before_archive:
                before_archive()
            try:
                zip_path = cls.create_server_archive(
                    server_dir, on_stage=on_stage, on_progress=on_progress, lang=lang
                )
            finally:
                if after_archive:
                    after_archive()

            adapter = cloud_adapter or GoogleDriveBackupAdapter()
            upload_res = adapter.upload_archive(zip_path, on_stage=on_stage, on_progress=on_progress, lang=lang)
            if upload_res.success:
                if delete_local:
                    deleted = False
                    last_err = ""
                    for attempt in range(4):
                        try:
                            if os.path.exists(zip_path):
                                os.remove(zip_path)
                            deleted = True
                            break
                        except Exception as e:
                            last_err = str(e)
                            time.sleep(0.15 * (attempt + 1))
                    if not deleted:
                        return (
                            True,
                            tx(f"Backup created and uploaded to Google Drive, but local copy could not be deleted: {last_err}", f"Yedek alındı ve Google Drive'a yüklendi ancak yerel kopya silinemedi: {last_err}", lang),
                        )
                    return (
                        True,
                        tx("Backup created, uploaded to Google Drive, and local copy deleted!", "Yedek alındı, Google Drive'a yüklendi ve yerel kopya silindi!", lang)
                    )
                return (
                    True,
                    tx("Backup created and uploaded to Google Drive!", "Yedek alındı ve Google Drive'a yüklendi!", lang)
                )
            return (
                True,
                tx(f"Backup created{upload_res.message}", f"Yedek alındı{upload_res.message}", lang)
            )
        except Exception as e:
            return (
                False,
                tx(f"Backup error: {str(e)}", f"Yedek alma hatası: {str(e)}", lang)
            )

    @staticmethod
    def _undo_restore(target_dir: str, aside: str) -> None:
        """Put the files set aside in `aside` back. Does nothing without the journal: then no restore was under way."""
        from copy_assets import rmtree_readonly
        journal = os.path.join(aside, RESTORE_JOURNAL)
        try:
            with open(journal, encoding="utf-8") as f:
                added = json.load(f)  # what the archive brought and the server did not have before
        except (OSError, ValueError):
            return
        if any(t in ("", ".", "..") or os.path.basename(t) != t for t in added):
            return  # not ours: a server folder can come from someone else, and these get deleted
        # Restore every entry independently so one locked file never strands the rest in `aside`.
        complete = True
        for top in added + [n for n in os.listdir(aside) if n != RESTORE_JOURNAL]:
            new, old = os.path.join(target_dir, top), os.path.join(aside, top)
            try:
                if os.path.isdir(new):
                    rmtree_readonly(new)
                elif os.path.lexists(new):
                    os.remove(new)
                if top not in added:
                    os.rename(old, new)
            except OSError:
                complete = False
        if complete:  # otherwise the journal stays and the next start tries again
            try:
                os.remove(journal)
                os.rmdir(aside)
            except OSError:
                pass

    @staticmethod
    def recover_interrupted_restores(servers_dir: str) -> None:
        """Undo restores cut short by a power cut or a killed launcher. Only call while no restore can be running."""
        for journal in glob.glob(os.path.join(glob.escape(servers_dir), "*", ".before_restore_*", RESTORE_JOURNAL)):
            aside = long_path(os.path.dirname(journal))
            try:
                BackupManager._undo_restore(os.path.dirname(aside), aside)
            except OSError as e:
                print(f"[Backup] Could not undo the interrupted restore in {aside}: {e}")

    @staticmethod
    def restore_archive_safely(zip_path: str, target_dir: str) -> None:
        """Replace what the archive contains: newer region files and mods must not survive next to the old ones.
        The current files are set aside first and come back if anything fails."""
        from copy_assets import rmtree_readonly
        target_dir = long_path(target_dir)
        os.makedirs(target_dir, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zipf:
            tops = set()
            members = []
            for info in zipf.infolist():
                parts = [p for p in re.split(r"[\\/]", os.path.splitdrive(info.filename)[1]) if p not in ("", ".", "..")]
                if not parts or parts[0].lower() == "backups":  # never touch the folder that holds the archive
                    continue
                tops.add(parts[0])
                members.append(info)
            aside = tempfile.mkdtemp(prefix=".before_restore_", dir=target_dir)
            journal = os.path.join(aside, RESTORE_JOURNAL)
            try:
                with open(journal, "w", encoding="utf-8") as f:
                    json.dump([t for t in tops if not os.path.lexists(os.path.join(target_dir, t))], f)
                    f.flush()
                    os.fsync(f.fileno())  # must be on disk before the first file moves
                for top in tops:
                    current = os.path.join(target_dir, top)
                    if os.path.lexists(current):
                        os.rename(current, os.path.join(aside, top))
                # ZipFile.extract already strips "..", drive letters and absolute paths (no ZipSlip).
                for info in members:
                    zipf.extract(info, target_dir)
                os.remove(journal)  # from here on the restore counts as finished
            except BaseException:
                BackupManager._undo_restore(target_dir, aside)
                raise
        try:
            rmtree_readonly(aside)
        except OSError:
            pass

    @staticmethod
    def create_world_archive(base_zip_without_ext: str, world_dir: str,
                             on_file: Optional[Callable[[int], None]] = None) -> str:
        if not world_dir or not os.path.isdir(world_dir):
            raise FileNotFoundError(f"World directory not found: {world_dir}")
        zip_path = f"{base_zip_without_ext}.zip"
        BackupManager.write_zip(BackupManager.collect_world_files(world_dir), zip_path, on_file)
        return zip_path

    @staticmethod
    def collect_world_files(world_dir: str) -> List[Tuple[str, str]]:
        world_dir = long_path(world_dir)
        return [
            (os.path.join(root, file), os.path.relpath(os.path.join(root, file), world_dir))
            for root, _, files in _walk(world_dir) for file in files if file != SESSION_LOCK
        ]

    @staticmethod
    def list_backups(target_dir: str) -> List[str]:
        if not target_dir:
            return []
        backups_dir = os.path.join(target_dir, "backups")
        if not os.path.exists(backups_dir):
            return []
        try:
            return [f for f in os.listdir(backups_dir) if f.lower().endswith(".zip")]
        except OSError:
            return []
