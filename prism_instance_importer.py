from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

from backup_manager import is_world_dir_locked
from i18n import tx
from profile_store import ProfileAndConfigStore, delete_folder, long_path, safe_folder_name

# Prism component uid -> loader. Exact ids: "quilt" in uid also matched org.quiltmc.hashed.
_LOADER_UIDS = {
    "net.neoforged": "neoforge",
    "net.minecraftforge": "forge",
    "net.fabricmc.fabric-loader": "fabric",
    "org.quiltmc.quilt-loader": "quilt",
}


@dataclass
class PrismInstanceInfo:
    """Represents a discovered Prism Launcher or MultiMC instance."""
    id: str
    name: str
    version: str
    loader: str
    loader_version: str
    ram: int
    path: str
    game_dir: str
    mod_count: int = 0
    world_count: int = 0
    icon_key: str = "default"


class PrismInstanceImporter:
    """
    Scans for Prism Launcher / MultiMC instances, parses their instance.cfg & mmc-pack.json,
    and performs clean, isolated copies into Vega Launcher's profile directory.
    """

    # Rebuilt by the game or only about past runs; everything else belongs to the pack or the player.
    SKIPPED = {"logs", "crash-reports", ".cache", ".fabric", ".quilt", ".mixin.out", "natives", "server-resource-packs",
               "downloads", "usercache.json", "usernamecache.json"}

    @classmethod
    def get_default_search_paths(cls) -> List[str]:
        paths = []
        appdata = os.getenv("APPDATA")
        localappdata = os.getenv("LOCALAPPDATA")
        home = os.path.expanduser("~")

        candidates = [
            os.path.join(appdata, "PrismLauncher", "instances") if appdata else None,
            os.path.join(appdata, "MultiMC", "instances") if appdata else None,
            os.path.join(localappdata, "PrismLauncher", "instances") if localappdata else None,
            os.path.join(home, ".local", "share", "PrismLauncher", "instances"),
            os.path.join(home, ".local", "share", "multimc", "instances"),
        ]

        for p in candidates:
            if p and os.path.isdir(p) and p not in paths:
                paths.append(p)
        return paths

    @classmethod
    def find_game_dir(cls, instance_path: str) -> str:
        for sub in [".minecraft", "minecraft"]:
            candidate = os.path.join(instance_path, sub)
            if os.path.isdir(candidate):
                return candidate
        return instance_path

    @classmethod
    def parse_instance_cfg(cls, cfg_path: str) -> Dict[str, str]:
        props: Dict[str, str] = {}
        if not os.path.isfile(cfg_path):
            return props

        try:
            with open(cfg_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith(("#", "[")) and "=" in line:
                        k, _, v = line.partition("=")
                        v = v.strip()
                        if len(v) > 1 and v[0] == v[-1] == '"':  # Prism quotes values with a comma or semicolon
                            v = re.sub(r"\\(.)", r"\1", v[1:-1])
                        props[k.strip()] = v
        except Exception:
            pass
        return props

    @classmethod
    def parse_mmc_pack(cls, pack_path: str) -> Tuple[str, str, str]:
        """Returns (mc_version, loader, loader_version)."""
        if not os.path.isfile(pack_path):
            return "1.20.1", "vanilla", ""

        mc_version = "1.20.1"
        loader = "vanilla"
        loader_version = ""

        try:
            with open(pack_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                components = data.get("components", [])
                for comp in components:
                    if comp.get("disabled"):
                        continue
                    uid = comp.get("uid", "")
                    ver = comp.get("version", "")
                    if uid == "net.minecraft":
                        mc_version = ver or mc_version
                    elif uid in _LOADER_UIDS:
                        loader = _LOADER_UIDS[uid]
                        loader_version = ver
        except Exception:
            pass
        if loader == "neoforge" and mc_version == "1.20.1":
            loader = "forge"  # NeoForge's builds for 1.20.1 still call themselves Forge (see install_modpack)

        return mc_version, loader, loader_version

    @classmethod
    def discover_instances(cls, search_paths: Optional[List[str]] = None) -> List[PrismInstanceInfo]:
        paths = search_paths if search_paths is not None else cls.get_default_search_paths()
        discovered: List[PrismInstanceInfo] = []

        for base_path in paths:
            if not os.path.isdir(base_path):
                continue

            for dir_name in os.listdir(base_path):
                inst_dir = os.path.join(base_path, dir_name)
                if not os.path.isdir(inst_dir):
                    continue

                cfg_path = os.path.join(inst_dir, "instance.cfg")
                pack_path = os.path.join(inst_dir, "mmc-pack.json")

                if not os.path.exists(cfg_path) and not os.path.exists(pack_path):
                    continue

                cfg = cls.parse_instance_cfg(cfg_path)
                display_name = cfg.get("name") or dir_name
                icon_key = cfg.get("iconKey", "default")
                try:
                    ram = int(cfg.get("MaxMemAlloc") or 4096)
                except ValueError:
                    ram = 4096
                if not 512 <= ram <= 131072:  # the store rejects these and the import would vanish
                    ram = 4096

                mc_ver, loader, loader_ver = cls.parse_mmc_pack(pack_path)
                game_dir = cls.find_game_dir(inst_dir)

                # Count mods
                mod_count = 0
                mods_path = os.path.join(game_dir, "mods")
                if os.path.isdir(mods_path):
                    try:
                        mod_count = len([f for f in os.listdir(mods_path) if f.lower().endswith(".jar")])
                    except Exception:
                        mod_count = 0

                # Count worlds
                world_count = 0
                saves_path = os.path.join(game_dir, "saves")
                if os.path.isdir(saves_path):
                    try:
                        world_count = len([d for d in os.listdir(saves_path) if os.path.isdir(os.path.join(saves_path, d))])
                    except Exception:
                        world_count = 0

                discovered.append(
                    PrismInstanceInfo(
                        id=dir_name,
                        name=display_name,
                        version=mc_ver,
                        loader=loader,
                        loader_version=loader_ver,
                        ram=ram,
                        path=inst_dir,
                        game_dir=game_dir,
                        mod_count=mod_count,
                        world_count=world_count,
                        icon_key=icon_key,
                    )
                )

        return discovered

    @classmethod
    def import_instance(
        cls,
        info: PrismInstanceInfo,
        target_profiles_dir: str,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        existing_profiles: Optional[Dict[str, dict]] = None,
    ) -> Dict[str, Any]:
        """
        Copies the game files (all but SKIPPED) from a Prism instance into target_profiles_dir
        and returns Vega Launcher profile metadata dictionary.
        """
        saves = Path(info.game_dir, "saves")
        for world in saves.iterdir() if saves.is_dir() else ():
            if is_world_dir_locked(str(world)):
                raise RuntimeError(tx(f"The world '{world.name}' is open. Close the game and try again.",
                                      f"'{world.name}' dünyası açık. Oyunu kapatıp tekrar deneyin."))

        name, dest_dir = ProfileAndConfigStore(profiles_dir=target_profiles_dir).generate_unique_profile_name(
            safe_folder_name(info.name, fallback=info.id), existing_profiles)

        ProfileAndConfigStore.begin_install(dest_dir)

        source_game_dir = info.game_dir
        items_to_copy = ([i for i in os.listdir(source_game_dir) if i.lower() not in cls.SKIPPED]
                         if os.path.isdir(source_game_dir) else [])

        def copy_file(src, dst):
            if is_cancelled and is_cancelled():
                raise RuntimeError(tx("Import cancelled.", "İçe aktarma iptal edildi."))
            return shutil.copy2(src, dst)

        total_items = max(1, len(items_to_copy))
        try:
            for idx, item in enumerate(items_to_copy):
                src = long_path(os.path.join(source_game_dir, item))
                dst = long_path(os.path.join(dest_dir, item))

                if on_progress:
                    on_progress(idx, total_items, tx(f"Copying {item}...", f"{item} kopyalanıyor..."))

                if os.path.isdir(src):
                    shutil.copytree(src, dst, dirs_exist_ok=True, copy_function=copy_file)
                elif os.path.isfile(src):
                    copy_file(src, dst)
        except Exception:
            delete_folder(dest_dir)  # also read-only files: a leftover without its marker would be listed as a profile
            raise

        if on_progress:
            on_progress(total_items, total_items, tx("Completed!", "Tamamlandı!"))

        return {
            "name": name,
            "version": info.version,
            "loader": info.loader,
            "loader_version": info.loader_version,
            "ram": info.ram,
            "path": dest_dir,
            "icon": "⛏️",
            "banner": "",
        }


class InstanceImportWorkerThread(QThread):
    """Background worker for copying large modpacks and worlds without freezing UI."""
    progress = Signal(int, int, str)
    finished_import = Signal(bool, object, str)  # success, profile_dict, error_msg

    def __init__(self, info: PrismInstanceInfo, target_profiles_dir: str, parent=None, existing_profiles=None):
        super().__init__(parent)
        self.info = info
        self.target_profiles_dir = target_profiles_dir
        self.existing_profiles = dict(existing_profiles or {})
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        try:
            profile = PrismInstanceImporter.import_instance(
                self.info,
                self.target_profiles_dir,
                on_progress=lambda cur, tot, msg: self.progress.emit(cur, tot, msg),
                is_cancelled=lambda: self._is_cancelled,
                existing_profiles=self.existing_profiles,
            )
            self.finished_import.emit(True, profile, "")
        except Exception as e:
            self.finished_import.emit(False, None, str(e))
