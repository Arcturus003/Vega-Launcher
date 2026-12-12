import datetime
import json
import os
import shutil
import sys
import zipfile
from dataclasses import dataclass
from typing import Callable, List, Optional, Protocol, Tuple

from auth_vault import AuthenticationVault
from i18n import tx

protect_token = AuthenticationVault.encrypt_secret
unprotect_token = AuthenticationVault.decrypt_secret
needs_rebind_token = AuthenticationVault.needs_rebind
_GOOGLE_DRIVE_DEPS_LOADED = False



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



def _default_base_dir() -> str:
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    data_dir = os.path.join(appdata, ".vega_launcher")
    os.makedirs(data_dir, exist_ok=True)
    return data_dir


@dataclass(frozen=True)
class CloudUploadResult:
    success: bool
    message: str


class CloudBackupAdapter(Protocol):
    def upload_archive(
        self,
        zip_path: str,
        on_stage: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int], None]] = None,
    ) -> CloudUploadResult: ...


class GoogleDriveBackupAdapter:
    SCOPES = ["https://www.googleapis.com/auth/drive.file"]

    def __init__(self, base_dir: Optional[str] = None, app_dir: Optional[str] = None):
        self.base_dir = base_dir or _default_base_dir()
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
                                self._write_protected_token(token_path, decrypted_json)
                            except Exception:
                                pass
                    else:
                        creds = Credentials.from_authorized_user_file(token_path, self.SCOPES)
                        if creds and creds.valid and sys.platform == "win32":
                            try:
                                self._write_protected_token(token_path, token_content)
                            except Exception:
                                pass
                except Exception:
                    creds = None

            if not creds or not creds.valid:
                login_msg = tx("Sign in with your Google account (opening browser)...", "Google hesabınızla giriş yapın (tarayıcı açılıyor)...", lang)
                flow_err = None
                if creds and creds.expired and creds.refresh_token:
                    try:
                        creds.refresh(Request())
                    except Exception:
                        if on_stage:
                            on_stage(login_msg)
                        try:
                            flow = InstalledAppFlow.from_client_secrets_file(creds_path, self.SCOPES)
                            creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=45)
                        except Exception as e:
                            flow_err = str(e)
                else:
                    if on_stage:
                        on_stage(login_msg)
                    try:
                        flow = InstalledAppFlow.from_client_secrets_file(creds_path, self.SCOPES)
                        creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=45)
                    except Exception as e:
                        flow_err = str(e)

                if flow_err or not creds or not getattr(creds, "valid", False):
                    err_detail = f" (Drive auth error: {flow_err})" if flow_err else " (Drive authentication failed)"
                    if on_stage:
                        on_stage(tx("Google Drive sign-in failed", "Google Drive girişi başarısız oldu", lang))
                    return CloudUploadResult(False, err_detail)

                try:
                    token_str = creds.to_json()
                    self._write_protected_token(token_path, token_str)
                except Exception as e:
                    print(f"Error saving protected token: {e}")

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
            response = None
            while response is None:
                status, response = request.next_chunk()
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
            return CloudUploadResult(True, "")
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


class BackupManager:
    """Deep module encapsulating server/world ZIP backup creation, ZipSlip-safe restore, and cloud upload coordination."""

    @staticmethod
    def collect_server_backup_files(server_dir: str) -> List[Tuple[str, str]]:
        files_to_zip: List[Tuple[str, str]] = []
        if not server_dir or not os.path.exists(server_dir):
            return files_to_zip
        from server_instance import ServerInstance
        level = ServerInstance(server_dir).read_properties().level_name or "world"
        for item in os.listdir(server_dir):
            item_path = os.path.join(server_dir, item)
            if os.path.isdir(item_path):
                is_world = item.startswith("world") or item == level or item.startswith(level + "_")
                if is_world or item in ("plugins", "mods", "config"):
                    for root, _, files in os.walk(item_path):
                        for file in files:
                            file_path = os.path.join(root, file)
                            arcname = os.path.relpath(file_path, server_dir)
                            files_to_zip.append((file_path, arcname))
            else:
                if item.lower().endswith((".json", ".properties")):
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

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
            for i, (file_path, arcname) in enumerate(files_to_zip):
                zipf.write(file_path, arcname)
                if total_files > 0 and on_progress:
                    on_progress(int((i + 1) / total_files * 50))
                if on_stage and ((i + 1) % 50 == 0 or i + 1 == total_files):
                    on_stage(tx(f"Creating ZIP... ({i + 1}/{total_files})", f"ZIP oluşturuluyor... ({i + 1}/{total_files})", lang))
        return zip_path

    @classmethod
    def create_server_backup(
        cls,
        server_dir: str,
        zip_path: Optional[str] = None,
        label: Optional[str] = None,
    ) -> Tuple[str, int]:
        """Create a server ZIP archive at `zip_path` (or inside `<server_dir>/backups/`) and return `(zip_path, file_count)`."""
        if not zip_path:
            backups_dir = os.path.join(server_dir, "backups")
            os.makedirs(backups_dir, exist_ok=True)
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            server_name = os.path.basename(os.path.normpath(server_dir))
            safe_label = ""
            if label:
                import re as _re
                cleaned = _re.sub(r'[<>:"/\\|?*]', "", label).strip()
                if cleaned:
                    safe_label = f"_{cleaned}"
            zip_path = os.path.join(backups_dir, f"{server_name}_{stamp}{safe_label}.zip")
        else:
            os.makedirs(os.path.dirname(os.path.abspath(zip_path)), exist_ok=True)

        files_to_zip = cls.collect_server_backup_files(server_dir)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
            for file_path, arcname in files_to_zip:
                zipf.write(file_path, arcname)
        return zip_path, len(files_to_zip)


    @classmethod
    def run_server_backup(
        cls,
        server_dir: str,
        delete_local: bool = False,
        on_stage: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int], None]] = None,
        before_archive: Optional[Callable[[], None]] = None,
        after_archive: Optional[Callable[[], None]] = None,
        cloud_adapter: Optional[CloudBackupAdapter] = None,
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
            try:
                upload_res = adapter.upload_archive(
                    zip_path, on_stage=on_stage, on_progress=on_progress, lang=lang
                )
            except TypeError:
                upload_res = adapter.upload_archive(
                    zip_path, on_stage=on_stage, on_progress=on_progress
                )
            if upload_res.success:
                if delete_local:
                    import time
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
    def restore_archive_safely(zip_path: str, target_dir: str) -> None:
        # ZipFile.extract already strips "..", drive letters and absolute paths (no ZipSlip).
        with zipfile.ZipFile(zip_path, "r") as zipf:
            zipf.extractall(target_dir)

    @staticmethod
    def create_world_archive(base_zip_without_ext: str, world_dir: str) -> str:
        if not world_dir or not os.path.isdir(world_dir):
            raise FileNotFoundError(f"World directory not found: {world_dir}")
        return shutil.make_archive(base_zip_without_ext, "zip", world_dir)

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
