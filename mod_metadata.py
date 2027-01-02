"""Human-readable mod names: jar metadata first, cleaned-up file name as fallback."""
from __future__ import annotations

import json
import re
import tomllib
import zipfile
import zlib
import threading
from urllib.parse import unquote
import os

from i18n import tx
from net import plain_text
from profile_store import replace_file
from version_info import __version__

_NUMERIC_ID = re.compile(r"^\d+(?:[\s_-]+\d+)*$")
_BRACKET_TAGS = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+")
_ERRORS = (zipfile.BadZipFile, zlib.error, KeyError, ValueError, TypeError, AttributeError, tomllib.TOMLDecodeError, OSError)

METADATA_FILES = ("META-INF/mods.toml", "META-INF/neoforge.mods.toml", "fabric.mod.json", "quilt.mod.json", "mcmod.info")


class JarFacts:
    """What was read from each jar, remembered until the jar changes, also in `file` once the app has set it: opening
    hundreds of jars takes seconds, and Play, the mod list and server starts ask about the same ones."""
    def __init__(self):
        self.file = None
        self._jars = None  # {path: [size, mtime_ns, {what: value}]}
        self._changed = False
        self._lock = threading.Lock()

    def _load(self) -> dict:
        with self._lock:
            if self._jars is None:
                self._jars = {}
                try:
                    with open(self.file or "", encoding="utf-8") as f:
                        saved = json.load(f)
                    if saved["version"] == __version__:  # another version may read jars in another way
                        self._jars = saved["jars"]
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            return self._jars

    def get(self, what: str, path: str, read):
        """read(path), or its earlier answer. Only values that JSON keeps as they are."""
        st = os.stat(path)
        jars, path = self._load(), os.path.abspath(path)
        entry = jars.get(path)
        if not entry or entry[:2] != [st.st_size, st.st_mtime_ns]:
            entry = [st.st_size, st.st_mtime_ns, {}]
        if what not in entry[2]:
            value = read(path)
            if value is None:  # perhaps only locked just now
                return None
            with self._lock:
                known = jars.get(path)
                if known and known[:2] == entry[:2]:
                    entry = known  # another thread has read something else from this jar meanwhile
                entry[2][what] = value
                jars[path] = entry
                self._changed = True
        return entry[2][what]

    def save(self) -> None:
        """Not on the GUI thread."""
        if not (self.file and self._changed):
            return
        with self._lock:
            self._changed = False
            self._jars = {p: e for p, e in self._jars.items() if os.path.exists(p)}
            text = json.dumps({"version": __version__, "jars": self._jars})
            try:
                with open(self.file + ".part", "w", encoding="utf-8") as f:
                    f.write(text)
                replace_file(self.file + ".part", self.file)
            except OSError:
                pass  # read again next time


JAR_FACTS = JarFacts()


def _read_metadata(path: str) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        return {n: z.read(n).decode("latin-1") for n in METADATA_FILES if n in names}  # JSON has no bytes


def metadata_files(path: str) -> dict[str, bytes]:
    """{name: content} of the files in which a jar describes its mod."""
    return {n: text.encode("latin-1") for n, text in JAR_FACTS.get("metadata", path, _read_metadata).items()}


def _manifest_version(z: zipfile.ZipFile) -> str:
    try:
        text = z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
    except KeyError:
        return ""
    for line in text.splitlines():
        if line.startswith("Implementation-Version:"):
            return line.split(":", 1)[1].strip()
    return ""


def read_jar_metadata(path: str) -> tuple[str, str] | None:
    """(name, version) from neoforge/forge toml, fabric or quilt json; None if unreadable."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            for toml_name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                if toml_name in names:
                    data = tomllib.loads(z.read(toml_name).decode("utf-8-sig", "replace"))
                    mod = (data.get("mods") or [{}])[0]
                    name = str(mod.get("displayName") or mod.get("modId") or "").strip()
                    version = str(mod.get("version") or "").strip()
                    if "${" in version:  # Forge build placeholder, real value lives in the manifest
                        version = _manifest_version(z)
                    return (name, version) if name else None
            if "fabric.mod.json" in names:
                data = json.loads(z.read("fabric.mod.json").decode("utf-8-sig", "replace"), strict=False)
                name = str(data.get("name") or data.get("id") or "").strip()
                return (name, str(data.get("version") or "").strip()) if name else None
            if "quilt.mod.json" in names:
                ql = json.loads(z.read("quilt.mod.json").decode("utf-8-sig", "replace"), strict=False).get("quilt_loader", {})
                name = str((ql.get("metadata") or {}).get("name") or ql.get("id") or "").strip()
                return (name, str(ql.get("version") or "").strip()) if name else None
    except _ERRORS:
        return None
    return None


_PLATFORM_IDS = {"minecraft", "java", "fabricloader", "fabric-loader", "quilt_loader", "forge", "neoforge"}


def read_mod_requirements(path: str) -> tuple[set, set, int]:
    """(mod ids the jar provides, mod ids it requires, minimum Java major it requires or 0) from fabric.mod.json
    or a (neo)forge mods.toml; empty for anything unreadable."""
    try:
        files = metadata_files(path)
        if "fabric.mod.json" in files:
            data = json.loads(files["fabric.mod.json"].decode("utf-8-sig", "replace"), strict=False)
            ids = {str(data.get("id") or "")} | {str(x) for x in data.get("provides") or []}
            deps = data.get("depends") or {}
            java = re.search(r"(\d+)", str(deps.get("java") or ""))
            return ids - {""}, set(deps) - _PLATFORM_IDS, int(java.group(1)) if java else 0
        for toml_name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
            if toml_name in files:
                data = tomllib.loads(files[toml_name].decode("utf-8-sig", "replace"))
                ids = {str(m.get("modId") or "") for m in data.get("mods") or []} - {""}
                req = set()
                for dep_list in (data.get("dependencies") or {}).values():
                    for d in dep_list if isinstance(dep_list, list) else []:
                        required = d.get("mandatory") is True or str(d.get("type", "")).lower() == "required"
                        if required and str(d.get("side", "BOTH")).upper() != "CLIENT":  # client-side needs don't bind a server
                            req.add(str(d.get("modId") or ""))
                return ids, req - _PLATFORM_IDS - ids - {""}, 0
    except _ERRORS:
        pass
    return set(), set(), 0


def read_mod_id(path: str) -> str:
    """The jar's own mod id, without the aliases it "provides"; empty for anything unreadable."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            for toml_name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                if toml_name in names:
                    data = tomllib.loads(z.read(toml_name).decode("utf-8-sig", "replace"))
                    return str((data.get("mods") or [{}])[0].get("modId") or "")
            if "fabric.mod.json" in names:
                return str(json.loads(z.read("fabric.mod.json").decode("utf-8-sig", "replace"), strict=False).get("id") or "")
            if "quilt.mod.json" in names:
                data = json.loads(z.read("quilt.mod.json").decode("utf-8-sig", "replace"), strict=False)
                return str((data.get("quilt_loader") or {}).get("id") or "")
    except _ERRORS:
        pass
    return ""


def name_start(filename: str) -> str:
    """The file name before its version number, the same for every version of a mod: "3dskinlayers" of "3dskinlayers-1.0.jar"."""
    stem = _BRACKET_TAGS.sub("", re.sub(r"\.(?:jar|zip)(?:\.disabled)?$", "", filename.lower()))
    return re.split(r"(?<=.)[-_+ ]*v?\d", stem)[0]  # a first digit belongs to the name


def mod_keys(path: str) -> set[str]:
    """Two files with a key in common are versions of one mod: its id, and the start of the name (1.12 mods have no id here)."""
    return {read_mod_id(path), name_start(os.path.basename(path))} - {""}


def mods_min_java(mods_dir: str) -> int:
    """Highest Java major any mod in mods_dir asks for (Fabric "depends": {"java": ">=21"}); 0 if none."""
    try:
        jars = [os.path.join(mods_dir, n) for n in os.listdir(mods_dir) if n.lower().endswith(".jar")]
    except OSError:
        return 0
    return max((read_mod_requirements(p)[2] for p in jars), default=0)


def _real_filename(filename: str) -> str:
    return filename[: -len(".disabled")] if filename.lower().endswith(".disabled") else filename


def fast_display_name(filename: str) -> tuple[str, str, bool]:
    """(title, subtitle, unknown) from the file name alone; used for the first paint."""
    from installed_mods import _format_mod_display_name
    real = _real_filename(filename)
    # "[1.21.1] Security Craft v1.10.2.1.jar": drop leading [tags], treat spaces as separators
    cleaned = _BRACKET_TAGS.sub("", unquote(real)).strip().replace(" ", "-")
    title, subtitle = _format_mod_display_name(cleaned or real)
    if _NUMERIC_ID.match(title.strip()):
        return tx("Unknown mod", "Bilinmeyen mod"), real, True
    return title, subtitle, False


def display_name_for(path: str) -> tuple[str, str, bool]:
    try:
        meta = JAR_FACTS.get("name", path, read_jar_metadata)
    except OSError:
        meta = None
    if meta:
        name, version = map(plain_text, meta)
        return name, (f"v{version}" if version else "Mod"), False
    return fast_display_name(os.path.basename(path))
