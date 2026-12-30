from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from auth_vault import AuthenticationVault

protect_token = AuthenticationVault.encrypt_secret
unprotect_token = AuthenticationVault.decrypt_secret
needs_rebind_token = AuthenticationVault.needs_rebind

# In a new profile folder while it is being filled; a folder that still has it is not a profile.
INSTALLING_MARKER = ".vega_installing"


def sort_profiles_by_recent(profiles: dict[str, dict]) -> list[str]:
    """Profile ids, most recently played first; ones never played keep their order at the end."""
    played = sorted(
        (pid for pid, p in profiles.items() if (p or {}).get("last_played")),
        key=lambda pid: profiles[pid]["last_played"],
        reverse=True,
    )
    seen = set(played)
    return played + [pid for pid in profiles if pid not in seen]


_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_folder_name(name: Any, fallback: str = "Profile") -> str:
    """One Windows-safe folder name: no separators or wildcards, no trailing dots/spaces, no device names."""
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or "")).strip(". ")
    if not clean:
        return fallback
    base, dot, rest = clean.partition(".")
    if base.upper() in _RESERVED_NAMES:
        return f"{base}_{dot}{rest}"  # "CON.1" is a device name too; the suffix must go before the dot
    return clean


def replace_file(src: str, dest: str, max_retries: int = 5) -> None:
    """os.replace that waits out a short lock: Windows refuses it while an antivirus or indexer reads `dest`."""
    for attempt in range(max_retries):
        try:
            os.replace(src, dest)
            return
        except PermissionError:
            if attempt == max_retries - 1:
                raise
            time.sleep(0.1 * (2 ** attempt))


def delete_folder(path: str) -> bool:
    """Delete a folder completely, or leave it untouched and return False when a program (the running game) uses it."""
    trash = f"{path}.vega-deleted-{uuid.uuid4().hex[:8]}"
    try:
        os.rename(path, trash)  # Windows refuses this while any file inside is open, before anything is lost
    except OSError:
        return False
    shutil.rmtree(trash, ignore_errors=True)
    if os.path.exists(trash) and os.name == "nt":  # read-only files
        subprocess.run(["cmd.exe", "/c", "rd", "/s", "/q", trash], check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if os.path.isdir(trash):
        try:
            Path(trash, INSTALLING_MARKER).touch()  # never listed as a profile; removed at the next start
        except OSError:
            pass
    return True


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
        self.load_failed = False  # the last load() could not read the config; see save()

    def ensure_directories(self, initial_settings: Optional[dict] = None) -> None:
        os.makedirs(self.profiles_dir, exist_ok=True)
        if not os.path.exists(self.config_file):
            os.makedirs(os.path.dirname(os.path.abspath(self.config_file)), exist_ok=True)
            settings_to_write = dict(DEFAULT_SETTINGS)
            if isinstance(initial_settings, dict):
                settings_to_write.update(initial_settings)
            self._atomic_write_json(
                self.config_file, {"profiles": {}, "ms_login": {}, "settings": settings_to_write}
            )

    def _read_config_file(self, max_retries: int = 5) -> dict[str, Any]:
        for attempt in range(max_retries):
            try:
                with open(self.config_file, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError(f"{self.config_file} is not a JSON object")
                return data
            except OSError:  # an antivirus or backup tool may hold the file for a moment
                if attempt == max_retries - 1:
                    raise
                time.sleep(0.1 * (2 ** attempt))

    def read_raw_config(self, strict: bool = False) -> dict[str, Any]:
        """The config as stored. An unreadable file reads as empty, or raises with `strict`
        (for callers that write it back, so a transient error cannot wipe every profile and login)."""
        if not os.path.exists(self.config_file):
            return {"profiles": {}, "ms_login": {}, "settings": dict(DEFAULT_SETTINGS)}
        try:
            return self._read_config_file()
        except Exception:
            if strict:
                raise
            return {"profiles": {}, "ms_login": {}, "settings": dict(DEFAULT_SETTINGS)}

    def load(self) -> tuple[dict[str, dict], dict[str, Any], dict[str, Any]]:
        settings = dict(DEFAULT_SETTINGS)
        profiles: dict[str, dict] = {}
        ms_login: dict[str, Any] = {}
        load_failed = False
        dirty = False

        if os.path.exists(self.config_file):
            try:
                data = self._read_config_file()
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
                                # normpath: a trailing separator would give "" and point the profile at profiles_dir
                                folder_name = os.path.basename(os.path.normpath(pdata["path"])) or folder_name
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
        try:
            def_ram = int(settings.get("default_ram", 4096) or 4096)
        except (TypeError, ValueError):  # a hand-edited value must not stop the launcher from starting
            def_ram = 4096
        if os.path.exists(self.profiles_dir):
            for d in os.listdir(self.profiles_dir):
                full_d = os.path.join(self.profiles_dir, d)
                if (os.path.isdir(full_d) and d not in existing_names
                        and not os.path.exists(os.path.join(full_d, INSTALLING_MARKER))):
                    from runtime_provisioner import RuntimeProvisioner
                    profiles[str(uuid.uuid4())] = {
                        "name": d,
                        "version": RuntimeProvisioner.guess_mc_version_from_mods(os.path.join(full_d, "mods")) or "1.20.1",
                        "ram": def_ram,
                        "path": full_d,
                    }
                    dirty = True
            # Never overwrite config after a transient read/parse failure, and skip no-op writes
            if dirty and not load_failed:
                self.save(profiles, ms_login, settings)

        self.load_failed = load_failed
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
        if self.load_failed and os.path.exists(self.config_file):
            # Memory never held the real profiles and login: keep the old file (or fail here) before replacing it.
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            shutil.copy2(self.config_file, f"{self.config_file}.{stamp}.bak")
        self._write_config(config_data)
        self.load_failed = False

        if sync_standard:
            try:
                self.sync_with_standard_launchers(profiles, self.mc_dir)
            except Exception as e:
                print(f"[Config] sync_with_standard_launchers error: {e}")

    @staticmethod
    def _launchable_version(pdata: dict, mc_dir: str) -> Optional[str]:
        """The version id another launcher must start. None while a modded profile's engine is not installed:
        its base version would open the profile's worlds without their mods."""
        version = str(pdata.get("version") or pdata.get("version_id") or "")
        loader = (pdata.get("loader") or "").lower()
        engines = ("fabric", "forge", "neoforge", "quilt", "optifine")
        if loader not in engines or any(e in version.lower() for e in engines):
            return version
        from runtime_provisioner import DEFAULT_PROVISIONER
        return DEFAULT_PROVISIONER.find_installed_loader_version(version, loader, mc_dir=mc_dir)

    def sync_with_standard_launchers(
        self,
        profiles: dict[str, dict],
        mc_dir: Optional[str | Path] = None,
    ) -> None:
        target_mc_dir = str(mc_dir) if mc_dir else self.mc_dir
        target_files = ["launcher_profiles.json", "tlauncher_profiles.json"]
        versions = {pid: self._launchable_version(p, target_mc_dir) for pid, p in (profiles or {}).items() if isinstance(p, dict)}

        for file_name in target_files:
            file_path = os.path.join(target_mc_dir, file_name)
            if file_name == "tlauncher_profiles.json" and not os.path.exists(file_path):
                continue  # TLauncher is not installed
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

            def iso(ts) -> str:
                return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

            for pid, pdata in (profiles or {}).items():
                if not isinstance(pdata, dict) or versions[pid] is None:
                    continue
                profile_key = f"vega_{pid}"
                ram_val = pdata.get("ram") or 4096
                played = pdata.get("last_played")
                played = played if isinstance(played, int) and 0 < played < 1 << 32 else 0  # hand-edited values reach here
                profile_entry: dict[str, Any] = {
                    "name": f"[Vega] {pdata.get('name') or 'Unknown'}",
                    "lastVersionId": versions[pid],
                    "gameDir": pdata.get("path") or "",
                    "javaArgs": f"-Xmx{ram_val}m -Xms512m -Duser.language=en -Duser.country=US",
                    "type": "custom",
                    "created": iso(played),
                    "lastUsed": iso(played),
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
        base_name = safe_folder_name(base_name)
        pack_name = base_name
        # Java cannot open folders with letters outside the Windows code page: the name keeps them, the folder does not
        folder = base_name if base_name.isascii() else safe_folder_name(re.sub(r"[^\x20-\x7e]", "", base_name))
        profile_path = os.path.join(self.profiles_dir, folder)
        counter = 1
        while os.path.exists(profile_path) or any(
            isinstance(p, dict) and p.get("name") == pack_name for p in profiles_map.values()
        ):
            pack_name = f"{base_name} ({counter})"
            profile_path = os.path.join(self.profiles_dir, f"{folder} ({counter})")
            counter += 1
        return pack_name, profile_path

    def is_safe_profile_path(self, profile_path: str | Path) -> bool:
        if not profile_path:
            return False
        real_target = os.path.normcase(os.path.realpath(str(profile_path)))
        real_base = os.path.normcase(os.path.realpath(self.profiles_dir)) + os.sep
        return real_target.startswith(real_base)

    @staticmethod
    def begin_install(profile_path: str) -> None:
        os.makedirs(profile_path, exist_ok=True)
        Path(profile_path, INSTALLING_MARKER).touch()

    @staticmethod
    def finish_install(profile_path: str) -> None:
        try:
            os.remove(os.path.join(profile_path, INSTALLING_MARKER))
        except OSError:
            pass  # the profile is registered by now, so remove_unfinished_installs() only retries this

    def remove_unfinished_installs(self, profiles: dict[str, dict]) -> None:
        """At launcher start: delete new profile folders whose install or import was cut short by closing the app."""
        registered = {os.path.normcase(os.path.realpath(p["path"])) for p in profiles.values()
                      if isinstance(p, dict) and p.get("path")}
        for marker in Path(self.profiles_dir).glob(f"*/{INSTALLING_MARKER}"):
            if os.path.normcase(os.path.realpath(marker.parent)) in registered:
                self.finish_install(str(marker.parent))
            else:
                self.delete_profile_directory(marker.parent)

    def delete_profile_directory(self, profile_path: str | Path) -> tuple[bool, str]:
        """
        Safely deletes a profile directory inside `profiles_dir`.
        Returns (ok, reason) where reason is "" on success,
        "outside_containment" if path escapes profiles_dir,
        or "locked" if a program uses the folder; nothing is deleted then.
        """
        if not profile_path or not os.path.exists(str(profile_path)):
            return True, ""

        if not self.is_safe_profile_path(profile_path):
            return False, "outside_containment"

        return (True, "") if delete_folder(os.path.realpath(str(profile_path))) else (False, "locked")

    def get_setting(self, key: str, default: Any = None) -> Any:
        data = self.read_raw_config()
        settings = data.get("settings")
        if isinstance(settings, dict) and key in settings:
            return settings[key]
        return DEFAULT_SETTINGS.get(key, default) if default is None else default

    def update_setting(self, key: str, value: Any) -> None:
        data = self.read_raw_config(strict=True)
        if not isinstance(data.get("settings"), dict):
            data["settings"] = {}
        data["settings"][key] = value
        self._write_config(data)

    @staticmethod
    def _atomic_write_json(file_path: str, data: dict[str, Any], max_retries: int = 5) -> None:
        folder = os.path.dirname(os.path.abspath(file_path))
        os.makedirs(folder, exist_ok=True)
        # Unique temp name: two saves at once must not delete each other's file.
        fd, tmp_file = tempfile.mkstemp(dir=folder, prefix=os.path.basename(file_path) + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
                f.flush()
                os.fsync(f.fileno())  # a crash after the rename must not leave an empty config
            replace_file(tmp_file, file_path, max_retries)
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
        data = self.read_raw_config()
        profiles_dict = data.get("profiles", {})
        if not isinstance(profiles_dict, dict):
            profiles_dict = {}
        # A renamed profile keeps its old folder name; it is listed below by its own name, not a second time by folder.
        owners = {os.path.normcase(os.path.abspath(p["path"])): p.get("name")
                  for p in profiles_dict.values() if isinstance(p, dict) and p.get("path")}

        profile_names: list[str] = []
        if os.path.exists(self.profiles_dir):
            profile_names = [
                d
                for d in sorted(os.listdir(self.profiles_dir))
                if os.path.isdir(os.path.join(self.profiles_dir, d)) and not d.startswith(".")
                and not os.path.exists(os.path.join(self.profiles_dir, d, INSTALLING_MARKER))
                and owners.get(os.path.normcase(os.path.abspath(os.path.join(self.profiles_dir, d)))) in (None, d)
            ]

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

        # The profile's own path first: after renames another profile's folder may carry this name.
        client_dir = (matched_pdata or {}).get("path") or ""
        if not os.path.exists(client_dir):
            client_dir = os.path.join(self.profiles_dir, selected_profile)

        if not os.path.exists(client_dir) and fallback_base_dir:
            alt_dir = os.path.join(str(fallback_base_dir), selected_profile)
            if os.path.exists(alt_dir):
                client_dir = alt_dir

        if not os.path.exists(client_dir):
            return None, matched_pdata

        return client_dir, matched_pdata

    def find_client_profile_for_server(self, server_name: str, profile_id: str = "") -> tuple[str, Optional[dict]]:
        """
        (id, profile) of the client profile a server takes its mods from, when its directory exists on disk.
        `profile_id` is the profile the server is already tied to; only an untied server is matched by its name
        (`<profile_name>_Server`), because another profile may get that name later.
        """
        data = self.read_raw_config()
        profiles = data.get("profiles", {})
        if not isinstance(profiles, dict):
            return "", None
        for pid, p in profiles.items():
            if not isinstance(p, dict):
                continue
            p_name = p.get("name", "")
            if pid == profile_id if profile_id else (p_name and server_name == f"{p_name}_Server"):
                client_path = p.get("path", "")
                if client_path and os.path.exists(client_path):
                    return pid, p
        return "", None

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
        ok = self.update_profile(
            profiles,
            profile_id,
            {"playtime": new_total, "last_played": int(time.time())},
            ms_login=ms_login,
            settings=settings,
            sync_standard=sync_standard,
        )
        return new_total if ok else 0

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


class ProfileSessionManager:
    """The window's in-memory `profiles` dict bound to the store: each change is validated and saved.
    ms_login and settings are required so a save can never write them back empty."""

    def __init__(self, store: ProfileAndConfigStore, profiles: Optional[dict[str, dict]] = None, parent: Any = None):
        self.store = store
        self.profiles: dict[str, dict] = profiles if profiles is not None else {}

    def set_profiles(self, profiles: dict[str, dict]) -> None:
        self.profiles = profiles

    def save(self, ms_login: dict, settings: dict, sync_standard: bool = False) -> None:
        self.store.save(self.profiles, ms_login, settings, sync_standard=sync_standard)

    def create_profile(self, profile_id: str, profile_data: dict, ms_login: dict, settings: dict) -> bool:
        return self.store.create_profile(self.profiles, profile_id, profile_data, ms_login, settings)

    def update_profile(self, profile_id: str, updates: dict, ms_login: dict, settings: dict) -> bool:
        return self.store.update_profile(self.profiles, profile_id, updates, ms_login, settings)

    def update_runtime(self, profile_id: str, version: str, loader: str, ms_login: dict, settings: dict) -> bool:
        return self.store.update_runtime(self.profiles, profile_id, version, loader, ms_login, settings)

    def delete_profile(self, profile_id: str, ms_login: dict, settings: dict) -> bool:
        return self.store.delete_profile(self.profiles, profile_id, ms_login, settings)

    def add_playtime(self, profile_id: str, seconds: int, ms_login: dict, settings: dict) -> int:
        # No launcher_profiles.json sync: playtime is not in it, and this runs after every game.
        return self.store.add_playtime(self.profiles, profile_id, seconds, ms_login, settings, sync_standard=False)
