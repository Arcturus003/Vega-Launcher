from __future__ import annotations

import os
import re
import html
import sys
import threading
from urllib.parse import urlparse
from typing import Optional, Sequence
from net import plain_text, requests, save_response
from version_info import __version__


def _load_api_key() -> str:
    """Read CurseForge API key from CURSEFORGE_API_KEY env or an untracked local curseforge_key.txt file."""
    env_key = os.environ.get("CURSEFORGE_API_KEY", "").strip()
    if env_key:
        return env_key
    candidates = [
        os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), ".vega_launcher", "curseforge_key.txt"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "curseforge_key.txt"),
    ]
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "curseforge_key.txt"))
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as f:
                key = f.read().strip()
                if key:
                    return key
        except OSError:
            continue
    return ""


API_KEY = _load_api_key()
BASE_URL = "https://api.curseforge.com/v1"
GAME_ID = 432  # Minecraft

CLASS_IDS = {
    "mod": 6,
    "modpack": 4471,
    "shader": 6552,
    "resourcepack": 12,
    "datapack": 6945,
}

LOADER_IDS = {
    "forge": 1,
    "fabric": 4,
    "quilt": 5,
    "neoforge": 6,
}

SORT_FIELDS = {
    "relevance": 2,      # Popularity (CurseForge standard sort)
    "downloads": 6,      # TotalDownloads (Fixed: was 5 which is Author)
    "updated": 3,        # LastUpdated
    "newest": 11,        # ReleasedDate (Fixed: was 2 which is Popularity)
}

CATEGORY_MAPS = {
    "modpack": {
        "optimization": 4481,  # Small / Light
        "adventure": 4475,     # Adventure and RPG
        "technology": 4472,    # Tech
        "lightweight": 5128,   # Vanilla+
    },
    "mod": {
        "optimization": 6814,  # Performance
        "adventure": 422,      # Adventure and RPG
        "technology": 412,     # Technology
        "lightweight": 5191,   # Utility & QoL
    },
}


def cdn_key_headers(url: str) -> dict:
    """CurseForge's file servers ask for the API key too; no other host may see it."""
    parts = urlparse(url)
    return {"x-api-key": API_KEY} if API_KEY and parts.scheme == "https" and (parts.hostname or "").endswith(".forgecdn.net") else {}


def _loader_ids(loader) -> list[int]:
    names = [loader] if isinstance(loader, str) else loader or ()
    return [LOADER_IDS[n.lower()] for n in names if n.lower() in LOADER_IDS]


class SearchHits(list):
    """One page of search results; `total` counts the hits on every page."""
    def __init__(self, hits=(), total=0):
        super().__init__(hits)
        self.total = total


class CurseForgeAPI:
    """
    CurseForge Core / Eternal API client duck-typed to match ModrinthAPI interface
    for seamless pluggability into ContentCatalog and UI browser widgets.
    """
    _session_local = threading.local()

    @classmethod
    def get_session(cls) -> requests.Session:
        sess = getattr(cls._session_local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({
                "x-api-key": API_KEY,
                "User-Agent": f"VegaLauncher/{__version__}",
                "Accept": "application/json",
            })
            cls._session_local.session = sess
        return sess

    @classmethod
    def _get(cls, url: str, **kwargs) -> requests.Response:
        sess = cls.get_session()
        return sess.get(url, **kwargs)

    @classmethod
    def search_projects(
        cls,
        query: str = "",
        project_type: str = "mod",
        index: str = "relevance",
        limit: int = 24,
        version: Optional[str] = None,
        loader: Optional[str | Sequence[str]] = None,
        category: Optional[str] = None,
        offset: int = 0,
    ) -> Optional[SearchHits]:
        url = f"{BASE_URL}/mods/search"
        class_id = CLASS_IDS.get(project_type, 6)
        sort_field = SORT_FIELDS.get(index, 1)

        params: dict = {
            "gameId": GAME_ID,
            "classId": class_id,
            "sortField": sort_field,
            "sortOrder": "desc",
        }

        if query and query.strip():
            params["searchFilter"] = query.strip()

        if version and version not in ("all", "detect"):
            params["gameVersion"] = version

        loader_ids = _loader_ids(loader) if project_type != "shader" else []
        if loader_ids:
            params["modLoaderTypes"] = str(loader_ids)

        cat_map = CATEGORY_MAPS.get(project_type, CATEGORY_MAPS["modpack"])
        if category and category in cat_map:
            params["categoryId"] = cat_map[category]

        try:
            data = []
            total = 0
            end = min(offset + limit, 10000)  # the API refuses anything past its 10000th result
            for start in range(offset, end, 50):  # one request returns at most 50
                size = min(50, end - start)
                r = cls._get(url, params={**params, "index": start, "pageSize": size}, timeout=12)
                r.raise_for_status()
                body = plain_text(r.json())
                page = body.get("data", [])
                total = (body.get("pagination") or {}).get("totalCount") or 0
                data += page
                if len(page) < size:
                    break
        except Exception as e:
            print(f"[CurseForgeAPI] search_projects error: {e}")
            return None  # "could not ask", which is not "nothing found"

        q = (query or "").strip().lower()
        if q and index == "relevance":  # sorted by popularity: the pack typed by name must not sit below bigger ones
            data.sort(key=lambda m: not str(m.get("name") or "").lower().startswith(q))

        results = SearchHits(total=total)
        for m in data:
            mid = str(m["id"])
            authors = m.get("authors") or []
            author_name = authors[0].get("name", "") if authors else ""
            logo = m.get("logo") or {}
            icon_url = logo.get("url") or logo.get("thumbnailUrl") or ""

            # Extract distinct game versions from latestFilesIndexes and sort semantically
            versions = []
            for fi in m.get("latestFilesIndexes", []):
                gv = fi.get("gameVersion")
                if gv and gv not in versions:
                    versions.append(gv)

            def _parse_v(v_str: str):
                nums = re.findall(r'\d+', str(v_str))
                return [int(x) for x in nums[:3]] if nums else [0]

            versions.sort(key=_parse_v)

            categories = [c.get("name") for c in m.get("categories", []) if c.get("name")]
            slug = m.get("slug") or str(mid)

            results.append({
                "id": mid,
                "project_id": mid,
                "slug": slug,
                "title": m.get("name") or "Untitled",
                "author": author_name,
                "description": m.get("summary") or "",
                "downloads": m.get("downloadCount") or 0,
                "follows": m.get("thumbsUpCount") or 0,
                "icon_url": icon_url,
                "versions": versions,
                "categories": categories,
                "project_type": project_type,
                "source": "curseforge",
                "website_url": (m.get("links") or {}).get("websiteUrl") or f"https://www.curseforge.com/minecraft/{ {'mod': 'mc-mods', 'shader': 'shaders'}.get(project_type, 'modpacks') }/{slug}",
                "client_side": "optional",
            })
        return results

    @classmethod
    def get_project_details(cls, project_id: str) -> Optional[dict]:
        url = f"{BASE_URL}/mods/{project_id}"
        try:
            r = cls._get(url, timeout=12)
            r.raise_for_status()
            m = plain_text(r.json()).get("data", {})
            if not m:
                return None
        except Exception as e:
            print(f"[CurseForgeAPI] get_project_details error: {e}")
            return None

        mid = str(m["id"])
        authors = m.get("authors") or []
        author_name = authors[0].get("name", "") if authors else ""
        logo = m.get("logo") or {}
        icon_url = logo.get("url") or logo.get("thumbnailUrl") or ""
        slug = m.get("slug") or str(mid)

        gallery = []
        for s in m.get("screenshots", []):
            u = s.get("url") or s.get("thumbnailUrl")
            if u:
                gallery.append({"url": u, "title": s.get("title", "")})

        # Fetch full description if summary is short
        desc = m.get("summary") or ""
        try:
            desc_r = cls._get(f"{BASE_URL}/mods/{project_id}/description", timeout=8)
            if desc_r.status_code == 200:
                raw_html = desc_r.json().get("data", "")
                if raw_html:
                    clean_text = re.sub(r'<[^>]+>', ' ', raw_html)
                    clean_text = html.unescape(clean_text)
                    clean_text = re.sub(r'\s+', ' ', clean_text).strip()
                    if clean_text:
                        desc = plain_text(clean_text[:600])  # unescape can bring tags back: &lt;img ...&gt;
        except Exception:
            pass

        return {
            "id": mid,
            "project_id": mid,
            "slug": slug,
            "title": m.get("name") or "Untitled",
            "author": author_name,
            "description": desc,
            "downloads": m.get("downloadCount") or 0,
            "follows": m.get("thumbsUpCount") or 0,
            "icon_url": icon_url,
            "gallery": gallery,
            "website_url": (m.get("links") or {}).get("websiteUrl") or f"https://www.curseforge.com/minecraft/mc-mods/{slug}",
            "source": "curseforge",
        }

    @classmethod
    def get_project_versions(
        cls,
        project_id: str,
        game_version: Optional[str] = None,
        loader: Optional[str | Sequence[str]] = None,
    ) -> Optional[list[dict]]:
        url = f"{BASE_URL}/mods/{project_id}/files"
        params: dict = {"pageSize": 35}

        if game_version and game_version not in ("all", "detect"):
            params["gameVersion"] = game_version

        try:
            for loader_id in _loader_ids(loader) or [None]:  # this address takes one loader: Quilt first, then Fabric
                r = cls._get(url, params={**params, "modLoaderType": loader_id} if loader_id else params, timeout=12)
                r.raise_for_status()
                raw_files = plain_text(r.json()).get("data", [])
                if raw_files:
                    break
        except Exception as e:
            print(f"[CurseForgeAPI] get_project_versions error: {e}")
            return None  # "could not ask", which is not "no versions"

        versions = []
        for f in raw_files:
            fid = f["id"]
            fname = f.get("fileName") or f"file-{fid}.jar"
            dl_url = f.get("downloadUrl")  # None: the author allows downloads only on the CurseForge website

            g_vers = [v for v in f.get("gameVersions", []) if re.match(r'^\d+\.\d+', v)]
            loaders = [v.lower() for v in f.get("gameVersions", []) if v.lower() in ("forge", "fabric", "quilt", "neoforge")]

            versions.append({
                "id": str(fid),
                "project_id": str(project_id),
                "name": f.get("displayName") or fname,
                "version_number": f.get("displayName") or fname,
                "version_type": {2: "beta", 3: "alpha"}.get(f.get("releaseType"), "release"),
                "game_versions": g_vers,
                "loaders": loaders,
                "download_url": dl_url,
                "dependencies": [
                    {"project_id": str(d["modId"]), "dependency_type": "required" if d.get("relationType") == 3 else "optional"}
                    for d in f.get("dependencies") or [] if d.get("modId")],
                "is_available": f.get("isAvailable", True),
                "files": [{
                    "filename": fname,
                    "url": dl_url,
                    "primary": True,
                    "size": f.get("fileLength", 0),
                }]
            })
        return versions

    @classmethod
    def get_latest_version_file(
        cls,
        project_id: str,
        game_version: Optional[str] = None,
        loader: Optional[str | Sequence[str]] = None,
    ) -> Optional[dict]:
        versions = cls.get_project_versions(project_id, game_version=game_version, loader=loader)
        if versions is None:
            raise ConnectionError(f"could not load the versions of {project_id}")
        if not versions:
            return None
        from mod_manager import pick_pack_version  # mod_manager imports this module
        v = pick_pack_version(versions)
        files = v.get("files", [])
        if not files:
            return None
        res = dict(files[0])
        res["version_id"] = v.get("id")
        res["dependencies"] = v.get("dependencies") or []
        return res

    @classmethod
    def get_project_label(cls, project_id: str | int) -> str:
        """'Name (web page)' for messages; empty when CurseForge cannot be asked."""
        try:
            r = cls._get(f"{BASE_URL}/mods/{project_id}", timeout=5)
            r.raise_for_status()
            m = plain_text(r.json())["data"]
            return f"{m['name']} ({(m.get('links') or {}).get('websiteUrl') or project_id})"
        except Exception:
            return ""

    @classmethod
    def get_files(cls, file_ids: Sequence[str | int]) -> dict[str, dict]:
        """{file id: {"url", "sha1", "name", "gone"}} in one request; empty when CurseForge cannot be asked.
        gone: the author deleted the file, so the website has no download either (no url alone: website only)."""
        try:
            r = cls.get_session().post(f"{BASE_URL}/mods/files", json={"fileIds": [int(i) for i in file_ids if i]}, timeout=20)
            r.raise_for_status()
            return {str(f["id"]): {
                "url": f.get("downloadUrl"),
                "sha1": next((h["value"] for h in f.get("hashes") or [] if h.get("algo") == 1), None),
                "name": plain_text(f.get("fileName") or ""),
                "gone": not f.get("downloadUrl") and f.get("isAvailable") is False,
            } for f in r.json()["data"]}
        except Exception as e:
            print(f"[CurseForgeAPI] get_files error: {e}")
            return {}

    @classmethod
    def get_classes(cls, project_ids: Sequence[str | int]) -> dict[str, int]:
        """{project id: class id (see CLASS_IDS)} in one request; empty when CurseForge cannot be asked."""
        try:
            r = cls.get_session().post(f"{BASE_URL}/mods", json={"modIds": [int(i) for i in project_ids if i]}, timeout=20)
            r.raise_for_status()
            return {str(m["id"]): m.get("classId") for m in r.json()["data"]}
        except Exception as e:
            print(f"[CurseForgeAPI] get_classes error: {e}")
            return {}

    @classmethod
    def get_file_download_url(cls, project_id: str | int, file_id: str | int) -> Optional[str]:
        """Query official API for authenticated direct download URL."""
        url = f"{BASE_URL}/mods/{project_id}/files/{file_id}/download-url"
        try:
            r = cls._get(url, timeout=10)
            if r.status_code == 200:
                data = r.json().get("data")
                if data and isinstance(data, str) and data.startswith("http"):
                    return data
        except Exception:
            pass
        return None

    @classmethod
    def download_file(cls, url: str, dest_path: str) -> bool:
        """Download file with support for redirects to Forge CDN mirrors."""
        try:
            r = requests.get(
                url,
                headers={"User-Agent": f"VegaLauncher/{__version__}", **cdn_key_headers(url)},
                stream=True,
                timeout=30,
                allow_redirects=True,
            )
            r.raise_for_status()
            save_response(r, dest_path)
            return True
        except Exception as e:
            print(f"[CurseForgeAPI] download_file error: {e}")
            return False
