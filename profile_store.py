from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from auth_vault import AuthenticationVault

protect_token = AuthenticationVault.encrypt_secret
unprotect_token = AuthenticationVault.decrypt_secret
needs_rebind_token = AuthenticationVault.needs_rebind


def sort_profiles_by_recent(profiles: dict[str, dict]) -> list[str]:
    """Profile ids, most recently played first; ones never played keep their order at the end."""
    played = sorted(
        (pid for pid, p in profiles.items() if (p or {}).get("last_played")),
        key=lambda pid: profiles[pid]["last_played"],
        reverse=True,
    )
    seen = set(played)
    return played + [pid for pid in profiles if pid not in seen]


DEFAULT_SETTINGS: dict[str, Any] = {

    "language": "tr",
    "window_size": "auto",
    "last_width": 1350,
    "last_height": 755,
    "on_launch": "minimize",
    "default_ram": 4096,
    "java_path": "",
    "jvm_args": "",
    "custom_bg": "",
    "last_server": "",
    "theme": "electric_amethyst",
    "particles_enabled": True,
    "particle_preset": "portal",
    "particle_opacity": 50,
    "sound_enabled": True,
    "sound_volume": 70,
}


LAUNCHER_MUTEX = "Global\\VegaLauncher_SingleInstance_Mutex"
LAUNCHER_RUNNING_ERROR = (
    "Error: Vega Launcher is open and would overwrite this change on its next save. "
    "Close the launcher and try again."
)


def launcher_is_running() -> bool:
    """True when the GUI holds its single-instance mutex (it keeps config in memory and rewrites it whole)."""
    if sys.platform != "win32":
        return False
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenMutexW(0x00100000, False, LAUNCHER_MUTEX)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: exists, owned by another session
    kernel32.CloseHandle(handle)
    return True


class ProfileAndConfigStore:
    """
    Deep module responsible for launcher_config.json persistence, DPAPI token
    protection/migration, profile directory discovery & path-contained deletion,
    and atomic synchronization with standard Minecraft launchers.
    """

    def __init__(
        self,
        data_dir: Optional[str | Path] = None,
        config_file: Optional[str | Path] = None,
        profiles_dir: Optional[str | Path] = None,
        mc_dir: Optional[str | Path] = None,
        protect_fn: Optional[Callable[[str], str]] = None,
        unprotect_fn: Optional[Callable[[str], str]] = None,
    ):
        self.data_dir = str(data_dir) if data_dir else os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), ".vega_launcher")
        self.config_file = str(config_file) if config_file else os.path.join(self.data_dir, "launcher_config.json")
        self.profiles_dir = str(profiles_dir) if profiles_dir else os.path.join(self.data_dir, "profiles")
        self.mc_dir = str(mc_dir) if mc_dir else os.path.join(os.getenv("APPDATA") or os.path.expanduser("~"), ".minecraft")
        self.protect_fn = protect_fn or protect_token
        self.unprotect_fn = unprotect_fn or unprotect_token

    def ensure_directories(self, initial_settings: Optional[dict] = None) -> None:
        os.makedirs(self.profiles_dir, exist_ok=True)
        if not os.path.exists(self.config_file):
            os.makedirs(os.path.dirname(os.path.abspath(self.config_file)), exist_ok=True)
            settings_to_write = dict(DEFAULT_SETTINGS)
            if isinstance(initial_settings, dict):
                settings_to_write.update(initial_settings)
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(
                    {"profiles": {}, "ms_login": {}, "settings": settings_to_write},
                    f,
                    indent=4,
                )

    def read_raw_config(self) -> dict[str, Any]:
        if not os.path.exists(self.config_file):
            return {"profiles": {}, "ms_login": {}, "settings": dict(DEFAULT_SETTINGS)}
        try:
            with open(self.config_file, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"profiles": {}, "ms_login": {}, "settings": dict(DEFAULT_SETTINGS)}
            return data
        except Exception:
            return {"profiles": {}, "ms_login": {}, "settings": dict(DEFAULT_SETTINGS)}

    def load(self) -> tuple[dict[str, dict], dict[str, Any], dict[str, Any]]:
        settings = dict(DEFAULT_SETTINGS)
        profiles: dict[str, dict] = {}
        ms_login: dict[str, Any] = {}
        load_failed = False
        dirty = False

        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    raw_profiles = data.get("profiles", {})
                    raw_ms_login = data.get("ms_login", {})
                    loaded_settings = data.get("settings", {})
                    if isinstance(loaded_settings, dict):
                        settings.update(loaded_settings)
                    if isinstance(raw_profiles, dict):
                        profiles = raw_profiles
                    if isinstance(raw_ms_login, dict):
                        ms_login = dict(raw_ms_login)
                        migrated_tokens = False
                        raw_acc = ms_login.get("access_token", "")
                        raw_ref = ms_login.get("refresh_token", "")
                        if raw_acc:
                            if needs_rebind_token(str(raw_acc)):
                                migrated_tokens = True
                            dec_acc = self.unprotect_fn(raw_acc)
                            if dec_acc:
                                ms_login["access_token"] = dec_acc
                            else:
                                ms_login.pop("access_token", None)
                                migrated_tokens = True
                        if raw_ref:
                            if needs_rebind_token(str(raw_ref)):
                                migrated_tokens = True
                            dec_ref = self.unprotect_fn(raw_ref)
                            if dec_ref:
                                ms_login["refresh_token"] = dec_ref
                            else:
                                ms_login.pop("refresh_token", None)
                                migrated_tokens = True
                        if migrated_tokens and sys.platform == "win32":
                            self.save(profiles, ms_login, settings)

                    for pid, pdata in profiles.items():
                        if isinstance(pdata, dict):
                            folder_name = pdata.get("name") or pid
                            if pdata.get("path"):
                                folder_name = os.path.basename(pdata["path"])
                            norm_path = os.path.join(self.profiles_dir, folder_name)
                            if pdata.get("path") != norm_path:
                                pdata["path"] = norm_path
                                dirty = True
            except Exception as e:
                print(e)
                load_failed = True
                profiles = {}
                ms_login = {}

        # Auto-discover unindexed profile directories on disk
        existing_names = {
            os.path.basename(p.get("path", ""))
            for p in profiles.values()
            if isinstance(p, dict)
        }
        def_ram = int(settings.get("default_ram", 4096) or 4096)
        if os.path.exists(self.profiles_dir):
            for d in os.listdir(self.profiles_dir):
                full_d = os.path.join(self.profiles_dir, d)
                if os.path.isdir(full_d) and d not in existing_names:
                    profiles[str(uuid.uuid4())] = {
                        "name": d,
                        "version": "1.20.1",
                        "ram": def_ram,
                        "path": full_d,
                    }
                    dirty = True
            # Never overwrite config after a transient read/parse failure, and skip no-op writes
            if dirty and not load_failed:
                self.save(profiles, ms_login, settings)

        return profiles, ms_login, settings

    def save(
        self,
        profiles: dict[str, dict],
        ms_login: dict[str, Any],
        settings: dict[str, Any],
        sync_standard: bool = True,
    ) -> None:
        ms_login_data = dict(ms_login or {})
        if ms_login_data.get("access_token"):
            ms_login_data["access_token"] = self.protect_fn(ms_login_data["access_token"])
        if ms_login_data.get("refresh_token"):
            ms_login_data["refresh_token"] = self.protect_fn(ms_login_data["refresh_token"])

        config_data = {
            "profiles": profiles if isinstance(profiles, dict) else {},
            "ms_login": ms_login_data,
            "settings": settings if isinstance(settings, dict) else {},
        }
        self._write_config(config_data)

        if sync_standard:
            try:
                self.sync_with_standard_launchers(profiles, self.mc_dir)
            except Exception as e:
                print(f"[Config] sync_with_standard_launchers error: {e}")

    def sync_with_standard_launchers(
        self,
        profiles: dict[str, dict],
        mc_dir: Optional[str | Path] = None,
    ) -> None:
        target_mc_dir = str(mc_dir) if mc_dir else self.mc_dir
        target_files = ["launcher_profiles.json", "tlauncher_profiles.json"]

        for file_name in target_files:
            file_path = os.path.join(target_mc_dir, file_name)
            data: dict[str, Any] = {"profiles": {}}

            if os.path.exists(file_path):
                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                        if isinstance(loaded, dict):
                            data = loaded
                        if "profiles" not in data or not isinstance(data.get("profiles"), dict):
                            data["profiles"] = {}
                except Exception as e:
                    print(f"Error reading {file_path}: {e}")
                    continue

            # Remove old vega_ profiles that might have been deleted
            keys_to_remove = [k for k in data.get("profiles", {}) if str(k).startswith("vega_")]
            for k in keys_to_remove:
                del data["profiles"][k]

            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

            for pid, pdata in (profiles or {}).items():
                if not isinstance(pdata, dict):
                    continue
                profile_key = f"vega_{pid}"
                ram_val = pdata.get("ram") or 4096
                profile_entry: dict[str, Any] = {
                    "name": f"[Vega] {pdata.get('name') or 'Unknown'}",
                    "lastVersionId": pdata.get("version") or pdata.get("version_id") or "",
                    "gameDir": pdata.get("path") or "",
                    "javaArgs": f"-Xmx{ram_val}m -Xms512m -Duser.language=en -Duser.country=US",
                    "type": "custom",
                    "created": now_str,
                    "lastUsed": now_str,
                }
                p_path = pdata.get("path")
                if p_path:
                    icon_png = os.path.join(p_path, "icon.png")
                    if os.path.isfile(icon_png):
                        try:
                            with open(icon_png, "rb") as img_f:
                                b64_img = base64.b64encode(img_f.read()).decode("utf-8")
                                profile_entry["icon"] = f"data:image/png;base64,{b64_img}"
                        except Exception:
                            pass

                data["profiles"][profile_key] = profile_entry

            try:
                self._atomic_write_json(file_path, data)
            except Exception as e:
                print(f"Error writing to {file_path}: {e}")

    def generate_unique_profile_name(
        self,
        base_name: str,
        existing_profiles: Optional[dict[str, dict]] = None,
    ) -> tuple[str, str]:
        profiles_map = existing_profiles if isinstance(existing_profiles, dict) else {}
        pack_name = base_name
        profile_path = os.path.join(self.profiles_dir, pack_name)
        counter = 1
        while os.path.exists(profile_path) or any(
            isinstance(p, dict) and p.get("name") == pack_name for p in profiles_map.values()
        ):
            pack_name = f"{base_name} ({counter})"
            profile_path = os.path.join(self.profiles_dir, pack_name)
            counter += 1
        return pack_name, profile_path

    def is_safe_profile_path(self, profile_path: str | Path) -> bool:
        if not profile_path:
            return False
        real_target = os.path.realpath(str(profile_path))
        real_base = os.path.realpath(self.profiles_dir) + os.sep
        return real_target.startswith(real_base)

    def delete_profile_directory(self, profile_path: str | Path) -> tuple[bool, str]:
        """
        Safely deletes a profile directory inside `profiles_dir`.
        Returns (ok, reason) where reason is "" on success,
        "outside_containment" if path escapes profiles_dir,
        or "locked" if files remain locked on disk.
        """
        if not profile_path or not os.path.exists(str(profile_path)):
            return True, ""

        if not self.is_safe_profile_path(profile_path):
            return False, "outside_containment"

        real_target = os.path.realpath(str(profile_path))
        try:
            shutil.rmtree(real_target, ignore_errors=True)
        except Exception:
            pass

        if os.path.exists(real_target) and os.name == "nt":
            try:
                subprocess.run(
                    ["cmd.exe", "/c", "rd", "/s", "/q", real_target],
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass

        if os.path.exists(real_target):
            return False, "locked"
        return True, ""

    def get_setting(self, key: str, default: Any = None) -> Any:
        data = self.read_raw_config()
        settings = data.get("settings")
        if isinstance(settings, dict) and key in settings:
            return settings[key]
        return DEFAULT_SETTINGS.get(key, default) if default is None else default

    def update_setting(self, key: str, value: Any) -> None:
        data = self.read_raw_config()
        if not isinstance(data.get("settings"), dict):
            data["settings"] = {}
        data["settings"][key] = value
        self._write_config(data)

    @staticmethod
    def _atomic_write_json(file_path: str, data: dict[str, Any], max_retries: int = 5) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(file_path)), exist_ok=True)
        tmp_file = f"{file_path}.tmp"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
            for attempt in range(max_retries):
                try:
                    os.replace(tmp_file, file_path)
                    break
                except PermissionError:
                    if attempt < max_retries - 1:
                        time.sleep(0.1 * (2 ** attempt))
                    else:
                        raise
        finally:
            if os.path.exists(tmp_file):
                try:
                    os.remove(tmp_file)
                except OSError:
                    pass

    def _write_config(self, data: dict[str, Any]) -> None:
        self._atomic_write_json(self.config_file, data)

    def list_available_client_profiles(self) -> tuple[list[str], dict[str, dict]]:
        """
        Reconciles on-disk profile directories under `profiles_dir` with
        registered profiles in `launcher_config.json`.
        """
        profile_names: list[str] = []
        if os.path.exists(self.profiles_dir):
            profile_names = [
                d
                for d in sorted(os.listdir(self.profiles_dir))
                if os.path.isdir(os.path.join(self.profiles_dir, d)) and not d.startswith(".")
            ]

        data = self.read_raw_config()
        profiles_dict = data.get("profiles", {})
        if not isinstance(profiles_dict, dict):
            profiles_dict = {}

        for p in profiles_dict.values():
            if not isinstance(p, dict):
                continue
            p_name = p.get("name")
            p_path = p.get("path")
            if p_name and p_name not in profile_names:
                is_in_profiles = False
                if os.path.isdir(os.path.join(self.profiles_dir, p_name)):
                    is_in_profiles = True
                elif p_path and os.path.isdir(p_path):
                    try:
                        if os.path.commonpath(
                            [os.path.abspath(self.profiles_dir), os.path.abspath(p_path)]
                        ) == os.path.abspath(self.profiles_dir):
                            is_in_profiles = True
                    except Exception:
                        pass
                if is_in_profiles:
                    profile_names.append(p_name)

        return profile_names, profiles_dict

    def resolve_client_profile_dir(
        self,
        selected_profile: str,
        profiles_dict: Optional[dict[str, dict]] = None,
        fallback_base_dir: Optional[str | Path] = None,
    ) -> tuple[Optional[str], Optional[dict]]:
        """
        Resolves the filesystem directory and profile metadata dict for a client profile name.
        """
        if profiles_dict is None:
            _, profiles_dict = self.list_available_client_profiles()

        matched_pdata: Optional[dict] = None
        for p in profiles_dict.values():
            if isinstance(p, dict) and p.get("name") == selected_profile:
                matched_pdata = p
                break

        client_dir = os.path.join(self.profiles_dir, selected_profile)
        if not os.path.exists(client_dir) and matched_pdata:
            p_path = matched_pdata.get("path")
            if p_path and os.path.exists(p_path):
                client_dir = p_path

        if not os.path.exists(client_dir) and fallback_base_dir:
            alt_dir = os.path.join(str(fallback_base_dir), selected_profile)
            if os.path.exists(alt_dir):
                client_dir = alt_dir

        if not os.path.exists(client_dir):
            return None, matched_pdata

        return client_dir, matched_pdata

    def find_client_profile_for_server(self, server_name: str) -> Optional[dict]:
        """
        If `server_name` matches `<profile_name>_Server`, returns the corresponding
        client profile dictionary when its directory exists on disk.
        """
        data = self.read_raw_config()
        profiles = data.get("profiles", {})
        if not isinstance(profiles, dict):
            return None
        for p in profiles.values():
            if not isinstance(p, dict):
                continue
            p_name = p.get("name", "")
            if p_name and server_name == f"{p_name}_Server":
                client_path = p.get("path", "")
                if client_path and os.path.exists(client_path):
                    return p
        return None

    @staticmethod
    def validate_profile_invariants(pdata: dict) -> tuple[bool, str]:
        """Validate profile dictionary invariants (non-empty name, RAM in 512..131072 MB)."""
        if not isinstance(pdata, dict):
            return False, "Profile data must be a dictionary"
        name = str(pdata.get("name") or "").strip()
        if not name:
            return False, "Profile name cannot be empty"
        ram = pdata.get("ram", 4096)
        try:
            ram_val = int(ram)
            if ram_val < 512 or ram_val > 131072:
                return False, f"Invalid RAM allocation: {ram_val} MB"
        except (ValueError, TypeError):
            return False, "RAM allocation must be an integer"
        return True, ""

    def create_profile(
        self,
        profiles: dict[str, dict],
        profile_id: str,
        profile_data: dict,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = True,
    ) -> bool:
        """Validate and register a new profile in `profiles`, persisting atomically."""
        if not isinstance(profiles, dict) or not profile_id or not isinstance(profile_id, str) or not profile_id.strip():
            return False
        is_valid, _err = self.validate_profile_invariants(profile_data)
        if not is_valid:
            return False
        profiles[profile_id] = dict(profile_data)
        self.save(
            profiles,
            ms_login or {},
            settings or {},
            sync_standard=sync_standard,
        )
        return True

    def update_profile(
        self,
        profiles: dict[str, dict],
        profile_id: str,
        updates: dict,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = True,
    ) -> bool:
        """Apply `updates` to `profiles[profile_id]` with invariant validation and atomic persistence."""
        if not isinstance(profiles, dict) or profile_id not in profiles or not isinstance(updates, dict):
            return False
        candidate = dict(profiles[profile_id])
        candidate.update(updates)
        is_valid, _err = self.validate_profile_invariants(candidate)
        if not is_valid:
            return False
        profiles[profile_id] = candidate
        self.save(
            profiles,
            ms_login or {},
            settings or {},
            sync_standard=sync_standard,
        )
        return True

    def update_runtime(
        self,
        profiles: dict[str, dict],
        profile_id: str,
        version: str,
        loader: str,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = True,
    ) -> bool:
        """Update a profile's runtime version and loader with atomic persistence."""
        return self.update_profile(
            profiles,
            profile_id,
            {"version": version, "loader": str(loader).lower()},
            ms_login=ms_login,
            settings=settings,
            sync_standard=sync_standard,
        )

    def add_playtime(
        self,
        profiles: dict[str, dict],
        profile_id: str,
        seconds: int,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = False,
    ) -> int:
        """Increment playtime (seconds) for `profile_id` and persist atomically."""
        if not isinstance(profiles, dict) or profile_id not in profiles or seconds <= 0:
            return 0
        cur = int(profiles[profile_id].get("playtime", 0) or 0)
        new_total = cur + int(seconds)
        self.update_profile(
            profiles,
            profile_id,
            {"playtime": new_total, "last_played": int(time.time())},
            ms_login=ms_login,
            settings=settings,
            sync_standard=sync_standard,
        )
        return new_total

    def delete_profile(
        self,
        profiles: dict[str, dict],
        profile_id: str,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = True,
        delete_files: bool = False,
    ) -> bool:
        """Delete `profile_id` from `profiles` (optionally removing its contained directory) and persist."""
        if not isinstance(profiles, dict) or profile_id not in profiles:
            return False
        pdata = profiles.get(profile_id, {})
        p_path = pdata.get("path", "") if isinstance(pdata, dict) else ""
        if delete_files and p_path:
            ok, _reason = self.delete_profile_directory(p_path)
            if not ok and _reason not in ("", "outside_containment"):
                return False
        del profiles[profile_id]
        self.save(
            profiles,
            ms_login or {},
            settings or {},
            sync_standard=sync_standard,
        )
        return True


class _SignalStub:
    """Lightweight pure-Python signal compatible with `.connect()`, `.disconnect()`, and `.emit()`."""

    def __init__(self) -> None:
        self._callbacks: list[Callable[..., Any]] = []

    def connect(self, callback: Callable[..., Any]) -> None:
        if callable(callback) and callback not in self._callbacks:
            self._callbacks.append(callback)

    def disconnect(self, callback: Optional[Callable[..., Any]] = None) -> None:
        if callback is None:
            self._callbacks.clear()
        elif callback in self._callbacks:
            self._callbacks.remove(callback)

    def emit(self, *args: Any, **kwargs: Any) -> None:
        for cb in list(self._callbacks):
            cb(*args, **kwargs)


class ProfileSessionManager:
    """
    Pure-Python compatibility facade over `ProfileAndConfigStore` for callers that
    hold an in-memory `profiles` dictionary and active profile selection.
    """

    def __init__(
        self,
        store: Optional[ProfileAndConfigStore] = None,
        profiles: Optional[dict[str, dict]] = None,
        parent: Any = None,
    ):
        self.store = store
        self.profiles: dict[str, dict] = profiles if profiles is not None else {}
        self.active_profile_id: Optional[str] = None
        self.profile_selected = _SignalStub()
        self.profile_updated = _SignalStub()

    def set_profiles(self, profiles: dict[str, dict]) -> None:
        self.profiles = profiles

    def select_profile(self, profile_id: Optional[str]) -> tuple[Optional[str], Optional[dict]]:
        if not profile_id or profile_id not in self.profiles:
            self.active_profile_id = None
            self.profile_selected.emit("", {})
            return None, None
        self.active_profile_id = profile_id
        pdata = self.profiles[profile_id]
        self.profile_selected.emit(profile_id, pdata)
        return profile_id, pdata

    def get_active_profile(self) -> tuple[Optional[str], Optional[dict]]:
        if not self.active_profile_id or self.active_profile_id not in self.profiles:
            return None, None
        return self.active_profile_id, self.profiles[self.active_profile_id]

    def validate_profile_invariants(self, pdata: dict) -> tuple[bool, str]:
        return ProfileAndConfigStore.validate_profile_invariants(pdata)

    def update_profile(
        self,
        profile_id: str,
        updates: dict,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = False,
    ) -> bool:
        if self.store is not None:
            ok = self.store.update_profile(
                self.profiles,
                profile_id,
                updates,
                ms_login=ms_login,
                settings=settings,
                sync_standard=sync_standard,
            )
        else:
            if profile_id not in self.profiles:
                return False
            candidate = dict(self.profiles[profile_id])
            candidate.update(updates)
            ok, _ = self.validate_profile_invariants(candidate)
            if not ok:
                return False
            self.profiles[profile_id] = candidate
        if ok:
            self.profile_updated.emit(profile_id, self.profiles[profile_id])
        return ok

    def update_runtime(
        self,
        profile_id: str,
        version: str,
        loader: str,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = False,
    ) -> bool:
        return self.update_profile(
            profile_id,
            {"version": version, "loader": str(loader).lower()},
            ms_login=ms_login,
            settings=settings,
            sync_standard=sync_standard,
        )

    def add_playtime(
        self,
        profile_id: str,
        seconds: int,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = False,
    ) -> int:
        if self.store is not None:
            new_total = self.store.add_playtime(
                self.profiles,
                profile_id,
                seconds,
                ms_login=ms_login,
                settings=settings,
                sync_standard=sync_standard,
            )
            if new_total > 0 and profile_id in self.profiles:
                self.profile_updated.emit(profile_id, self.profiles[profile_id])
            return new_total
        if profile_id not in self.profiles or seconds <= 0:
            return 0
        cur = int(self.profiles[profile_id].get("playtime", 0) or 0)
        new_total = cur + seconds
        self.update_profile(
            profile_id,
            {"playtime": new_total, "last_played": int(time.time())},
            ms_login=ms_login,
            settings=settings,
            sync_standard=sync_standard,
        )
        return new_total

    def save(
        self,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = False,
    ) -> None:
        """Atomically persists profiles and configuration via the underlying store."""
        if self.store:
            self.store.save(
                self.profiles,
                ms_login or {},
                settings or {},
                sync_standard=sync_standard,
            )

    def update_profile_field(
        self,
        profile_id: str,
        field: str,
        value: Any,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = False,
    ) -> bool:
        """Mutates a single profile field with invariant validation and persistence."""
        return self.update_profile(
            profile_id,
            {field: value},
            ms_login=ms_login,
            settings=settings,
            sync_standard=sync_standard,
        )

    def create_profile(
        self,
        profile_id: str,
        profile_data: dict,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = False,
    ) -> bool:
        """Registers a new profile with invariant validation, persistence, and signaling."""
        if self.store is not None:
            ok = self.store.create_profile(
                self.profiles,
                profile_id,
                profile_data,
                ms_login=ms_login,
                settings=settings,
                sync_standard=sync_standard,
            )
        else:
            if not profile_id or not isinstance(profile_id, str) or not profile_id.strip():
                return False
            ok, _ = self.validate_profile_invariants(profile_data)
            if not ok:
                return False
            self.profiles[profile_id] = dict(profile_data)
        if ok:
            self.profile_updated.emit(profile_id, self.profiles[profile_id])
        return ok

    def delete_profile(
        self,
        profile_id: str,
        ms_login: Optional[dict] = None,
        settings: Optional[dict] = None,
        sync_standard: bool = False,
    ) -> bool:
        """Deletes a profile, clearing selection if active, and persists changes."""
        if self.store is not None:
            ok = self.store.delete_profile(
                self.profiles,
                profile_id,
                ms_login=ms_login,
                settings=settings,
                sync_standard=sync_standard,
            )
        else:
            if profile_id not in self.profiles:
                return False
            del self.profiles[profile_id]
            ok = True
        if ok and self.active_profile_id == profile_id:
            self.active_profile_id = None
            self.profile_selected.emit("", {})
        return ok

