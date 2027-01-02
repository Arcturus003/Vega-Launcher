from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

from net import plain_text, requests, save_response
from PySide6.QtCore import QThread, Signal
from curseforge_api import CLASS_IDS, CurseForgeAPI, SearchHits, cdn_key_headers
from i18n import tx, is_en
from mod_metadata import JAR_FACTS, METADATA_FILES, metadata_files, mod_keys, name_start
from profile_store import long_path, replace_file, sha1_file
from version_info import __version__


def detect_profile_loader(pdata: Optional[dict]) -> Optional[str]:
    if not pdata or not isinstance(pdata, dict):
        return None
    if pdata.get("loader"):
        return str(pdata.get("loader")).lower()
    from runtime_provisioner import RuntimeProvisioner
    spec = RuntimeProvisioner.detect_client_runtime(pdata)
    ldr = spec.loader if spec.loader != "vanilla" else None
    if ldr:
        pdata["loader"] = ldr
    return ldr


def detect_profile_game_version(pdata: Optional[dict]) -> Optional[str]:
    if not pdata or not isinstance(pdata, dict):
        return None
    from mc_versions import extract_base_version
    ver = str(pdata.get("game_version") or "").strip()
    if ver:
        clean = extract_base_version(ver, default=ver)
        if clean:
            return clean
    ver_str = pdata.get("version")
    if not ver_str:
        return None
    return extract_base_version(ver_str, default=None)


@dataclass(frozen=True)
class CompatibilityPolicy:
    """
    Strict type-based resolution rules (see GLOSSARY.md):
    - mod / plugin: requires matching game_version AND loader (quilt expands to quilt + fabric).
    - shader: requires matching game_version only (loader is ignored).
    - modpack_update: requires matching loader (tries game_version + loader first, then loader-only).
    - modpack: optional filters for browsing/initial selection.
    """
    content_type: str  # "mod", "plugin", "shader", "modpack", "modpack_update"
    game_version: Optional[str] = None
    loader: Optional[str | Sequence[str]] = None

    @classmethod
    def for_profile(cls, pdata: Optional[dict], content_type: str) -> "CompatibilityPolicy":
        game_ver = detect_profile_game_version(pdata)
        ldr = None if content_type == "shader" else detect_profile_loader(pdata)
        return cls(content_type=content_type, game_version=game_ver, loader=ldr)

    @property
    def effective_loaders(self) -> tuple[str, ...]:
        if self.content_type == "shader" or not self.loader:
            return ()
        if isinstance(self.loader, (list, tuple)):
            out = []
            for item in self.loader:
                low = str(item).lower()
                if low == "quilt":
                    for q in ("quilt", "fabric"):
                        if q not in out:
                            out.append(q)
                elif low not in out:
                    out.append(low)
            return tuple(out)
        low = str(self.loader).lower()
        if low == "quilt":
            return ("quilt", "fabric")
        return (low,)

    @property
    def target_subdir(self) -> str:
        if self.content_type == "shader":
            return "shaderpacks"
        if self.content_type == "plugin":
            return "plugins"
        return "mods"


def pick_pack_version(versions: list[dict], current_id: Optional[str] = None) -> Optional[dict]:
    """Newest release; the newest alpha/beta only when there is no release. Someone already on a newer alpha/beta
    keeps it instead of being sent back to an older release. `versions` is newest first, as both sites return it."""
    if not versions:
        return None
    best = next((i for i, v in enumerate(versions) if v.get("version_type", "release") == "release"), 0)
    current = next((i for i, v in enumerate(versions) if current_id and str(v.get("id")) == str(current_id)), best)
    return versions[min(best, current)]


@dataclass(frozen=True)
class Artifact:
    project_id: str
    version_id: str
    filename: str
    url: str
    content_type: str = "mod"


@dataclass(frozen=True)
class InstallResult:
    ok: bool
    message: str
    version_id: str = ""
    filename: str = ""
    already_exists: bool = False
    rolled_back: bool = False
    conflicting_file: str = ""
    failed_files: tuple[str, ...] = ()  # every file that could not be downloaded; `message` names only the first few
    pack_name: str = ""  # what the modpack calls itself; the profile may have any name
    website_only: bool = False  # the author allows downloads only on the CurseForge page


class _PackStopped(Exception):
    """A modpack install ends early; the text is shown to the user as it is."""
    def __init__(self, message: str, failed_files: tuple[str, ...] = ()):
        super().__init__(message)
        self.failed_files = failed_files


# Folders a pack update replaces as a whole: a script or default config the new version dropped must not stay behind.
PACK_SUBDIRS = ("mods", "config", "kubejs", "scripts", "defaultconfigs")
# Folders a pack shares with the player: an update drops only the files the old version brought.
SHARED_SUBDIRS = ("resourcepacks", "shaderpacks", "datapacks")
# Where CurseForge files end up (see _move_pack_out_of_mods)
_CF_DIRS = ("mods",) + SHARED_SUBDIRS
# A pack's server-only files (mods the client must not load, server-overrides), kept for a server made from the profile.
SERVER_ONLY_DIR = "mods_sadece_sunucu"
PACK_FILES_LIST = ".vega_pack_files.json"  # those files and the pack's mods, relative to the profile
OTHER_FILES = ".vega_other_files"  # what an update replaces outside all these folders is kept in its `.old_bak`


class TransactionalRollback:
    """
    Atomic directory backup & rollback context manager for modpack updates (see GLOSSARY.md).
    Moves protected subdirectories (PACK_SUBDIRS + SHARED_SUBDIRS + SERVER_ONLY_DIR) to `<name>.old_bak` before installation,
    restores them on exception/cancellation, and purges `.old_bak` on clean commit. move_files_aside() covers single files.
    """
    def __init__(self, profile_dir: str | Path, enabled: bool = True,
                 subdirs: Sequence[str] = PACK_SUBDIRS + SHARED_SUBDIRS + (SERVER_ONLY_DIR,)):
        self.profile_dir = Path(long_path(profile_dir))
        self.enabled = enabled
        self.subdirs = tuple(subdirs)
        self.rolled_back = False

    def _paths(self, name: str) -> tuple[Path, Path, Path]:
        # `.done` marks a backup whose update was committed: leftovers of it are deleted, never restored
        bak = self.profile_dir / f"{name}.old_bak"
        return self.profile_dir / name, bak, self.profile_dir / f"{name}.old_bak.done"

    def __enter__(self) -> "TransactionalRollback":
        if not self.enabled or not self.profile_dir.exists():
            return self
        self.rollback()  # an earlier update died half-way: its backup holds the good mods
        self.rolled_back = False
        try:
            for name in self.subdirs:
                cur, bak, _done = self._paths(name)
                if bak.exists():
                    raise OSError(f"{bak} is in use")
                if name in SHARED_SUBDIRS and (cur.is_symlink() or cur.is_junction()):
                    continue  # the player keeps this folder elsewhere, maybe for several profiles
                if cur.exists():
                    os.replace(cur, bak)
                else:
                    bak.mkdir()  # an empty backup: when the update is undone, what it put here goes too
        except OSError:
            self.rollback()
            raise
        return self

    def rollback(self) -> None:
        if not self.enabled or not self.profile_dir.exists():
            return
        for name in self.subdirs:
            cur, bak, done = self._paths(name)
            if done.exists():
                self._discard(bak, done)
            elif bak.exists():
                for wait in (0.1, 0.3, 0.6, 1, 2, 0):  # an antivirus may still be reading a file that was just downloaded
                    shutil.rmtree(cur, ignore_errors=True)
                    try:
                        if any(bak.iterdir()):
                            os.replace(bak, cur)
                        else:
                            bak.rmdir()
                        break
                    except OSError as err:
                        if not wait:  # the backup stays and is restored next time
                            print(f"[TransactionalRollback] Warning: Could not restore {name}: {err}")
                        time.sleep(wait)
        _cur, bak, done = self._paths(OTHER_FILES)
        if done.exists():
            self._discard(bak, done)
        elif bak.exists():
            self._put_files_back(bak)
        self.rolled_back = True

    def move_files_aside(self, names: Iterable[str]) -> None:
        """Before an update writes these files (relative to the profile): keep what is there now, until the commit."""
        if not self.enabled:
            return
        outside = [n for n in dict.fromkeys(names) if n.split(os.sep)[0].lower() not in self.subdirs]
        undo = {n: str(i) if (self.profile_dir / n).exists() else None for i, n in enumerate(outside)}
        bak = self._paths(OTHER_FILES)[1]
        bak.mkdir()
        self._write_undo_list(bak, undo)  # first the list: a power cut can come at any moment
        for name, saved in undo.items():
            if saved:
                replace_file(str(self.profile_dir / name), str(bak / saved))

    @staticmethod
    def _write_undo_list(bak: Path, undo: dict[str, Optional[str]]) -> None:
        with open(bak / "undo.part", "w", encoding="utf-8") as f:
            json.dump(undo, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(bak / "undo.part", bak / "undo.json")

    def _put_files_back(self, bak: Path) -> None:
        try:
            undo = dict(json.loads((bak / "undo.json").read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            undo = {}  # cut before the list was complete: nothing had been moved yet
        root, left = os.path.realpath(self.profile_dir), {}
        for name, saved in undo.items():
            dst = os.path.realpath(os.path.join(root, name))
            if not dst.startswith(root + os.sep) or not (saved is None or str(saved).isdigit()):
                continue  # not ours: a profile can come from someone else
            dst = long_path(dst)
            try:
                if saved is None:
                    for wait in (0.1, 0.5, 1, 0):  # an antivirus may still be reading the new file
                        try:
                            Path(dst).unlink(missing_ok=True)
                            break
                        except PermissionError:
                            if not wait:
                                raise
                            time.sleep(wait)
                elif (bak / saved).exists():
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    replace_file(str(bak / saved), dst)
            except OSError as err:
                print(f"[TransactionalRollback] Warning: Could not restore {name}: {err}")
                left[name] = saved
        if left:  # only these are tried again next time; the player may have made new files where the others were
            self._write_undo_list(bak, left)
        else:
            shutil.rmtree(bak, ignore_errors=True)

    @staticmethod
    def _discard(bak: Path, done: Path) -> None:
        shutil.rmtree(bak, ignore_errors=True)
        if not bak.exists():
            done.unlink(missing_ok=True)

    def commit(self) -> None:
        if not self.enabled or not self.profile_dir.exists():
            return
        pending = [(bak, done) for _cur, bak, done in map(self._paths, (*self.subdirs, OTHER_FILES)) if bak.exists()]
        for _bak, done in pending:
            done.touch()
        for bak, done in pending:
            self._discard(bak, done)

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()
        return False


def _shared_files(root: str | Path, suffix: str = "") -> set[str]:
    """Files under SHARED_SUBDIRS (or their `<name><suffix>` backups) as "resourcepacks/x.zip"."""
    found = set()
    for name in SHARED_SUBDIRS:
        top = os.path.join(root, name + suffix)
        for folder, _dirs, files in os.walk(top):
            found.update(f"{name}/{os.path.relpath(os.path.join(folder, f), top)}".replace(os.sep, "/") for f in files)
    return found


def _read_pack_files(profile_dir: str) -> set[str]:
    try:
        with open(os.path.join(profile_dir, PACK_FILES_LIST), encoding="utf-8") as f:
            return {str(rel) for rel in json.load(f)}
    except (OSError, ValueError, TypeError):
        return set()  # installed before the list existed: nothing counts as the pack's


def _write_pack_files(profile_dir: str, files: set[str]) -> None:
    path = os.path.join(profile_dir, PACK_FILES_LIST)
    if not files and not os.path.exists(path):
        return
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(sorted(files), f)
        replace_file(path + ".tmp", path)  # in one step: a list cut short would read as "no list"
    except OSError as err:  # the pack itself is installed; only the next update's clean-up suffers
        print(f"[Modpack] Could not save {path}: {err}")


def _rename_pack_mod(mods_dir: str, old_name: str, new_name: str) -> None:
    """A newer file of a pack's mod is still the pack's, not one the player added."""
    profile_dir, folder = os.path.split(os.path.normpath(mods_dir))
    files, old = _read_pack_files(profile_dir), "mods/" + old_name.removesuffix(".disabled")
    if folder.lower() == "mods" and old in files:
        _write_pack_files(profile_dir, files - {old} | {"mods/" + new_name.removesuffix(".disabled")})


def _mod_names(profile_dir: str, suffix: str = "") -> set[str]:
    """Mods in mods/ (or its `mods<suffix>` backup) as "x.jar", switched-off ones too."""
    try:
        names = {n.removesuffix(".disabled") for n in os.listdir(os.path.join(profile_dir, "mods" + suffix))}
    except OSError:
        return set()
    return {n for n in names if n.lower().endswith((".jar", ".zip"))}


def mods_not_from_pack(profile_dir: str) -> Optional[list[str]]:
    """Mods the player added, which a pack update deletes. None when the pack was installed before its mods were listed."""
    pack = {rel.removeprefix("mods/") for rel in _read_pack_files(profile_dir) if rel.startswith("mods/")}
    return sorted(_mod_names(profile_dir) - pack) if pack else None


def _enabled_resource_packs(profile_dir: str) -> set[str]:
    try:
        with open(os.path.join(profile_dir, "options.txt"), encoding="utf-8", errors="replace") as f:
            line = next((ln for ln in f if ln.startswith("resourcePacks:")), "resourcePacks:[]")
        return {"resourcepacks/" + str(n).removeprefix("file/") for n in json.loads(line.split(":", 1)[1])}
    except (OSError, ValueError, TypeError):
        return set()


def _keep_player_packs(profile_dir: str) -> set[str]:
    """After an update: bring back from the backup what the old pack version did not bring, and its resource packs
    that are still switched on (options.txt is the player's, so the new one is not on). Returns the latter."""
    old_pack = _read_pack_files(profile_dir) - _enabled_resource_packs(profile_dir)
    kept = _shared_files(profile_dir, ".old_bak") - old_pack
    for rel in kept:
        name, _, rest = os.path.normpath(rel).partition(os.sep)  # long_path() allows no "/"
        src, dst = os.path.join(profile_dir, name + ".old_bak", rest), os.path.join(profile_dir, name, rest)
        if os.path.exists(dst):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            os.link(src, dst)  # instant; the backup stays whole until the commit
        except OSError:
            shutil.copy2(src, dst)
    return kept & _read_pack_files(profile_dir)


def _read_pack_index(folder: str) -> Optional[tuple[str, dict, bool]]:
    """(folder of the index, index, is CurseForge). Mods ship their own manifest.json files,
    so only one that names a Minecraft version counts."""
    for root, _dirs, names in os.walk(folder):
        for name, section, key in (("modrinth.index.json", "dependencies", "minecraft"),
                                   ("manifest.json", "minecraft", "version")):
            if name not in names:
                continue
            try:
                with open(os.path.join(root, name), encoding="utf-8-sig") as f:
                    index = json.load(f)
                if index[section][key]:
                    return root, index, name == "manifest.json"
            except (ValueError, KeyError, TypeError):
                pass
    return None


USER_FILES = ("options.txt", "servers.dat")  # the player's own settings and server list


def _copy_overrides(pack_dir: str, base_prof: str, is_update: bool, backup: TransactionalRollback, cancelled: Callable[[], bool],
                    folders: Sequence[str] = ("overrides", "client-overrides")) -> bool:
    """Copy the pack's override folders into the profile; an update keeps in `backup` what it replaces. Returns False
    when cancelled; then, and on an error, the caller rolls `backup` back."""
    saves = os.path.join(base_prof, "saves")
    played = {w.lower() for w in os.listdir(saves)} if is_update and os.path.isdir(saves) else set()
    copies = []
    for folder in folders:
        src_root = os.path.join(pack_dir, folder)
        for root, _dirs, names in os.walk(src_root):
            for name in names:
                src = os.path.join(root, name)
                rel = os.path.relpath(src, src_root)
                dst = os.path.realpath(os.path.join(base_prof, rel))
                parts = rel.lower().split(os.sep)
                if not dst.startswith(base_prof + os.sep) or ".old_bak" in parts[0]:  # an update's backups are not the pack's
                    continue
                if parts[0] == "saves" and len(parts) > 1 and parts[1] in played:
                    continue  # a world the player already has is never replaced by the pack's copy
                if is_update and rel.lower() in USER_FILES and os.path.exists(dst):
                    continue
                copies.append((src, dst))
    backup.move_files_aside(dst[len(base_prof) + 1:] for _src, dst in copies)
    for src, dst in copies:
        if cancelled():
            return False
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    return True


class DefaultLoaderInstallerAdapter:
    """Production adapter at the loader installation seam delegating to RuntimeProvisioner."""
    def install(
        self,
        mc_version: str,
        loader_name: str,
        loader_version: str,
        mc_dir: str,
        on_progress: Optional[Callable[[str], None]] = None,
        on_progress_val: Optional[Callable[[int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        lang: str = "tr",
    ) -> str:
        from runtime_provisioner import RuntimeProvisioner, RuntimeSpec
        provisioner = RuntimeProvisioner(mc_dir=mc_dir)
        spec = RuntimeSpec(
            mc_version=mc_version,
            loader=loader_name,
            loader_version=loader_version,
        )

        def _prog_bridge(cur: int, tot: int, msg: str):
            if on_progress and msg:
                on_progress(msg)
            if on_progress_val and tot > 0 and cur > 0:
                on_progress_val(cur)

        return provisioner.install_client_runtime(
            spec,
            mc_dir=mc_dir,
            on_progress=_prog_bridge,
            is_cancelled=is_cancelled,
            lang=lang,
        )


def _find_deleted_files(gone: dict[str, dict], base_prof: str) -> set[str]:
    """Ids of the files that are in place again although their authors deleted them from CurseForge. Only the very same file
    counts: the one of the profile's old version is copied, one that Modrinth has gets its "url" and is downloaded as usual."""
    wanted = {known["sha1"]: fid for fid, known in gone.items() if known["sha1"]}
    placed = set()
    for name in _CF_DIRS if wanted else ():
        old_dir = os.path.join(base_prof, name + ".old_bak")
        for entry in list(os.scandir(old_dir)) if os.path.isdir(old_dir) else ():
            if entry.is_file():
                fid = wanted.get(sha1_file(entry.path))
                if fid:
                    os.makedirs(os.path.join(base_prof, name), exist_ok=True)
                    shutil.copy2(entry.path, os.path.join(base_prof, name, entry.name))
                    placed.add(fid)
    missing = {sha1: fid for sha1, fid in wanted.items() if fid not in placed}
    if missing:
        try:
            for sha1, version in ModrinthAPI.get_versions_by_hashes(missing, "sha1").items():
                gone[missing[sha1]]["url"] = next(f["url"] for f in version["files"] if f["hashes"]["sha1"] == sha1)
        except Exception as e:
            print(f"[ContentCatalog] Modrinth could not be asked for deleted files: {e}")
    return placed


def _old_version_had(base_prof: str, file_name: str) -> bool:
    """Whether the profile's old mods include some version of this mod, judged by the name before the version number."""
    start = name_start(file_name)
    return any(name_start(n).startswith(start) for n in _mod_names(base_prof, ".old_bak"))


def _switched_on_before(base_prof: str) -> set[str]:
    """mod_keys of the mods that were on in the profile's old version."""
    old_dir = os.path.join(base_prof, "mods.old_bak")
    names = os.listdir(old_dir) if os.path.isdir(old_dir) else ()
    return {key for n in names if n.lower().endswith((".jar", ".zip")) for key in mod_keys(os.path.join(old_dir, n))}


def _world_folder(names: Sequence[str]) -> Optional[str]:
    """Folder of a zipped world inside its archive, "" for the top one; None when there is no world."""
    levels = [n for n in names if n.split("/")[-1] == "level.dat"]
    return min(levels, key=lambda n: n.count("/"))[:-len("level.dat")].rstrip("/") if levels else None


def content_kind(path) -> str:
    """What a downloaded archive really is: "mod", "client_mod" (Fabric environment=client),
    "world", "shaderpack", "resourcepack" or "unknown". CurseForge packs list every file without a type,
    so shader/resource packs used to land in mods/ and stop the game from loading."""
    try:
        with zipfile.ZipFile(path) as z:
            return archive_content_kind(z)
    except (OSError, zipfile.BadZipFile, zlib.error):
        return "unknown"


def archive_content_kind(z: zipfile.ZipFile) -> str:
    names = z.namelist()
    if any(m in names for m in METADATA_FILES):
        if "fabric.mod.json" in names and not any(m in names for m in METADATA_FILES[:2]):
            try:
                if json.loads(z.read("fabric.mod.json").decode("utf-8", "replace")).get("environment") == "client":
                    return "client_mod"
            except (ValueError, AttributeError):
                pass
        return "mod"
    if _world_folder(names) is not None and "pack.mcmeta" not in names and not any(n.endswith(".class") for n in names):
        return "world"
    if any(n.endswith((".class", ".jar")) for n in names):
        return "mod"  # a plain or jar-in-jar library (e.g. Kotlin for Forge, FMLModType: LIBRARY): let the loader decide
    # assets/minecraft/shaders/ is part of a resource pack
    if "pack.mcmeta" not in names and any(re.match(r"(?!assets/)([^/]+/)?shaders/", n) for n in names):
        return "shaderpack"
    if any(n == "pack.mcmeta" or n.endswith("/pack.mcmeta") for n in names):
        return "resourcepack"
    return "unknown"


def _unpack_world(path: str, stage_dir: str) -> None:
    """Move a zipped world out of mods/ to saves/ of stage_dir, from where it never replaces a world the player has."""
    with zipfile.ZipFile(path) as z:
        folder = _world_folder(z.namelist())
    unpacked = f"{stage_dir}-{os.path.basename(path)}"
    ContentCatalog.extract_zip_safely(path, unpacked)
    name = os.path.basename(folder) or os.path.splitext(os.path.basename(path))[0]
    shutil.copytree(os.path.join(unpacked, folder.replace("/", os.sep)), os.path.join(stage_dir, "saves", name), dirs_exist_ok=True)
    os.remove(path)


def _move_pack_out_of_mods(path: str, profile_dir: str, is_datapack: bool = False, *, kind: str) -> str:
    """Move a shader/resource pack that was saved into mods/ to its own folder; returns the final path."""
    folder = {"shaderpack": "shaderpacks", "resourcepack": "datapacks" if is_datapack else "resourcepacks"}.get(kind)
    if not folder:
        return path
    dest_dir = os.path.join(profile_dir, folder)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.splitext(os.path.basename(path))[0] + ".zip")
    os.replace(path, dest)
    return dest


def relocate_misplaced_packs(profile_dir: str) -> list[str]:
    """Move shader/resource packs out of a profile's mods/ (older CurseForge installs put them there,
    and the loader refuses to start with them). Returns the moved file names."""
    mods_dir = os.path.join(profile_dir, "mods")
    moved = []
    try:
        names = os.listdir(mods_dir)
    except OSError:
        return moved
    for name in names:
        path = os.path.join(mods_dir, name)
        if name.lower().endswith((".jar", ".zip")) and os.path.isfile(path):
            try:
                if metadata_files(path):
                    continue  # a mod
            except Exception:
                pass  # content_kind decides
            try:
                if _move_pack_out_of_mods(path, profile_dir, kind=content_kind(path)) != path:
                    moved.append(name)
            except OSError:
                pass
    return moved


class ModrinthAPI:
    BASE_URL = "https://api.modrinth.com/v2"
    HEADERS = {"User-Agent": f"VegaLauncher/{__version__} (https://github.com/Arcturus003/Vega-Launcher)"}
    _session_local = threading.local()

    @classmethod
    def get_session(cls):
        sess = getattr(cls._session_local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update(cls.HEADERS)
            # Modrinth rate-limits bursts (429); a silently failed lookup let client-only mods onto servers
            from requests.adapters import HTTPAdapter
            from urllib3.util.retry import Retry
            retry = Retry(total=3, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504),
                          allowed_methods=None, respect_retry_after_header=True)
            sess.mount("https://", HTTPAdapter(max_retries=retry))
            cls._session_local.session = sess
        return sess

    @classmethod
    def _get(cls, url, **kwargs):
        return cls.get_session().get(url, **kwargs)

    @classmethod
    def _post(cls, url, **kwargs):
        return cls.get_session().post(url, **kwargs)

    @staticmethod
    def get_versions_by_hashes(hashes, algorithm="sha512"):
        """{hash: version} for files Modrinth knows. Raises on network/API errors so callers can fall back."""
        response = ModrinthAPI._post(
            f"{ModrinthAPI.BASE_URL}/version_files",
            json={"hashes": list(hashes), "algorithm": algorithm},
            timeout=30,
        )
        response.raise_for_status()
        return plain_text(response.json())

    @staticmethod
    def get_projects(project_ids):
        """Project objects (with client_side/server_side) for many ids in one request. Raises on errors."""
        response = ModrinthAPI._get(
            f"{ModrinthAPI.BASE_URL}/projects",
            params={"ids": json.dumps(list(project_ids))},
            timeout=30,
        )
        response.raise_for_status()
        return plain_text(response.json())

    @staticmethod
    def check_version_updates(file_hashes, loaders=None, game_versions=None, algorithm="sha1", version_types=None):
        """{hash: latest compatible version} via /version_files/update. Raises on network/API errors."""
        payload = {"hashes": list(file_hashes), "algorithm": algorithm}
        if loaders:
            payload["loaders"] = list(loaders)
        if game_versions:
            payload["game_versions"] = list(game_versions)
        if version_types:
            payload["version_types"] = list(version_types)
        # Short timeouts: this runs in a worker the app waits for on quit.
        response = ModrinthAPI._post(f"{ModrinthAPI.BASE_URL}/version_files/update", json=payload, timeout=(5, 10))
        response.raise_for_status()
        return plain_text(response.json())

    @staticmethod
    def search_projects(query, project_type="mod", index="relevance", limit=12, version=None, loader=None, category=None, offset=0):
        url = f"{ModrinthAPI.BASE_URL}/search"
        facets = [[f"project_type:{project_type}"]]
        if version:
            facets.append([f"versions:{version}"])
        if loader:
            if isinstance(loader, (list, tuple)):
                facets.append([f"categories:{l.lower()}" for l in loader])
            elif str(loader).lower() == "quilt":
                facets.append(["categories:quilt", "categories:fabric"])
            else:
                facets.append([f"categories:{str(loader).lower()}"])
        if category:
            facets.append([f"categories:{category.lower()}"])

        params = {
            "query": query,
            "index": index,
            "limit": limit,
            "offset": offset,
            "facets": json.dumps(facets),
        }
        try:
            r = ModrinthAPI._get(url, params=params, timeout=10)
            r.raise_for_status()
            body = plain_text(r.json())
            return SearchHits(body.get("hits", []), body.get("total_hits") or 0)
        except Exception as e:
            print(f"Modrinth API Hatası: {e}")
            return None

    @staticmethod
    def get_project_versions(project_id, game_version=None, loader=None):
        url = f"{ModrinthAPI.BASE_URL}/project/{project_id}/version"
        params = {}
        if game_version:
            if isinstance(game_version, (list, tuple)):
                params["game_versions"] = json.dumps(list(game_version))
            else:
                params["game_versions"] = json.dumps([game_version])
        if loader:
            if isinstance(loader, (list, tuple)):
                params["loaders"] = json.dumps([l.lower() for l in loader])
            elif str(loader).lower() == "quilt":
                params["loaders"] = json.dumps(["quilt", "fabric"])
            else:
                params["loaders"] = json.dumps([str(loader).lower()])
        try:
            response = ModrinthAPI._get(url, params=params if params else None, timeout=15)
            response.raise_for_status()
            return plain_text(response.json())
        except Exception as e:
            print(f"Modrinth Versions API Hatası: {e}")
            return None  # "could not ask", which is not "no versions"

    @staticmethod
    def get_project_details(project_id):
        url = f"{ModrinthAPI.BASE_URL}/project/{project_id}"
        try:
            response = ModrinthAPI._get(url, timeout=15)
            response.raise_for_status()
            return plain_text(response.json())
        except Exception as e:
            print(f"Modrinth Project API Hatası: {e}")
            return None

    @staticmethod
    def get_latest_version_file(project_id, game_version=None, loader=None):
        versions = ModrinthAPI.get_project_versions(project_id, game_version, loader)
        if versions is None:
            raise ConnectionError(f"could not load the versions of {project_id}")
        version = pick_pack_version(versions) or {}
        files = version.get("files")
        if not files:
            return None
        res = dict(next((f for f in files if f.get("primary")), files[0]))
        res["version_id"] = version.get("id")
        res["dependencies"] = version.get("dependencies") or []
        return res

    @staticmethod
    def download_file(url, dest_path):
        try:
            response = ModrinthAPI._get(url, stream=True, timeout=30)
            response.raise_for_status()
            save_response(response, dest_path)
            return True
        except Exception as e:
            print(f"İndirme Hatası: {e}")
            return False


def remove_replaced_mod(old_path: str, new_path: str) -> bool:
    """Delete the old jar. If it is locked (the game is open) the new one is taken back:
    two versions of one mod stop the game from starting."""
    try:
        os.remove(old_path)
    except FileNotFoundError:
        pass
    except OSError:
        try:
            os.remove(new_path)
        except OSError:
            pass
        return False
    _rename_pack_mod(os.path.dirname(old_path), os.path.basename(old_path), os.path.basename(new_path))
    return True


def replaced_mod_locked_msg(old_path: str, lang: Optional[str] = None) -> str:
    name = os.path.basename(old_path)
    return tx(f"'{name}' is in use, so it was not replaced. Close the game and try again.",
              f"'{name}' kullanımda olduğu için değiştirilmedi. Oyunu veya sunucuyu kapatıp tekrar deneyin.", lang)


def find_existing_mod_files(dest_dir: str | Path, filename: str) -> list[str]:
    if not os.path.isdir(str(dest_dir)):
        return []
    base_match = re.match(r"^([a-zA-Z0-9_\-]+?)(?:[-_]v?\d|\.jar|\.zip)", filename, re.IGNORECASE)
    mod_stem = base_match.group(1).lower() if base_match else filename.lower().replace(".jar", "")
    found = []
    try:
        for f in os.listdir(dest_dir):
            low = f.lower().removesuffix(".disabled")  # a switched-off mod is installed too
            if low.endswith((".jar", ".zip")):
                f_match = re.match(r"^([a-z0-9_\-]+?)(?:[-_]v?\d|\.jar|\.zip)", low)
                f_stem = f_match.group(1) if f_match else low.replace(".jar", "")
                if f_stem == mod_stem or low == filename.lower():
                    found.append(f)
    except Exception:
        pass
    return found


_RETRY_WAITS = (2, 5)  # seconds before the 2nd and 3rd try: a busy server needs a moment


def _wait_before_try(attempt: int, cancelled: Callable[[], bool]) -> None:
    resume_at = time.monotonic() + (_RETRY_WAITS[attempt - 1] if attempt else 0)
    while time.monotonic() < resume_at and not cancelled():
        time.sleep(0.1)


class ContentCatalog:
    """
    Deep module encapsulating Modrinth catalog discovery, strict CompatibilityPolicy
    version resolution, atomic single-file Artifact installation, and ModpackArchive
    installation with TransactionalRollback.
    """
    def __init__(self, transport=None, loader_installer=None, mc_dir: Optional[str] = None):
        self.transport = transport or ModrinthAPI
        self.loader_installer = loader_installer or DefaultLoaderInstallerAdapter()
        self.mc_dir = mc_dir or os.path.join(os.getenv("APPDATA", ""), ".minecraft")

    def search(
        self,
        query: str,
        policy: CompatibilityPolicy,
        index: str = "relevance",
        limit: int = 12,
        category: Optional[str] = None,
        offset: int = 0,
    ):
        ldr = list(policy.effective_loaders) if policy.effective_loaders else None
        if ldr and len(ldr) == 1:
            ldr = ldr[0]
        return self.transport.search_projects(
            query,
            project_type=policy.content_type if policy.content_type != "modpack_update" else "modpack",
            index=index,
            limit=limit,
            version=policy.game_version,
            loader=ldr,
            category=category,
            offset=offset,
        )

    def fetch_project_view(self, project_id: str, policy: CompatibilityPolicy) -> Optional[dict]:
        details = self.transport.get_project_details(project_id)
        if not details:
            return None
        ldr = list(policy.effective_loaders) if policy.effective_loaders else None
        if ldr and len(ldr) == 1:
            ldr = ldr[0]
        versions = self.transport.get_project_versions(
            project_id, game_version=policy.game_version, loader=ldr
        )
        if not versions and (policy.game_version or ldr):
            versions = self.transport.get_project_versions(project_id)
        if versions:
            details["versions_list"] = versions
        return details

    def resolve_artifact(
        self,
        project_id: str,
        policy: CompatibilityPolicy,
        selected_version_obj: Optional[dict] = None,
        current_version_id: Optional[str] = None,
    ) -> Optional[Artifact]:
        """None when nothing matches; an empty url when the author allows downloads only on the website.
        Raises ConnectionError when the versions could not be asked for."""
        eff_loaders = list(policy.effective_loaders) if policy.effective_loaders else None
        if eff_loaders and len(eff_loaders) == 1:
            eff_loaders = eff_loaders[0]
        if not selected_version_obj and policy.content_type in ("modpack", "modpack_update"):
            is_update = policy.content_type == "modpack_update"
            if is_update and not eff_loaders:
                return None  # an update must match the loader
            if is_update and eff_loaders == "forge" and policy.game_version == "1.20.1":
                # NeoForge packs of 1.20.1 count as Forge here (see install_modpack); only Forge's list would offer them an older version
                versions = self.transport.get_project_versions(project_id, game_version=policy.game_version)
                versions = versions and [v for v in versions if {"forge", "neoforge"} & set(v.get("loaders") or ())]
            else:
                versions = self.transport.get_project_versions(project_id, game_version=policy.game_version, loader=eff_loaders)
            if versions == [] and is_update and policy.game_version:
                versions = self.transport.get_project_versions(project_id, loader=eff_loaders)
            if versions is None:
                raise ConnectionError(f"could not load the versions of {project_id}")
            selected_version_obj = pick_pack_version(versions, current_version_id)

        # 1. Explicit version object picked in UI (e.g. DetailPanel modpack version selector)
        if selected_version_obj and selected_version_obj.get("files"):
            files = selected_version_obj["files"]
            chosen = None
            for f in files:
                if f.get("primary") or f.get("filename", "").lower().endswith(".mrpack"):
                    chosen = f
                    break
            if not chosen:
                chosen = files[0]
            if chosen:
                return Artifact(
                    project_id=project_id,
                    version_id=selected_version_obj.get("id", ""),
                    filename=chosen.get("filename", "pack.mrpack"),
                    url=chosen.get("url") or "",
                    content_type=policy.content_type,
                )

        # 2. Strict type-based CompatibilityPolicy resolution
        ctype = policy.content_type
        if ctype in ("mod", "plugin"):
            # Strict requirement: never fall back to unfiltered versions if a filter was specified
            if not policy.game_version or not eff_loaders:
                return None
            file_data = self.transport.get_latest_version_file(
                project_id, game_version=policy.game_version, loader=eff_loaders
            )
        elif ctype == "shader":
            if not policy.game_version:
                return None
            file_data = self.transport.get_latest_version_file(
                project_id, game_version=policy.game_version, loader=None
            )
        else:
            return None

        if not file_data:
            return None

        return Artifact(
            project_id=project_id,
            version_id=file_data.get("version_id", ""),
            filename=file_data.get("filename", ""),
            url=file_data.get("url") or "",
            content_type=ctype,
        )

    def install_artifact(
        self,
        target_root: str | Path,
        policy: CompatibilityPolicy,
        *,
        project_id: Optional[str] = None,
        explicit_url: Optional[str] = None,
        explicit_filename: Optional[str] = None,
        overwrite: bool = False,
        lang: str = "tr",
    ) -> InstallResult:
        en = is_en(lang)
        if explicit_url and explicit_filename:
            art = Artifact(
                project_id=project_id or "",
                version_id="",
                filename=explicit_filename,
                url=explicit_url,
                content_type=policy.content_type,
            )
        elif project_id:
            try:
                art = self.resolve_artifact(project_id, policy)
            except ConnectionError as e:
                print(f"[ContentCatalog] {e}")
                return InstallResult(ok=False, message=tx(
                    "The versions could not be loaded. Check your internet connection and try again.",
                    "Sürümler yüklenemedi. İnternet bağlantını kontrol edip tekrar dene.", lang))
            if not art:
                ver_lbl = policy.game_version or (tx("All", "Tümü", lang))
                ldr_lbl = (
                    ", ".join(policy.effective_loaders)
                    if policy.effective_loaders
                    else ""
                )
                if en:
                    msg = f"No compatible file found for version {ver_lbl}"
                    if ldr_lbl:
                        msg += f" and {ldr_lbl.capitalize()} loader"
                    msg += "."
                else:
                    msg = f"Bu öğenin {ver_lbl} sürümü"
                    if ldr_lbl:
                        msg += f" ve {ldr_lbl.capitalize()} motoru"
                    msg += " için uyumlu bir dosyası bulunamadı."
                return InstallResult(ok=False, message=msg)
            if not art.url:
                return InstallResult(ok=False, website_only=True,
                                     message=tx("This file can only be downloaded from its CurseForge page.",
                                                "Bu dosya yalnızca CurseForge sayfasından indirilebilir.", lang))
        else:
            return InstallResult(
                ok=False,
                message=tx("No project or download URL specified.", "İndirilecek proje veya bağlantı belirtilmedi.", lang)
            )

        filename = os.path.basename((art.filename or "").replace("\\", "/"))
        if not filename or filename in (".", ".."):
            return InstallResult(ok=False, message=tx("Invalid file name from the server.", "Sunucudan geçersiz dosya adı geldi.", lang))
        art = Artifact(art.project_id, art.version_id, filename, art.url, art.content_type)
        dest_dir = os.path.join(str(target_root), policy.target_subdir)
        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, art.filename)

        existing_files = find_existing_mod_files(dest_dir, art.filename)

        if not overwrite and (os.path.exists(dest_path) or existing_files):
            existing_name = art.filename if os.path.exists(dest_path) else existing_files[0]
            return InstallResult(
                ok=False,
                message=tx(f"This item is already installed:\n{existing_name}", f"Bu öğe zaten yüklenmiş:\n{existing_name}", lang),
                version_id=art.version_id,
                filename=art.filename,
                already_exists=True,
                conflicting_file=existing_name,
            )

        ok = self.transport.download_file(art.url, dest_path)
        if ok and policy.content_type == "mod":
            # the same mod under another file name; two copies stop the game from starting
            from mod_metadata import read_mod_id
            new_id = read_mod_id(dest_path)
            same = [n for n in os.listdir(dest_dir) if new_id and n.lower().endswith((".jar", ".jar.disabled"))
                    and n.lower() != art.filename.lower() and read_mod_id(os.path.join(dest_dir, n)) == new_id]
            if same and not overwrite:
                os.remove(dest_path)
                return InstallResult(
                    ok=False,
                    message=tx(f"This item is already installed:\n{same[0]}", f"Bu öğe zaten yüklenmiş:\n{same[0]}", lang),
                    version_id=art.version_id,
                    filename=art.filename,
                    already_exists=True,
                    conflicting_file=same[0],
                )
            existing_files = list(dict.fromkeys(existing_files + same))
        if ok and overwrite:
            # only now: a failed download must not cost the user the copy they had
            for old_name in existing_files:
                old_path = os.path.join(dest_dir, old_name)
                if os.path.normcase(old_path) != os.path.normcase(dest_path) and os.path.exists(old_path):
                    if not remove_replaced_mod(old_path, dest_path):
                        return InstallResult(
                            ok=False, message=replaced_mod_locked_msg(old_path, lang),
                            version_id=art.version_id, filename=art.filename, conflicting_file=old_name)
        if ok:
            return InstallResult(
                ok=True,
                message=tx(f"{art.filename} downloaded successfully!", f"{art.filename} başarıyla indirildi!", lang),
                version_id=art.version_id,
                filename=art.filename,
            )
        return InstallResult(
            ok=False,
            message=tx("Download failed.", "İndirme başarısız oldu.", lang),
            version_id=art.version_id,
            filename=art.filename,
        )

    def _installed_project_ids(self, mods_dir: str) -> set:
        hashes = []
        try:
            for name in os.listdir(mods_dir):
                if name.lower().endswith(".jar"):
                    hashes.append(JAR_FACTS.get("sha1", os.path.join(mods_dir, name), sha1_file))
            by_hash = getattr(self.transport, "get_versions_by_hashes", None)
            found = by_hash(hashes, algorithm="sha1") if (hashes and by_hash) else {}
            return {v.get("project_id") for v in (found or {}).values() if v.get("project_id")}
        except Exception:
            return set()

    def install_required_dependencies(self, target_root: str | Path, policy: CompatibilityPolicy, project_id: str,
                                      lang: str = "tr") -> str:
        """Install what the mod needs (Fabric API, Architectury...), and what those need in turn.
        Returns a sentence for the user, empty when nothing was needed."""
        from mod_metadata import read_mod_requirements
        mods_dir = os.path.join(str(target_root), policy.target_subdir)
        loaders = list(policy.effective_loaders) or None
        get_latest = getattr(self.transport, "get_latest_version_file", None)
        added, missing, disabled, queue = [], [], [], [project_id]
        unchecked = False
        seen = {project_id} | self._installed_project_ids(mods_dir)  # present under another file name: not added twice

        def _title(pid):
            details = getattr(self.transport, "get_project_details", lambda _p: None)(pid)
            return (details or {}).get("title") or pid

        budget = 25  # dependency installs per request, guards against a cyclic or runaway tree
        while queue and get_latest and budget > 0:
            try:
                info = get_latest(queue.pop(0), game_version=policy.game_version, loader=loaders) or {}
            except ConnectionError:
                unchecked = True
                break
            for dep in info.get("dependencies") or []:
                if dep.get("dependency_type") != "required":
                    continue
                dep_id = dep.get("project_id")
                if not dep_id:
                    missing.append(dep.get("version_id") or "?")  # pinned to a version only; tell the user
                    continue
                if dep_id in seen:
                    continue
                seen.add(dep_id)
                budget -= 1
                r = self.install_artifact(target_root, policy, project_id=dep_id, overwrite=False, lang=lang)
                if r.already_exists:
                    if (r.conflicting_file or "").lower().endswith(".disabled"):
                        disabled.append(r.conflicting_file[:-len(".disabled")])
                elif not r.ok:
                    missing.append(_title(dep_id))
                    continue
                else:
                    # the same mod from another site has another file name; two copies stop the game from starting
                    new_jar = os.path.join(mods_dir, r.filename)
                    new_ids = read_mod_requirements(new_jar)[0]
                    if new_ids and any(new_ids & read_mod_requirements(os.path.join(mods_dir, n))[0]
                                       for n in os.listdir(mods_dir) if n.lower().endswith(".jar") and n != r.filename):
                        os.remove(new_jar)
                    else:
                        added.append(r.filename)
                queue.append(dep_id)
        parts = []
        if added:
            parts.append(tx(f"Also installed required: {', '.join(added)}.",
                            f"Gerekli modlar da kuruldu: {', '.join(added)}.", lang))
        if disabled:
            parts.append(tx(f"Required but switched off: {', '.join(disabled)}. Switch it on in Installed Mods.",
                            f"Gerekli ama kapalı: {', '.join(disabled)}. Yüklü Modlar'dan açın.", lang))
        if missing:
            parts.append(tx(f"Could not install required: {', '.join(missing)}. The mod may not work without it.",
                            f"Gerekli mod kurulamadı: {', '.join(missing)}. Mod onsuz çalışmayabilir.", lang))
        if unchecked:
            parts.append(tx("Not all required mods could be checked, because the connection was lost.",
                            "Bağlantı koptuğu için gerekli modların hepsi denetlenemedi.", lang))
        return "\n".join(parts)

    @staticmethod
    def _download_archive_entries(
        files: list[dict],
        is_curseforge: bool,
        base_prof: str,
        stage_dir: str,
        _emit_status: Callable[[str], None],
        _emit_val: Callable[[int, int], None],
        _cancelled: Callable[[], bool],
        cancel_item_msg: str,
        lang: str,
    ) -> tuple[list[str], list[str]]:
        """(files that failed, files nobody can download any more because their author deleted them).
        Files outside the pack folders go to stage_dir: TransactionalRollback does not cover their real place."""
        cf_files = CurseForgeAPI.get_files([f.get("fileID") or f.get("fileId") for f in files]) if is_curseforge else {}
        cf_classes = CurseForgeAPI.get_classes([f.get("projectID") or f.get("projectId") for f in files]) if is_curseforge else {}
        gone = {fid: known for fid, known in cf_files.items() if known.get("gone")}
        if gone:
            placed = _find_deleted_files(gone, base_prof)
            files = [f for f in files if str(f.get("fileID") or f.get("fileId")) not in placed]
        was_on = _switched_on_before(base_prof) if any(f.get("required") is False for f in files) else set()
        total = len(files)
        completed = [0]
        lock = threading.Lock()
        failed_mods: list[str] = []
        lost_mods: list[str] = []
        session_local = threading.local()
        open_sessions: list = []

        def _get_session():
            sess = getattr(session_local, "session", None)
            if sess is None:
                sess = requests.Session()
                with lock:
                    open_sessions.append(sess)
                session_local.session = sess
            return sess

        def _download_single(file_info: dict) -> tuple[bool, str]:
            if _cancelled():
                return False, cancel_item_msg

            if is_curseforge:
                pid = file_info.get("projectID") or file_info.get("projectId")
                fid = file_info.get("fileID") or file_info.get("fileId")
                if not pid or not fid:
                    return True, ""
                known = cf_files.get(str(fid))
                if known and known.get("gone") and not known["url"]:
                    # A mod the old version had takes its blocks along: then the update must fail
                    (failed_mods if _old_version_had(base_prof, known["name"]) else lost_mods).append(known["name"])
                    return True, ""
                api_dl = known["url"] if known else CurseForgeAPI.get_file_download_url(pid, fid)
                hashes = {"sha1": known["sha1"]} if known else {}
                cf_url = api_dl or f"https://www.curseforge.com/api/v1/mods/{pid}/files/{fid}/download"
                dl_url = cf_url
                file_basename = f"{pid}-{fid}.jar"
                target_root = base_prof
                is_cf = True
            else:
                path = file_info.get("path")
                downloads = file_info.get("downloads", [])
                file_basename = os.path.basename(path) if path else (tx("Unknown File", "Bilinmeyen Dosya", lang))
                if not path or not downloads:
                    return False, file_basename + (tx(" (No download link)", " (İndirme linki yok)", lang))
                hashes = file_info.get("hashes") if isinstance(file_info.get("hashes"), dict) else {}
                top = os.path.normpath(path).split(os.sep)[0].lower()
                target_root = base_prof if top in PACK_SUBDIRS + SHARED_SUBDIRS else stage_dir
                dl_url = None
                is_cf = False

            for _attempt in range(3):
                _wait_before_try(_attempt, _cancelled)
                if _cancelled():
                    return False, cancel_item_msg
                part_path = None
                try:
                    cf_url = dl_url or downloads[_attempt % len(downloads)]  # retries walk the mirrors
                    with _get_session().get(
                        cf_url,
                        headers={**ModrinthAPI.HEADERS, **cdn_key_headers(cf_url)},
                        timeout=20,
                        allow_redirects=True,
                        stream=True,
                    ) as fr:
                        fr.raise_for_status()

                        if is_cf:
                            parsed_name = os.path.basename(urllib.parse.unquote(urllib.parse.urlparse(fr.url).path))
                            parsed_name = re.sub(r'[<>:"|?*]', "_", parsed_name)  # not allowed in Windows file names
                            if parsed_name and parsed_name.lower().endswith((".jar", ".zip")):
                                file_basename = parsed_name
                            target_path = os.path.abspath(os.path.join(base_prof, "mods", file_basename))
                        else:
                            target_path = os.path.abspath(os.path.join(target_root, path))
                        # abspath, not realpath: under 15 parallel downloads realpath can return a "\\?\" prefixed path and fail the check.

                        if not target_path.startswith(target_root + os.sep):
                            err_label = f"Project ID: {file_info.get('projectID')}" if is_cf else file_basename
                            return False, tx(f"{err_label} (Invalid file path)", f"{err_label} (Geçersiz dosya yolu)", lang)
                        os.makedirs(os.path.dirname(target_path), exist_ok=True)

                        hash_algo = "sha512" if hashes.get("sha512") else ("sha1" if hashes.get("sha1") else None)
                        expected_hash = str(hashes.get(hash_algo) or "").lower() if hash_algo else ""
                        hasher = None
                        if hash_algo:
                            hasher = hashlib.new(hash_algo)

                        part_path = f"{target_path}.{threading.get_ident()}.part"  # two projects can offer the same file name
                        written = 0
                        with open(part_path, "wb") as f_out:
                            for chunk in fr.iter_content(chunk_size=65536):
                                if _cancelled():
                                    raise RuntimeError(cancel_item_msg)
                                if chunk:
                                    f_out.write(chunk)
                                    written += len(chunk)
                                    if hasher is not None:
                                        hasher.update(chunk)

                        expected_len = fr.headers.get("Content-Length")
                        if expected_len and not fr.headers.get("Content-Encoding") and written != int(expected_len):
                            raise IOError(f"Incomplete download for {file_basename}: {written} of {expected_len} bytes")

                        if hasher is not None and hasher.hexdigest().lower() != expected_hash:
                            raise ValueError(f"Hash mismatch for {file_basename}")

                        os.replace(part_path, target_path)
                        part_path = None
                        if is_cf:
                            kind = content_kind(target_path)
                            if kind == "world":
                                _unpack_world(target_path, stage_dir)
                            elif (_move_pack_out_of_mods(target_path, base_prof, cf_classes.get(str(pid)) == CLASS_IDS["datapack"], kind=kind)
                                    == target_path and file_info.get("required") is False and not mod_keys(target_path) & was_on):
                                # The author ships this mod switched off; one that was on stays on, or the world loses its blocks
                                os.replace(target_path, target_path + ".disabled")

                    with lock:
                        completed[0] += 1
                        prefix = "CurseForge: " if is_cf else ""
                        _emit_status(
                            tx(f"Downloading: {prefix}{file_basename} ({completed[0]}/{total})", f"İndiriliyor: {prefix}{file_basename} ({completed[0]}/{total})", lang)
                        )
                        _emit_val(completed[0], total)
                    return True, ""
                except Exception:
                    if part_path and os.path.exists(part_path):
                        try:
                            os.remove(part_path)
                        except OSError:
                            pass

            fail_id = (CurseForgeAPI.get_project_label(pid) or f"Project ID: {pid}") if is_cf else file_basename
            return False, fail_id

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=15) as executor:
                results = list(executor.map(_download_single, files))
                for ok, msg in results:
                    if not ok:
                        failed_mods.append(msg)
        finally:
            for sess in open_sessions:
                try:
                    sess.close()
                except Exception:
                    pass

        return failed_mods, lost_mods

    def install_modpack(
        self,
        profile_dir: str | Path,
        pack_source: str,
        *,
        is_local: bool = False,
        is_update: bool = False,
        on_progress: Optional[Callable[[str], None]] = None,
        on_progress_val: Optional[Callable[[int, int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        lang: str = "tr",
    ) -> InstallResult:
        cancel_res_msg = tx("Modpack installation cancelled.", "Modpack kurulumu iptal edildi.", lang)
        cancel_item_msg = tx("Cancelled", "İptal edildi", lang)

        def _emit_status(txt: str):
            if on_progress:
                on_progress(txt)

        def _emit_val(cur: int, tot: int):
            if on_progress_val:
                on_progress_val(cur, tot)

        def _cancelled() -> bool:
            return bool(is_cancelled and is_cancelled())

        profile_dir = long_path(profile_dir)
        temp_root = long_path(tempfile.gettempdir())
        rollback_mgr = TransactionalRollback(profile_dir, enabled=is_update)
        try:
            rollback_mgr.__enter__()
            # ignore_cleanup_errors: an antivirus holding one temporary file must not undo a finished install
            with tempfile.TemporaryDirectory(dir=temp_root, ignore_cleanup_errors=True) as tmpdirname:
                if is_local:
                    mrpack_path = pack_source
                else:
                    _emit_status(tx("Downloading modpack archive...", "Modpack arşivi indiriliyor...", lang))
                    _emit_val(0, 0)
                    mrpack_path = os.path.join(tmpdirname, "pack.zip")

                    def _stop_if_cancelled(_written):
                        if _cancelled():
                            raise RuntimeError(cancel_item_msg)

                    for attempt in range(3):
                        _wait_before_try(attempt, _cancelled)
                        if _cancelled():
                            break
                        try:
                            with requests.get(pack_source, headers=ModrinthAPI.HEADERS, timeout=30, stream=True) as r:
                                r.raise_for_status()
                                save_response(r, mrpack_path, _stop_if_cancelled)
                            break
                        except Exception:
                            if attempt == 2 or _cancelled():
                                raise

                if _cancelled():
                    raise _PackStopped(cancel_res_msg)

                _emit_status(tx("Extracting archive...", "Arşiv açılıyor...", lang))
                _emit_val(0, 0)
                try:
                    ContentCatalog.extract_zip_safely(mrpack_path, tmpdirname)
                except Exception as e:
                    raise _PackStopped(tx(f"Archive extraction failed: {e}", f"Arşiv açma başarısız: {e}", lang)) from e

                found = _read_pack_index(tmpdirname)
                if not found:
                    raise Exception(
                        tx("No valid Modpack format found! (modrinth.index.json or manifest.json missing)", "Geçerli bir Modpack formatı bulunamadı! (modrinth.index.json veya manifest.json eksik)", lang)
                    )
                tmpdirname, index, is_curseforge = found
                pack_name = " ".join(re.sub("§.", "", str(index.get("name") or "")).split())
                override_dirs = ("overrides", "client-overrides")

                base_prof = os.path.realpath(str(profile_dir))
                not_from_pack = _shared_files(base_prof)

                if is_curseforge:
                    mc_info = index["minecraft"]
                    mc_version = mc_info["version"]
                    loaders = mc_info.get("modLoaders") or [{}]
                    loader_id = next((ldr for ldr in loaders if ldr.get("primary")), loaders[0]).get("id", "")
                    named = str(index.get("overrides") or "")
                    if named and named not in (".", "..") and os.path.basename(named) == named:  # a plain folder name only
                        override_dirs = (named,)
                    loader, _, loader_version = loader_id.partition("-")
                    new_version_id = loader_id or mc_version
                    files = index.get("files", [])
                else:
                    deps = index["dependencies"]
                    mc_version = deps["minecraft"]
                    loader, loader_version = next(
                        ((name, deps[key]) for name, key in (("fabric", "fabric-loader"), ("quilt", "quilt-loader"),
                                                             ("neoforge", "neoforge"), ("forge", "forge")) if deps.get(key)),
                        ("", ""))
                    new_version_id = mc_version
                    files = []
                    for f in index.get("files", []):
                        env = f.get("env") or {}
                        if env.get("client") != "unsupported":
                            files.append(f)
                        elif env.get("server") != "unsupported" and f.get("path"):  # the game must not load it, a server needs it
                            files.append({**f, "path": f"{SERVER_ONLY_DIR}/{f['path']}"})
                    # Some packs list a file several times; parallel downloads of it got in each other's way
                    files = list({str(f.get("path")).lower(): f for f in files}.values())

                if loader == "neoforge" and mc_version == "1.20.1":
                    # NeoForge was still a fork of Forge 47 under Forge's name; see _ensure_default_http_timeout for its address
                    loader, loader_version = "forge", loader_version.removeprefix("1.20.1-")
                stage_dir = os.path.abspath(os.path.join(tmpdirname, ".vega_staged"))
                with concurrent.futures.ThreadPoolExecutor(1) as pool:
                    # The engine and the mods do not need each other, so they come at the same time. The mods' progress is
                    # shown first, then the engine's (kept here: only this thread reports to the window).
                    engine, give_up, engine_says = None, threading.Event(), {}
                    if loader in ("fabric", "quilt", "neoforge", "forge"):
                        engine = pool.submit(
                            self.loader_installer.install, mc_version, loader, loader_version.strip() or None, self.mc_dir,
                            on_progress=lambda text: engine_says.update(text=text),
                            on_progress_val=lambda pct: engine_says.update(pct=pct),
                            is_cancelled=lambda: _cancelled() or give_up.is_set(), lang=lang,
                        )
                    _emit_status(tx(f"Reading requirements: MC {mc_version}, Loader: {loader} {loader_version}".rstrip(": "),
                                    f"Gereksinimler okunuyor: MC {mc_version}, Yükleyici: {loader} {loader_version}".rstrip(": "), lang))
                    _emit_val(0, 0)
                    try:
                        failed_mods, lost_mods = self._download_archive_entries(
                            files, is_curseforge, base_prof, stage_dir, _emit_status, _emit_val,
                            lambda: _cancelled() or bool(engine and engine.done() and engine.exception()), cancel_item_msg, lang
                        )
                        if engine:
                            shown = {}
                            while not concurrent.futures.wait([engine], timeout=0.1).done:
                                now = dict(engine_says)
                                if now.get("text") != shown.get("text"):
                                    _emit_status(now["text"])
                                if now.get("pct") != shown.get("pct"):
                                    _emit_val(now["pct"], -100)  # negative total = percentage mode (game engine), not a mod count
                                shown = now
                            new_version_id = engine.result()
                    finally:
                        give_up.set()

                if _cancelled():
                    raise _PackStopped(cancel_res_msg)
                if files and len(failed_mods) >= len(files):
                    # nothing downloaded (offline?): keep the old mods instead of committing an empty pack
                    raise _PackStopped(tx("No mod could be downloaded; the profile was left as it was.",
                                          "Hiçbir mod indirilemedi; profil olduğu gibi bırakıldı.", lang))
                if is_update and failed_mods:
                    # a world opened without some of its mods loses their blocks: keep the working old pack
                    names = ", ".join(failed_mods[:5]) + (" ..." if len(failed_mods) > 5 else "")
                    raise _PackStopped(
                        tx(f"{len(failed_mods)} mod(s) could not be downloaded, so the update was undone and the old version kept:\n{names}",
                           f"{len(failed_mods)} mod indirilemedi; güncelleme geri alındı, eski sürüm duruyor:\n{names}", lang),
                        tuple(failed_mods))

                _emit_status(
                    tx("Copying settings, worlds, and config files...", "Ayarlar, Haritalar ve Config dosyaları kopyalanıyor...", lang)
                )
                _emit_val(0, 0)
                server_overrides = os.path.join(tmpdirname, "server-overrides")
                if os.path.isdir(server_overrides) and not is_curseforge:
                    shutil.copytree(server_overrides, os.path.join(stage_dir, SERVER_ONLY_DIR), dirs_exist_ok=True)
                if not _copy_overrides(tmpdirname, base_prof, is_update, rollback_mgr, _cancelled,
                                       (os.path.basename(stage_dir), *override_dirs)):
                    raise _PackStopped(cancel_res_msg)
                pack_files = _shared_files(base_prof) - not_from_pack
                pack_files |= {f"mods/{n}" for n in _mod_names(base_prof)}
                if is_update:
                    pack_files |= _keep_player_packs(base_prof)

            rollback_mgr.commit()
            _write_pack_files(base_prof, pack_files)
            if lost_mods and not failed_mods:
                return InstallResult(
                    ok=True, version_id=new_version_id, failed_files=tuple(lost_mods), pack_name=pack_name,
                    message=tx("Modpack installed without these files, because their authors deleted them from CurseForge:\n",
                               "Modpack kuruldu. Şu dosyalar eksik, çünkü yazarları onları CurseForge'dan silmiş:\n", lang)
                    + "\n".join(lost_mods) + tx("\nIf the game does not start, try another version of the modpack.",
                                                "\nOyun açılmazsa modpack'in başka bir sürümünü dene.", lang))
            failed_mods += lost_mods
            if failed_mods:
                msg = tx("Modpack installed, but these files could not be downloaded. Without them the game may not start; "
                         "download them yourself and add them to the profile:\n",
                         "Modpack kuruldu, ancak bu dosyalar indirilemedi. Bunlar olmadan oyun açılmayabilir; "
                         "kendin indirip profile ekle:\n", lang) + "\n".join(failed_mods[:5])
                if len(failed_mods) > 5:
                    msg += tx(f"\n... and {len(failed_mods) - 5} more.", f"\n... ve {len(failed_mods) - 5} tane daha.", lang)
                return InstallResult(ok=True, message=msg, version_id=new_version_id, failed_files=tuple(failed_mods), pack_name=pack_name)
            return InstallResult(
                ok=True,
                message=tx("Modpack installed successfully!", "Modpack başarıyla kuruldu!", lang),
                version_id=new_version_id,
                pack_name=pack_name,
            )

        except Exception as e:  # the only place that undoes: every early end above raises
            rollback_mgr.rollback()
            if isinstance(e, _PackStopped):
                message = str(e)
            else:
                message = cancel_res_msg if _cancelled() else tx(f"Modpack installation error: {str(e)}", f"Modpack kurulum hatası: {str(e)}", lang)
            return InstallResult(ok=False, message=message, rolled_back=rollback_mgr.rolled_back,
                                 failed_files=getattr(e, "failed_files", ()))

    def check_updates(
        self,
        profiles: dict[str, dict],
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> list[tuple[str, Artifact]]:
        updates: list[tuple[str, Artifact]] = []
        for profile_id, pdata in list(profiles.items()):
            if is_cancelled and is_cancelled():
                break
            project_id = pdata.get("project_id")
            current_version_id = pdata.get("version_id")
            if not (project_id and current_version_id):
                continue

            policy = CompatibilityPolicy.for_profile(pdata, "modpack_update")
            try:
                art = catalog_for(project_id, self).resolve_artifact(
                    project_id, policy, current_version_id=current_version_id)
            except ConnectionError:
                continue  # one site being down must not hide the other packs' updates
            if is_cancelled and is_cancelled():
                break
            if art and art.version_id and art.version_id != current_version_id:
                updates.append((profile_id, art))
        return updates

    @staticmethod
    def extract_zip_safely(
        zip_path: str,
        target_dir: str,
    ) -> None:
        """Safely extracts entries from a zip archive ensuring no path traversal (Zip Slip)."""
        real_target = os.path.realpath(target_dir)
        os.makedirs(real_target, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            for zip_info in zip_ref.infolist():
                if zip_info.is_dir():
                    continue
                dest = os.path.realpath(os.path.join(real_target, zip_info.filename))
                if dest.startswith(real_target + os.sep):
                    zip_ref.extract(zip_info, real_target)


DEFAULT_CATALOG = ContentCatalog()
DEFAULT_CURSEFORGE_CATALOG = ContentCatalog(transport=CurseForgeAPI)


def catalog_for(project_id, default: ContentCatalog = DEFAULT_CATALOG) -> ContentCatalog:
    """CurseForge project ids are plain numbers, Modrinth's never are (8 letters and digits, or a slug)."""
    return DEFAULT_CURSEFORGE_CATALOG if str(project_id).isdigit() else default


class ModrinthSearchThread(QThread):
    search_finished = Signal(object)

    def __init__(
        self,
        query: str,
        project_type: str = "mod",
        index: str = "relevance",
        limit: int = 20,
        version: Optional[str] = None,
        loader: Optional[str] = None,
        category: Optional[str] = None,
        *,
        game_version: Optional[str] = None,
        catalog: Optional[ContentCatalog] = None,
        offset: int = 0,
    ):
        super().__init__()
        self.offset = offset
        self.query = query
        self.project_type = project_type
        self.index = index
        self.limit = limit
        self.version = game_version if game_version is not None else version
        self.loader = loader
        self.category = category
        self.catalog = catalog or DEFAULT_CATALOG

    def run(self):
        try:
            eff_version = None if self.project_type == "plugin" else self.version
            eff_loader = None if self.project_type in ("plugin", "shader") else self.loader
            policy = CompatibilityPolicy(
                content_type=self.project_type,
                game_version=eff_version,
                loader=eff_loader,
            )
            results = self.catalog.search(
                self.query,
                policy,
                index=self.index,
                limit=self.limit,
                category=self.category,
                offset=self.offset,
            )
            self.search_finished.emit(results)
        except Exception:
            self.search_finished.emit(None)


class ProjectDetailsThread(QThread):
    task_finished = Signal(dict)
    load_failed = Signal(str)  # project id

    def __init__(
        self,
        project_id: str,
        version: Optional[str] = None,
        loader: Optional[str] = None,
        *,
        catalog: Optional[ContentCatalog] = None,
    ):
        super().__init__()
        self.project_id = project_id
        self.version = version
        self.loader = loader
        self.catalog = catalog or DEFAULT_CATALOG

    def run(self):
        try:
            policy = CompatibilityPolicy(
                content_type="modpack",
                game_version=self.version,
                loader=self.loader,
            )
            details = self.catalog.fetch_project_view(self.project_id, policy)
        except Exception:
            details = None
        if details:
            self.task_finished.emit(details)
        else:
            self.load_failed.emit(str(self.project_id))


class DownloadModThread(QThread):
    task_finished = Signal(bool, str)

    def __init__(
        self,
        url: Optional[str] = None,
        path: Optional[str] = None,
        *,
        project_id: Optional[str] = None,
        target_root: Optional[str] = None,
        policy: Optional[CompatibilityPolicy] = None,
        catalog: Optional[ContentCatalog] = None,
        overwrite: bool = False,
        lang: str = "tr",
    ):
        super().__init__()
        self.url = url
        self.path = path
        self.project_id = project_id
        self.target_root = target_root
        self.policy = policy
        self.catalog = catalog or DEFAULT_CATALOG
        self.overwrite = overwrite
        self.lang = lang
        self.last_result: Optional[InstallResult] = None

    def run(self):
        try:
            self._run()
        except Exception as e:  # an unanswered signal left the download button disabled for good
            self.task_finished.emit(False, str(e))

    def _run(self):
        if self.project_id and self.target_root and self.policy:
            res = self.catalog.install_artifact(
                self.target_root,
                self.policy,
                project_id=self.project_id,
                overwrite=self.overwrite,
                lang=self.lang,
            )
            self.last_result = res
            message = res.message
            if res.ok and self.policy.content_type == "mod":
                try:
                    extra = self.catalog.install_required_dependencies(self.target_root, self.policy, self.project_id, self.lang)
                except Exception as e:  # the mod itself is in place; say what is not
                    extra = tx(f"Required mods could not be checked: {e}", f"Gerekli modlar denetlenemedi: {e}", self.lang)
                message = f"{message}\n{extra}".strip()
            self.task_finished.emit(res.ok, message)
            return

        success = self.catalog.transport.download_file(self.url, self.path)
        if success:
            self.task_finished.emit(True, tx("Download successful.", "İndirme başarılı.", self.lang))
        else:
            self.task_finished.emit(False, tx("Download failed.", "İndirme başarısız.", self.lang))


class ModrinthDownloadThread(QThread):
    download_finished = Signal(bool, str)

    def __init__(
        self,
        project_id: str,
        server_dir: str,
        project_type: str,
        game_version: Optional[str] = None,
        loader: Optional[str] = None,
        *,
        catalog: Optional[ContentCatalog] = None,
        lang: str = "tr",
    ):
        super().__init__()
        self.project_id = project_id
        self.server_dir = server_dir
        self.project_type = project_type
        self.game_version = game_version
        self.loader = loader
        self.catalog = catalog or DEFAULT_CATALOG
        self.lang = lang

    def run(self):
        try:
            if self.project_type == "mod":
                policy = CompatibilityPolicy(
                    content_type="mod",
                    game_version=self.game_version,
                    loader=self.loader,
                )
                res = self.catalog.install_artifact(
                    self.server_dir,
                    policy,
                    project_id=self.project_id,
                    overwrite=True,
                    lang=self.lang,
                )
                extra = self.catalog.install_required_dependencies(self.server_dir, policy, self.project_id, self.lang) if res.ok else ""
                self.download_finished.emit(res.ok, f"{res.message}\n{extra}".strip())
            else:
                # Plugin download for Paper/Purpur/Spigot servers
                # Without a loader filter Modrinth returns proxy builds (e.g. LuckPerms-Velocity) that Paper/Purpur can't load.
                plugin_loaders = ["paper", "purpur", "spigot", "bukkit", "folia"]
                latest_file = self.catalog.transport.get_latest_version_file(
                    self.project_id,
                    game_version=self.game_version,
                    loader=plugin_loaders,
                )
                note = ""
                if not latest_file:
                    latest_file = self.catalog.transport.get_latest_version_file(self.project_id, loader=plugin_loaders)
                    note = tx(f"Warning: this plugin is not marked for Minecraft {self.game_version}; it may not work.",
                              f"Uyarı: bu eklenti Minecraft {self.game_version} için işaretlenmemiş; çalışmayabilir.", self.lang)
                if not latest_file or not latest_file.get("url") or not latest_file.get("filename"):
                    self.download_finished.emit(
                        False,
                        tx("No compatible plugin found for this server!", "Bu sunucu için uyumlu eklenti bulunamadı!", self.lang)
                    )
                    return
                policy = CompatibilityPolicy(content_type="plugin")
                res = self.catalog.install_artifact(
                    self.server_dir,
                    policy,
                    explicit_url=latest_file["url"],
                    explicit_filename=latest_file["filename"],
                    overwrite=True,
                    lang=self.lang,
                )
                self.download_finished.emit(res.ok, f"{res.message}\n{note}".strip())
        except ConnectionError:
            self.download_finished.emit(False, tx("The versions could not be loaded. Check your internet connection and try again.",
                                                  "Sürümler yüklenemedi. İnternet bağlantını kontrol edip tekrar dene.", self.lang))
        except Exception as e:
            self.download_finished.emit(False, tx(f"Error: {str(e)}", f"Hata: {str(e)}", self.lang))

class DownloadModpackThread(QThread):
    progress_update = Signal(str)
    progress_val = Signal(int, int)
    task_finished = Signal(bool, str, str)  # success, message, version_id

    def __init__(
        self,
        profile_dir: str,
        pack_url: Optional[str] = None,
        is_local: bool = False,
        *,
        is_update: bool = False,
        project_id: Optional[str] = None,
        policy: Optional[CompatibilityPolicy] = None,
        selected_version_obj: Optional[dict] = None,
        catalog: Optional[ContentCatalog] = None,
        lang: str = "tr",
    ):
        super().__init__()
        self.profile_dir = profile_dir
        self.pack_url = pack_url
        self.is_local = is_local
        self.is_update = is_update
        self.project_id = project_id
        self.policy = policy
        self.selected_version_obj = selected_version_obj
        self.catalog = catalog or DEFAULT_CATALOG
        self.lang = lang
        self.resolved_version_id: Optional[str] = None
        self.last_result: Optional[InstallResult] = None
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        source = self.pack_url
        if not self.is_local and self.project_id and self.policy:
            self.progress_update.emit(tx("Verifying compatible modpack version...", "Uyumlu modpack sürümü doğrulanıyor...", self.lang))
            self.progress_val.emit(0, 0)
            try:
                art = self.catalog.resolve_artifact(
                    self.project_id,
                    self.policy,
                    selected_version_obj=self.selected_version_obj,
                )
            except ConnectionError:
                self.task_finished.emit(
                    False,
                    tx("The pack's versions could not be loaded. Check your internet connection and try again.",
                       "Paketin sürümleri yüklenemedi. İnternet bağlantını kontrol edip tekrar dene.", self.lang),
                    "",
                )
                return
            if not art:
                all_lbl = tx("All", "Tümü", self.lang)
                ldr = ", ".join(self.policy.effective_loaders) if self.policy.effective_loaders else all_lbl
                ver = self.policy.game_version or all_lbl
                self.task_finished.emit(
                    False,
                    (
                        tx(f"No compatible version found for this modpack.\n(Filters: {ver} / {ldr})", f"Bu modpack için uyumlu bir sürüm bulunamadı.\n(Filtreler: {ver} / {ldr})", self.lang)
                    ),
                    "",
                )
                return
            source = art.url
            self.resolved_version_id = art.version_id

        if not source:
            self.task_finished.emit(
                False,
                tx("This pack can only be downloaded from its CurseForge page. Download the .zip there, then import it.",
                   "Bu paket yalnızca CurseForge sayfasından indirilebilir. .zip dosyasını oradan indirip içe aktarın.", self.lang),
                ""
            )
            return

        res = self.catalog.install_modpack(
            self.profile_dir,
            source,
            is_local=self.is_local,
            is_update=self.is_update,
            on_progress=self.progress_update.emit,
            on_progress_val=self.progress_val.emit,
            is_cancelled=lambda: self._cancelled,
            lang=self.lang,
        )
        self.last_result = res
        self.task_finished.emit(res.ok, res.message, res.version_id)


class UpdateCheckerThread(QThread):
    update_available = Signal(str, str)  # profile_id, new_version_id

    def __init__(self, profiles: dict, *, catalog: Optional[ContentCatalog] = None):
        super().__init__()
        self.profiles_snapshot = dict(profiles)
        self.catalog = catalog or DEFAULT_CATALOG
        self._is_running = True

    def stop(self):
        self._is_running = False

    def run(self):
        try:
            updates = self.catalog.check_updates(
                self.profiles_snapshot,
                is_cancelled=lambda: not self._is_running,
            )
            for profile_id, art in updates:
                if not self._is_running:
                    break
                self.update_available.emit(profile_id, art.version_id)
        except Exception as e:
            print(f"UpdateCheckerThread Hatası: {e}")


def find_mod_update_files(mods_dir: str, filenames: list[str], loader: str, mc_version: str, api=ModrinthAPI,
                          is_cancelled: Optional[Callable[[], bool]] = None) -> dict[str, dict[str, str]]:
    """{real_filename: {version, url, filename, sha1}} of the newer compatible primary Modrinth file."""
    loader = (loader or "").lower()
    if not loader or loader == "vanilla" or not mc_version:
        return {}
    loaders = ["quilt", "fabric"] if loader == "quilt" else [loader]
    hash_to_name: dict[str, str] = {}
    for fn in filenames:
        if is_cancelled and is_cancelled():
            return {}
        path = os.path.join(mods_dir, fn)
        if not os.path.isfile(path):
            continue
        real = fn[: -len(".disabled")] if fn.lower().endswith(".disabled") else fn
        hash_to_name[JAR_FACTS.get("sha1", path, sha1_file)] = real
    if not hash_to_name or (is_cancelled and is_cancelled()):
        return {}
    latest = api.check_version_updates(list(hash_to_name), loaders=loaders, game_versions=[mc_version], algorithm="sha1") or {}
    # Same rule as pick_pack_version: a release wins over a newer alpha/beta, but nobody is sent back to an older one
    pre = [h for h, ver in latest.items() if (ver or {}).get("version_type", "release") != "release"]
    if pre and not (is_cancelled and is_cancelled()):
        releases = api.check_version_updates(pre, loaders=loaders, game_versions=[mc_version], algorithm="sha1",
                                             version_types=["release"]) or {}
        current = api.get_versions_by_hashes(list(releases), algorithm="sha1") if releases else {}
        for h, release in releases.items():
            if (current.get(h) or {}).get("date_published", "") <= release.get("date_published", ""):
                latest[h] = release
            else:
                del latest[h]
    updates: dict[str, dict[str, str]] = {}
    for h, ver in latest.items():
        files = (ver or {}).get("files") or []
        if not files or h not in hash_to_name:
            continue
        # Re-check Modrinth's filter locally: an update the profile can't run is no update.
        if mc_version not in (ver.get("game_versions") or []) or not set(loaders) & set(ver.get("loaders") or []):
            continue
        primary = next((f for f in files if f.get("primary")), files[0])
        new_sha1 = (primary.get("hashes") or {}).get("sha1")
        version = _short_version(str(ver.get("version_number") or ""), ver.get("game_versions") or [])
        if new_sha1 and new_sha1 != h and version:  # no version text → no badge, so don't count it either
            updates[hash_to_name[h]] = {"version": version, "url": str(primary.get("url") or ""),
                                        "filename": str(primary.get("filename") or ""), "sha1": new_sha1}
    return updates


def recover_interrupted_mod_updates(mods_dir: str) -> None:
    """Undo mod swaps cut short by a power cut: the old jar is still set aside while its new one was never put in place.
    Only call while no update can be running.
    shortcut: mods swapped before the cut keep the new version, so the set may be mixed; a journal of the swap would undo all."""
    try:
        names = os.listdir(mods_dir)
    except OSError:
        return
    downloads = {n for n in names if n.endswith(".vega-update")}
    for name in names:
        if not name.endswith(".vega-old"):
            continue
        original = name[:-len(".vega-old")]
        download = original.removesuffix(".disabled") + ".vega-update"
        if download in downloads and not os.path.exists(os.path.join(mods_dir, original)):
            try:
                os.replace(os.path.join(mods_dir, name), os.path.join(mods_dir, original))
            except OSError as e:
                print(f"Mod geri alınamadı: {name}: {e}")
                downloads.discard(download)  # kept, so that the next start tries again
    for name in downloads:
        try:
            os.remove(os.path.join(mods_dir, name))
        except OSError:
            pass


def apply_mod_updates(mods_dir: str, updates: dict[str, dict[str, str]], download=ModrinthAPI.download_file,
                      on_progress: Optional[Callable[[int, int], None]] = None,
                      is_cancelled: Optional[Callable[[], bool]] = None,
                      loader: str = "", platform: Optional[dict[str, str]] = None,
                      ) -> tuple[list[str], list[str], dict[str, str]]:
    """Download every newer file, leave out those that would clash, then swap the rest all together or not at all.
    Returns (updated, failed, {held back: what it clashes with})."""
    import mod_compat
    failed: list[str] = []
    downloads: dict[str, tuple[str, str]] = {}  # real name -> (new name, downloaded file)

    def installed_path(real: str) -> Optional[str]:
        path = os.path.join(mods_dir, real)
        return next((p for p in (path, path + ".disabled") if os.path.isfile(p)), None)

    total = len(updates)
    try:
        for i, (real, info) in enumerate(updates.items(), 1):
            if is_cancelled and is_cancelled():
                return [], failed, {}
            new_name = info.get("filename") or ""
            tmp = os.path.join(mods_dir, real + ".vega-update")
            downloads[real] = (new_name, tmp)
            try:
                # Filename comes from the network: no paths, jars only.
                if (not installed_path(real) or not info.get("url") or os.path.basename(new_name) != new_name
                        or "/" in new_name or "\\" in new_name or not new_name.lower().endswith(".jar")):
                    raise ValueError(new_name)
                if not download(info["url"], tmp) or sha1_file(tmp) != info.get("sha1"):
                    raise ValueError("download or hash mismatch")
            except Exception:
                failed.append(real)
            if on_progress:
                on_progress(i, total)

        # Looked up after the downloads: the user may have switched off or deleted a mod meanwhile.
        ready: dict[str, tuple[str, str, str]] = {}  # real name -> (old path, new path, downloaded file)
        for real, (new_name, tmp) in downloads.items():
            old = installed_path(real)
            if old and real not in failed:
                ready[real] = (old, os.path.join(mods_dir, new_name + (".disabled" if old.endswith(".disabled") else "")), tmp)

        # Disabled mods are not loaded, so they can neither clash nor satisfy anyone.
        installed = {n: mod_compat.read_mod_info(os.path.join(mods_dir, n), loader) or mod_compat.ModInfo()
                     for n in os.listdir(mods_dir) if n.lower().endswith(".jar")}
        incoming = {r: mod_compat.read_mod_info(tmp, loader) for r, (old, _dest, tmp) in ready.items()
                    if not old.endswith(".disabled")}
        held = {r: "?" for r, info in incoming.items() if info is None}  # cannot be checked: keep the old one
        while more := (mod_compat.find_held_updates(installed, {r: i for r, i in incoming.items() if r not in held}, platform or {})
                       or mod_compat.find_moved_code({n: os.path.join(mods_dir, n) for n in installed},
                                                     {r: ready[r][2] for r in incoming if r not in held})):
            held.update(more)  # an update left out can take away what another one needs
        if is_cancelled and is_cancelled():
            return [], failed, {}

        done = [r for r in ready if r not in held]
        moves: list[tuple[str, str]] = []  # every rename so far, to be undone if a jar is locked (game open)
        try:
            for real in done:
                old, dest, tmp = ready[real]
                for path in (old, dest):
                    if os.path.exists(path):
                        os.replace(path, path + ".vega-old")
                        moves.append((path, path + ".vega-old"))
                os.replace(tmp, dest)
                moves.append((tmp, dest))
        except OSError as e:
            print(f"Mod güncellemesi geri alındı: {e}")
            for src, dst in reversed(moves):
                try:
                    os.replace(dst, src)
                except OSError as undo_error:
                    print(f"Geri alınamadı: {dst}: {undo_error}")
            return [], failed + done, held
        for real in done:
            _rename_pack_mod(mods_dir, real, downloads[real][0])
        for _src, dst in moves:
            if dst.endswith(".vega-old"):
                try:
                    os.remove(dst)
                except OSError:
                    pass  # not a .jar any more, so the game ignores it
        return done, failed, held
    finally:
        for _name, tmp in downloads.values():
            try:
                os.remove(tmp)
            except OSError:
                pass


_LOADER_WORDS = {"forge", "neoforge", "fabric", "quilt"}


def _short_version(version: str, game_versions: list[str]) -> str:
    """'1.5.5+1.20.4-forge' -> '1.5.5': drop MC-version and loader tokens so the badge doesn't look incompatible."""
    mc = {g.lower() for g in game_versions}

    def is_mc(token: str) -> bool:  # "1.20.1", "mc1.20", or "1.20" for a 1.20.1-tagged version
        t = token.lower().removeprefix("mc")
        return t in mc or any(g.startswith(t + ".") for g in mc)

    kept = [t for t in re.split(r"[-+_\s]+", version) if t and t.lower() not in _LOADER_WORDS and not is_mc(t)]
    return "-".join(kept) or version
