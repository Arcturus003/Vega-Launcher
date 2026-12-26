from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import tempfile
import threading
import urllib.parse
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from net import requests, save_response
from PySide6.QtCore import QThread, Signal
from curseforge_api import CurseForgeAPI
from i18n import tx, is_en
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
    from runtime_provisioner import RuntimeProvisioner
    ver = str(pdata.get("game_version") or "").strip()
    if ver:
        clean = RuntimeProvisioner.extract_base_version(ver, default=ver)
        if clean:
            return clean
    ver_str = pdata.get("version")
    if not ver_str:
        return None
    return RuntimeProvisioner.extract_base_version(ver_str, default=None)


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


class TransactionalRollback:
    """
    Atomic directory backup & rollback context manager for modpack updates (see GLOSSARY.md).
    Moves protected subdirectories (`mods`, `config`) to `<name>.old_bak` before installation,
    restores them on exception/cancellation, and purges `.old_bak` on clean commit.
    """
    def __init__(self, profile_dir: str | Path, enabled: bool = True, subdirs: Sequence[str] = ("mods", "config")):
        self.profile_dir = Path(profile_dir)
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
                if cur.exists():
                    os.replace(cur, bak)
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
                shutil.rmtree(cur, ignore_errors=True)
                try:
                    os.replace(bak, cur)
                except OSError as err:  # the backup stays and is restored next time
                    print(f"[TransactionalRollback] Warning: Could not restore {name}: {err}")
        self.rolled_back = True

    @staticmethod
    def _discard(bak: Path, done: Path) -> None:
        shutil.rmtree(bak, ignore_errors=True)
        if not bak.exists():
            done.unlink(missing_ok=True)

    def commit(self) -> None:
        if not self.enabled or not self.profile_dir.exists():
            return
        pending = [(bak, done) for _cur, bak, done in map(self._paths, self.subdirs) if bak.exists()]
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


USER_FILES = ("options.txt", "servers.dat")  # the player's own settings and server list


def _copy_overrides(pack_dir: str, base_prof: str, is_update: bool, undo_dir: str, cancelled: Callable[[], bool]) -> bool:
    """Copy the pack's override folders into the profile. On an error or cancel an update puts back every file it
    replaced (TransactionalRollback covers only mods/ and config/). Returns False when cancelled."""
    undo: list[tuple[str, Optional[str]]] = []

    def _undo():
        for dst, saved in reversed(undo):
            if saved:
                shutil.copy2(saved, dst)
            elif os.path.exists(dst):
                os.remove(dst)

    try:
        for folder in ("overrides", "client-overrides"):
            src_root = os.path.join(pack_dir, folder)
            for root, _dirs, names in os.walk(src_root):
                for name in names:
                    if cancelled():
                        _undo()
                        return False
                    src = os.path.join(root, name)
                    rel = os.path.relpath(src, src_root)
                    dst = os.path.realpath(os.path.join(base_prof, rel))
                    if not dst.startswith(base_prof + os.sep):
                        continue
                    exists = os.path.exists(dst)
                    if is_update:
                        if exists and rel.lower() in USER_FILES:
                            continue
                        saved = os.path.join(undo_dir, str(len(undo))) if exists else None
                        if saved:
                            shutil.copy2(dst, saved)
                        undo.append((dst, saved))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
    except Exception:
        _undo()
        raise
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
        )


_MOD_METADATA = ("META-INF/mods.toml", "META-INF/neoforge.mods.toml", "fabric.mod.json", "quilt.mod.json", "mcmod.info")


def content_kind(path) -> str:
    """What a downloaded archive really is: "mod", "client_mod" (Fabric environment=client),
    "shaderpack", "resourcepack" or "unknown". CurseForge packs list every file without a type,
    so shader/resource packs used to land in mods/ and stop the game from loading."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if any(m in names for m in _MOD_METADATA):
                if "fabric.mod.json" in names and not any(m in names for m in _MOD_METADATA[:2]):
                    try:
                        if json.loads(z.read("fabric.mod.json").decode("utf-8", "replace")).get("environment") == "client":
                            return "client_mod"
                    except (ValueError, AttributeError):
                        pass
                return "mod"
    except (OSError, zipfile.BadZipFile):
        return "unknown"
    if any(n.endswith((".class", ".jar")) for n in names):
        return "mod"  # a plain or jar-in-jar library (e.g. Kotlin for Forge, FMLModType: LIBRARY): let the loader decide
    if any(n.startswith("shaders/") or "/shaders/" in n for n in names):
        return "shaderpack"
    if any(n == "pack.mcmeta" or n.endswith("/pack.mcmeta") for n in names):
        return "resourcepack"
    return "unknown"


def _move_pack_out_of_mods(path: str, profile_dir: str) -> str:
    """Move a shader/resource pack that was saved into mods/ to its own folder; returns the final path."""
    folder = {"shaderpack": "shaderpacks", "resourcepack": "resourcepacks"}.get(content_kind(path))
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
                if _move_pack_out_of_mods(path, profile_dir) != path:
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
        if hasattr(requests.get, "mock_calls"):
            return requests.get(url, **kwargs)
        return cls.get_session().get(url, **kwargs)

    @classmethod
    def _post(cls, url, **kwargs):
        if hasattr(requests.post, "mock_calls"):
            return requests.post(url, **kwargs)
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
        return response.json()

    @staticmethod
    def get_projects(project_ids):
        """Project objects (with client_side/server_side) for many ids in one request. Raises on errors."""
        response = ModrinthAPI._get(
            f"{ModrinthAPI.BASE_URL}/projects",
            params={"ids": json.dumps(list(project_ids))},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()

    @staticmethod
    def check_version_updates(file_hashes, loaders=None, game_versions=None, algorithm="sha1"):
        """{hash: latest compatible version} via /version_files/update. Raises on network/API errors."""
        payload = {"hashes": list(file_hashes), "algorithm": algorithm}
        if loaders:
            payload["loaders"] = list(loaders)
        if game_versions:
            payload["game_versions"] = list(game_versions)
        # Short timeouts: this runs in a worker the app waits for on quit.
        response = ModrinthAPI._post(f"{ModrinthAPI.BASE_URL}/version_files/update", json=payload, timeout=(5, 10))
        response.raise_for_status()
        return response.json()

    @staticmethod
    def search_projects(query, project_type="mod", index="relevance", limit=12, version=None, loader=None, category=None):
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
            "facets": json.dumps(facets),
        }
        try:
            r = ModrinthAPI._get(url, params=params, timeout=10)
            r.raise_for_status()
            return r.json().get("hits", [])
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
            return response.json()
        except Exception as e:
            print(f"Modrinth Versions API Hatası: {e}")
            return []

    @staticmethod
    def get_project_details(project_id):
        url = f"{ModrinthAPI.BASE_URL}/project/{project_id}"
        try:
            response = ModrinthAPI._get(url, timeout=15)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            print(f"Modrinth Project API Hatası: {e}")
            return None

    @staticmethod
    def get_latest_version_file(project_id, game_version=None, loader=None):
        url = f"{ModrinthAPI.BASE_URL}/project/{project_id}/version"
        params = {}
        if game_version:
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
            versions = response.json()

            if game_version:
                versions = [v for v in versions if game_version in v.get("game_versions", [])]
            if loader:
                if isinstance(loader, (list, tuple)):
                    req_loaders = [l.lower() for l in loader]
                elif str(loader).lower() == "quilt":
                    req_loaders = ["quilt", "fabric"]
                else:
                    req_loaders = [str(loader).lower()]
                versions = [
                    v for v in versions
                    if any(rl in [l.lower() for l in v.get("loaders", [])] for rl in req_loaders)
                ]

            if not versions:
                return None

            latest_version = versions[0]
            files = latest_version.get("files", [])
            if not files:
                return None

            res = dict(next((f for f in files if f.get("primary")), files[0]))
            res["version_id"] = latest_version.get("id")
            res["dependencies"] = latest_version.get("dependencies") or []
            return res
        except Exception as e:
            print(f"Modrinth Version API Hatası: {e}")
            return None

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
    return True


def replaced_mod_locked_msg(old_path: str, lang: Optional[str] = None) -> str:
    name = os.path.basename(old_path)
    return tx(f"'{name}' is in use, so it was not replaced. Close the game and try again.",
              f"'{name}' kullanımda olduğu için değiştirilmedi. Oyunu kapatıp tekrar deneyin.", lang)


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
    ) -> Optional[Artifact]:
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
            if chosen and chosen.get("url"):
                return Artifact(
                    project_id=project_id,
                    version_id=selected_version_obj.get("id", ""),
                    filename=chosen.get("filename", "pack.mrpack"),
                    url=chosen["url"],
                    content_type=policy.content_type,
                )

        # 2. Strict type-based CompatibilityPolicy resolution
        ctype = policy.content_type
        eff_loaders = list(policy.effective_loaders) if policy.effective_loaders else None
        if eff_loaders and len(eff_loaders) == 1:
            eff_loaders = eff_loaders[0]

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
        elif ctype == "modpack_update":
            # Modpack update: must match loader; prefers matching game_version first
            if not eff_loaders:
                return None
            file_data = None
            if policy.game_version:
                file_data = self.transport.get_latest_version_file(
                    project_id, game_version=policy.game_version, loader=eff_loaders
                )
            if not file_data:
                file_data = self.transport.get_latest_version_file(
                    project_id, game_version=None, loader=eff_loaders
                )
        else:
            # Initial modpack install with optional browser filters
            file_data = self.transport.get_latest_version_file(
                project_id, game_version=policy.game_version, loader=eff_loaders
            )

        if not file_data or not file_data.get("url"):
            return None

        return Artifact(
            project_id=project_id,
            version_id=file_data.get("version_id", ""),
            filename=file_data.get("filename", ""),
            url=file_data["url"],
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
            art = self.resolve_artifact(project_id, policy)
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
        import hashlib
        hashes = []
        try:
            for name in os.listdir(mods_dir):
                if name.lower().endswith(".jar"):
                    with open(os.path.join(mods_dir, name), "rb") as f:
                        hashes.append(hashlib.sha1(f.read()).hexdigest())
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
        seen = {project_id} | self._installed_project_ids(mods_dir)  # present under another file name: not added twice

        def _title(pid):
            details = getattr(self.transport, "get_project_details", lambda _p: None)(pid)
            return (details or {}).get("title") or pid

        budget = 25  # dependency installs per request, guards against a cyclic or runaway tree
        while queue and get_latest and budget > 0:
            info = get_latest(queue.pop(0), game_version=policy.game_version, loader=loaders) or {}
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
        return "\n".join(parts)

    @staticmethod
    def _download_archive_entries(
        files: list[dict],
        is_curseforge: bool,
        base_prof: str,
        _emit_status: Callable[[str], None],
        _emit_val: Callable[[int, int], None],
        _cancelled: Callable[[], bool],
        cancel_item_msg: str,
        lang: str,
    ) -> list[str]:
        total = len(files)
        completed = [0]
        lock = threading.Lock()
        failed_mods: list[str] = []

        def _download_single(file_info: dict) -> tuple[bool, str]:
            if _cancelled():
                return False, cancel_item_msg

            if is_curseforge:
                pid = file_info.get("projectID") or file_info.get("projectId")
                fid = file_info.get("fileID") or file_info.get("fileId")
                if not pid or not fid:
                    return True, ""
                api_dl = CurseForgeAPI.get_file_download_url(pid, fid)
                cf_url = api_dl or f"https://www.curseforge.com/api/v1/mods/{pid}/files/{fid}/download"
                dl_url = cf_url
                file_basename = f"{pid}-{fid}.jar"
                is_cf = True
            else:
                path = file_info.get("path")
                downloads = file_info.get("downloads", [])
                file_basename = os.path.basename(path) if path else (tx("Unknown File", "Bilinmeyen Dosya", lang))
                if not path or not downloads:
                    return False, file_basename + (tx(" (No download link)", " (İndirme linki yok)", lang))
                dl_url = None
                is_cf = False

            for _attempt in range(3):
                if _cancelled():
                    return False, cancel_item_msg
                part_path = None
                try:
                    cf_url = dl_url or downloads[_attempt % len(downloads)]  # retries walk the mirrors
                    with requests.get(
                        cf_url,
                        headers=ModrinthAPI.HEADERS,
                        timeout=20,
                        allow_redirects=True,
                        stream=True,
                    ) as fr:
                        fr.raise_for_status()

                        if is_cf:
                            parsed_url = urllib.parse.urlparse(fr.url)
                            parsed_name = os.path.basename(parsed_url.path)
                            if parsed_name and parsed_name.lower().endswith((".jar", ".zip")):
                                file_basename = parsed_name
                            target_path = os.path.abspath(os.path.join(base_prof, "mods", file_basename))
                        else:
                            target_path = os.path.abspath(os.path.join(base_prof, file_info.get("path", "")))
                        # abspath, not realpath: under 15 parallel downloads realpath can return a "\\?\" prefixed path and fail the check.

                        if not target_path.startswith(base_prof + os.sep):
                            err_label = f"Project ID: {file_info.get('projectID')}" if is_cf else file_basename
                            return False, tx(f"{err_label} (Invalid file path)", f"{err_label} (Geçersiz dosya yolu)", lang)
                        os.makedirs(os.path.dirname(target_path), exist_ok=True)

                        hashes = file_info.get("hashes") if isinstance(file_info.get("hashes"), dict) else {}
                        hash_algo = "sha512" if hashes.get("sha512") else ("sha1" if hashes.get("sha1") else None)
                        expected_hash = str(hashes.get(hash_algo) or "").lower() if hash_algo else ""
                        hasher = None
                        if hash_algo:
                            import hashlib
                            hasher = hashlib.new(hash_algo)

                        part_path = target_path + ".part"
                        with open(part_path, "wb") as f_out:
                            for chunk in fr.iter_content(chunk_size=65536):
                                if _cancelled():
                                    raise RuntimeError(cancel_item_msg)
                                if chunk:
                                    f_out.write(chunk)
                                    if hasher is not None:
                                        hasher.update(chunk)

                        if hasher is not None and hasher.hexdigest().lower() != expected_hash:
                            raise ValueError(f"Hash mismatch for {file_basename}")

                        os.replace(part_path, target_path)
                        part_path = None
                        if is_cf:
                            _move_pack_out_of_mods(target_path, base_prof)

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

            fail_id = f"Project ID: {file_info.get('projectID', 'unknown')}" if is_cf else file_basename
            return False, fail_id

        with concurrent.futures.ThreadPoolExecutor(max_workers=15) as executor:
            results = list(executor.map(_download_single, files))
            for ok, msg in results:
                if not ok:
                    failed_mods.append(msg)

        return failed_mods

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
        en = is_en(lang)
        cancel_res_msg = tx("Modpack installation cancelled.", "Modpack kurulumu iptal edildi.", lang)
        cancel_item_msg = tx("Cancelled", "İptal edildi", lang)

        def _emit_status(txt: str):
            if on_progress:
                on_progress(txt)

        def _emit_val(cur: int, tot: int):
            if on_progress_val:
                on_progress_val(cur, tot)

        def _emit_engine_pct(pct: int):
            # negative total = percentage mode (game engine), not a mod count
            _emit_val(pct, -100)

        def _cancelled() -> bool:
            return bool(is_cancelled and is_cancelled())

        rollback_mgr = TransactionalRollback(profile_dir, enabled=is_update)
        try:
            rollback_mgr.__enter__()
            with tempfile.TemporaryDirectory() as tmpdirname, tempfile.TemporaryDirectory() as undo_dir:
                if is_local:
                    mrpack_path = pack_source
                else:
                    _emit_status(tx("Downloading modpack archive...", "Modpack arşivi indiriliyor...", lang))
                    _emit_val(0, 0)
                    mrpack_path = os.path.join(tmpdirname, "pack.zip")
                    with requests.get(pack_source, headers=ModrinthAPI.HEADERS, timeout=30, stream=True) as r:
                        r.raise_for_status()
                        with open(mrpack_path, "wb") as f:
                            for chunk in r.iter_content(chunk_size=65536):
                                if _cancelled():
                                    break
                                if chunk:
                                    f.write(chunk)

                if _cancelled():
                    rollback_mgr.rollback()
                    return InstallResult(
                        ok=False,
                        message=cancel_res_msg,
                        rolled_back=rollback_mgr.rolled_back,
                    )

                _emit_status(tx("Extracting archive...", "Arşiv açılıyor...", lang))
                _emit_val(0, 0)
                try:
                    ContentCatalog.extract_zip_safely(mrpack_path, tmpdirname)
                except Exception as e:
                    rollback_mgr.rollback()
                    return InstallResult(
                        ok=False,
                        message=tx(f"Archive extraction failed: {e}", f"Arşiv açma başarısız: {e}", lang),
                        rolled_back=rollback_mgr.rolled_back,
                    )

                mr_index_path = None
                cf_index_path = None
                for root, _dirs, files_in_dir in os.walk(tmpdirname):
                    if "modrinth.index.json" in files_in_dir:
                        mr_index_path = os.path.join(root, "modrinth.index.json")
                        break
                    elif "manifest.json" in files_in_dir:
                        cf_index_path = os.path.join(root, "manifest.json")
                        break

                is_curseforge = False
                if cf_index_path:
                    is_curseforge = True
                    with open(cf_index_path, "r", encoding="utf-8") as f:
                        index = json.load(f)
                    tmpdirname = os.path.dirname(cf_index_path)
                elif mr_index_path:
                    with open(mr_index_path, "r", encoding="utf-8") as f:
                        index = json.load(f)
                    tmpdirname = os.path.dirname(mr_index_path)
                else:
                    raise Exception(
                        tx("No valid Modpack format found! (modrinth.index.json or manifest.json missing)", "Geçerli bir Modpack formatı bulunamadı! (modrinth.index.json veya manifest.json eksik)", lang)
                    )

                new_version_id = ""
                failed_mods = []
                base_prof = os.path.realpath(str(profile_dir))

                if not is_curseforge:
                    deps = index.get("dependencies", {})
                    mc_version = deps.get("minecraft", "1.20.1")
                    forge_version = deps.get("forge")
                    fabric_version = deps.get("fabric-loader")
                    quilt_version = deps.get("quilt-loader")
                    neoforge_version = deps.get("neoforge")

                    if fabric_version:
                        _emit_val(0, 0)
                        new_version_id = self.loader_installer.install(
                            mc_version, "fabric", fabric_version, self.mc_dir, on_progress=_emit_status, on_progress_val=_emit_engine_pct
                        )
                    elif quilt_version:
                        _emit_val(0, 0)
                        new_version_id = self.loader_installer.install(
                            mc_version, "quilt", quilt_version, self.mc_dir, on_progress=_emit_status, on_progress_val=_emit_engine_pct
                        )
                    elif neoforge_version:
                        _emit_val(0, 0)
                        new_version_id = self.loader_installer.install(
                            mc_version, "neoforge", neoforge_version, self.mc_dir, on_progress=_emit_status, on_progress_val=_emit_engine_pct
                        )
                    elif forge_version:
                        _emit_val(0, 0)
                        new_version_id = self.loader_installer.install(
                            mc_version, "forge", forge_version, self.mc_dir, on_progress=_emit_status, on_progress_val=_emit_engine_pct
                        )
                    else:
                        new_version_id = mc_version

                    _emit_status(
                        tx(f"Reading requirements: MC {mc_version}, Loader: {new_version_id}", f"Gereksinimler okunuyor: MC {mc_version}, Yükleyici: {new_version_id}", lang)
                    )

                    files = [  # server-only entries (env.client "unsupported") do not belong on a client
                        f for f in index.get("files", [])
                        if (f.get("env") or {}).get("client") != "unsupported"
                    ]
                    failed_mods.extend(
                        self._download_archive_entries(
                            files, False, base_prof, _emit_status, _emit_val, _cancelled, cancel_item_msg, lang
                        )
                    )
                else:
                    mc_info = index.get("minecraft", {})
                    mc_version = mc_info.get("version", "1.20.1")
                    loaders = mc_info.get("modLoaders", [])

                    new_version_id = mc_version
                    if loaders:
                        loader_id = loaders[0].get("id", "")
                        if loader_id.startswith("forge-"):
                            forge_version = loader_id.split("-", 1)[1].strip() or None
                            _emit_val(0, 0)
                            new_version_id = self.loader_installer.install(
                                mc_version, "forge", forge_version, self.mc_dir, on_progress=_emit_status, on_progress_val=_emit_engine_pct
                            )
                        elif loader_id.startswith("fabric-"):
                            fabric_version = loader_id.split("-", 1)[1].strip() or None
                            _emit_val(0, 0)
                            new_version_id = self.loader_installer.install(
                                mc_version, "fabric", fabric_version, self.mc_dir, on_progress=_emit_status, on_progress_val=_emit_engine_pct
                            )
                        elif loader_id.startswith("neoforge-"):
                            neoforge_version = loader_id.split("-", 1)[1].strip() or None
                            _emit_val(0, 0)
                            new_version_id = self.loader_installer.install(
                                mc_version, "neoforge", neoforge_version, self.mc_dir, on_progress=_emit_status, on_progress_val=_emit_engine_pct
                            )
                        elif loader_id.startswith("quilt-"):
                            quilt_version = loader_id.split("-", 1)[1].strip() or None
                            _emit_val(0, 0)
                            new_version_id = self.loader_installer.install(
                                mc_version, "quilt", quilt_version, self.mc_dir, on_progress=_emit_status, on_progress_val=_emit_engine_pct
                            )
                        else:
                            new_version_id = loader_id

                    _emit_status(
                        tx(f"Reading requirements: Loader: {new_version_id}", f"Gereksinimler okunuyor: Yükleyici: {new_version_id}", lang)
                    )

                    files = index.get("files", [])
                    failed_mods.extend(
                        self._download_archive_entries(
                            files, True, base_prof, _emit_status, _emit_val, _cancelled, cancel_item_msg, lang
                        )
                    )

                if _cancelled():
                    rollback_mgr.rollback()
                    return InstallResult(
                        ok=False,
                        message=cancel_res_msg,
                        rolled_back=rollback_mgr.rolled_back,
                    )
                if files and len(failed_mods) >= len(files):
                    # nothing downloaded (offline?): keep the old mods instead of committing an empty pack
                    rollback_mgr.rollback()
                    return InstallResult(
                        ok=False,
                        message=tx("No mod could be downloaded; the profile was left as it was.",
                                   "Hiçbir mod indirilemedi; profil olduğu gibi bırakıldı.", lang),
                        rolled_back=rollback_mgr.rolled_back,
                    )
                if is_update and failed_mods:
                    # a world opened without some of its mods loses their blocks: keep the working old pack
                    rollback_mgr.rollback()
                    names = ", ".join(failed_mods[:5]) + (" ..." if len(failed_mods) > 5 else "")
                    return InstallResult(
                        ok=False,
                        message=tx(f"{len(failed_mods)} mod(s) could not be downloaded, so the update was undone and the old version kept:\n{names}",
                                   f"{len(failed_mods)} mod indirilemedi; güncelleme geri alındı, eski sürüm duruyor:\n{names}", lang),
                        rolled_back=rollback_mgr.rolled_back,
                    )

                _emit_status(
                    tx("Copying settings, worlds, and config files...", "Ayarlar, Haritalar ve Config dosyaları kopyalanıyor...", lang)
                )
                _emit_val(0, 0)
                if not _copy_overrides(tmpdirname, base_prof, is_update, undo_dir, _cancelled):
                    rollback_mgr.rollback()
                    return InstallResult(
                        ok=False,
                        message=cancel_res_msg,
                        rolled_back=rollback_mgr.rolled_back,
                    )

            rollback_mgr.commit()
            if failed_mods:
                if en:
                    msg = (
                        "Modpack installed, but some mods could not be downloaded (they may have been removed from the server):\n"
                        + ", ".join(failed_mods[:5])
                    )
                    if len(failed_mods) > 5:
                        msg += f" ... and {len(failed_mods) - 5} more."
                else:
                    msg = (
                        "Modpack kuruldu, ancak bazı modlar indirilemedi (Sunucudan silinmiş olabilirler):\n"
                        + ", ".join(failed_mods[:5])
                    )
                    if len(failed_mods) > 5:
                        msg += f" ... ve {len(failed_mods) - 5} tane daha."
                return InstallResult(ok=True, message=msg, version_id=new_version_id)
            return InstallResult(
                ok=True,
                message=tx("Modpack installed successfully!", "Modpack başarıyla kuruldu!", lang),
                version_id=new_version_id
            )

        except Exception as e:
            rollback_mgr.rollback()
            return InstallResult(
                ok=False,
                message=tx(f"Modpack installation error: {str(e)}", f"Modpack kurulum hatası: {str(e)}", lang),
                rolled_back=rollback_mgr.rolled_back,
            )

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
            art = self.resolve_artifact(project_id, policy)
            if is_cancelled and is_cancelled():
                break
            if art and art.version_id and art.version_id != current_version_id:
                updates.append((profile_id, art))
        return updates

    @staticmethod
    def extract_zip_safely(
        zip_path: str,
        target_dir: str,
        pattern: Optional[Callable[[str], bool]] = None,
        flatten: bool = False,
    ) -> list[str]:
        """
        Safely extracts entries from a zip archive ensuring no path traversal (Zip Slip).
        Returns a list of extracted file names.
        """
        extracted = []
        real_target = os.path.realpath(target_dir)
        os.makedirs(real_target, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            for zip_info in zip_ref.infolist():
                if zip_info.is_dir():
                    continue
                filename = zip_info.filename
                if pattern and not pattern(filename):
                    continue
                if flatten:
                    base_name = os.path.basename(filename)
                    if not base_name or ".." in base_name:
                        continue
                    dest = os.path.realpath(os.path.join(real_target, base_name))
                    if not (dest.startswith(real_target + os.sep) or dest == real_target):
                        continue
                    zip_info.filename = base_name
                    zip_ref.extract(zip_info, real_target)
                    extracted.append(base_name)
                else:
                    dest = os.path.realpath(os.path.join(real_target, filename))
                    if not (dest.startswith(real_target + os.sep) or dest == real_target):
                        continue
                    zip_ref.extract(zip_info, real_target)
                    extracted.append(filename)
        return extracted


DEFAULT_CATALOG = ContentCatalog()
DEFAULT_CURSEFORGE_CATALOG = ContentCatalog(transport=CurseForgeAPI)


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
    ):
        super().__init__()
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
            )
            self.search_finished.emit(results)
        except Exception:
            self.search_finished.emit(None)


class ProjectDetailsThread(QThread):
    task_finished = Signal(dict)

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
            if details:
                self.task_finished.emit(details)
        except Exception:
            pass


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
                if not latest_file:
                    latest_file = self.catalog.transport.get_latest_version_file(self.project_id, loader=plugin_loaders)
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
                self.download_finished.emit(res.ok, res.message)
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
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        source = self.pack_url
        if not self.is_local and self.project_id and self.policy:
            self.progress_update.emit(tx("Verifying compatible modpack version...", "Uyumlu modpack sürümü doğrulanıyor...", self.lang))
            self.progress_val.emit(0, 0)
            art = self.catalog.resolve_artifact(
                self.project_id,
                self.policy,
                selected_version_obj=self.selected_version_obj,
            )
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
                tx("Modpack download link not found.", "Modpack indirme bağlantısı bulunamadı.", self.lang),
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
        self.task_finished.emit(res.ok, res.message, res.version_id)


class UpdateCheckerThread(QThread):
    # profile_id, new_version_id, new_file_url
    update_available = Signal(str, str, str)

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
                self.update_available.emit(profile_id, art.version_id, art.url)
        except Exception as e:
            print(f"UpdateCheckerThread Hatası: {e}")


_SHA1_CACHE: dict = {}


def _sha1_file(path: str) -> str:
    """SHA1 of a file, cached by (path, size, mtime): the update check re-runs on every profile click."""
    import hashlib
    st = os.stat(path)
    key = (os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns)
    cached = _SHA1_CACHE.get(key)
    if cached:
        return cached
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    _SHA1_CACHE[key] = digest = h.hexdigest()
    return digest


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
        hash_to_name[_sha1_file(path)] = real
    if not hash_to_name or (is_cancelled and is_cancelled()):
        return {}
    latest = api.check_version_updates(list(hash_to_name), loaders=loaders, game_versions=[mc_version], algorithm="sha1") or {}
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


def apply_mod_updates(mods_dir: str, updates: dict[str, dict[str, str]], download=ModrinthAPI.download_file,
                      on_progress: Optional[Callable[[int, int], None]] = None,
                      is_cancelled: Optional[Callable[[], bool]] = None) -> tuple[list[str], list[str]]:
    """Swap each mod for its newer file; a file is replaced only after its SHA-1 matches. Returns (updated, failed)."""
    done: list[str] = []
    failed: list[str] = []
    total = len(updates)
    for i, (real, info) in enumerate(updates.items(), 1):
        if is_cancelled and is_cancelled():
            break
        tmp = None
        try:
            old = os.path.join(mods_dir, real)
            if not os.path.isfile(old):
                old += ".disabled"
            new_name = info.get("filename") or ""
            # Filename comes from the network: no paths, jars only.
            if (not os.path.isfile(old) or not info.get("url") or os.path.basename(new_name) != new_name
                    or "/" in new_name or "\\" in new_name or not new_name.lower().endswith(".jar")):
                raise ValueError(new_name)
            dest = os.path.join(mods_dir, new_name + (".disabled" if old.endswith(".disabled") else ""))
            tmp = dest + ".vega-update"
            if not download(info["url"], tmp) or _sha1_file(tmp) != info.get("sha1"):
                raise ValueError("download or hash mismatch")
            os.replace(tmp, dest)
            tmp = None
            if os.path.normcase(old) != os.path.normcase(dest) and not remove_replaced_mod(old, dest):
                raise OSError(f"{old} is in use")
            done.append(real)
        except Exception:
            failed.append(real)
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        if on_progress:
            on_progress(i, total)
    return done, failed


_LOADER_WORDS = {"forge", "neoforge", "fabric", "quilt"}


def _short_version(version: str, game_versions: list[str]) -> str:
    """'1.5.5+1.20.4-forge' -> '1.5.5': drop MC-version and loader tokens so the badge doesn't look incompatible."""
    mc = {g.lower() for g in game_versions}

    def is_mc(token: str) -> bool:  # "1.20.1", "mc1.20", or "1.20" for a 1.20.1-tagged version
        t = token.lower().removeprefix("mc")
        return t in mc or any(g.startswith(t + ".") for g in mc)

    kept = [t for t in re.split(r"[-+_\s]+", version) if t and t.lower() not in _LOADER_WORDS and not is_mc(t)]
    return "-".join(kept) or version
