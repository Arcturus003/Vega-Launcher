"""Human-readable mod names: jar metadata first, cleaned-up file name as fallback."""
from __future__ import annotations

import json
import re
import tomllib
import zipfile
from urllib.parse import unquote
import os

from i18n import tx

_NUMERIC_ID = re.compile(r"^\d+(?:[\s_-]+\d+)*$")
_BRACKET_TAGS = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+")
_ERRORS = (zipfile.BadZipFile, KeyError, ValueError, TypeError, AttributeError, tomllib.TOMLDecodeError, OSError)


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
                    data = tomllib.loads(z.read(toml_name).decode("utf-8", "replace"))
                    mod = (data.get("mods") or [{}])[0]
                    name = str(mod.get("displayName") or mod.get("modId") or "").strip()
                    version = str(mod.get("version") or "").strip()
                    if "${" in version:  # Forge build placeholder, real value lives in the manifest
                        version = _manifest_version(z)
                    return (name, version) if name else None
            if "fabric.mod.json" in names:
                data = json.loads(z.read("fabric.mod.json").decode("utf-8", "replace"), strict=False)
                name = str(data.get("name") or data.get("id") or "").strip()
                return (name, str(data.get("version") or "").strip()) if name else None
            if "quilt.mod.json" in names:
                ql = json.loads(z.read("quilt.mod.json").decode("utf-8", "replace"), strict=False).get("quilt_loader", {})
                name = str((ql.get("metadata") or {}).get("name") or ql.get("id") or "").strip()
                return (name, str(ql.get("version") or "").strip()) if name else None
    except _ERRORS:
        return None
    return None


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
    meta = read_jar_metadata(path)
    if meta:
        name, version = meta
        return name, (f"v{version}" if version else "Mod"), False
    return fast_display_name(os.path.basename(path))
