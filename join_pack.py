"""Build a Modrinth .mrpack that lets friends join a local server with the same mods.

Pure logic, no Qt: safe to run in a worker thread.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import zipfile
from dataclasses import dataclass
from typing import Optional

from i18n import tx

# libraries/<path> holding one folder per installed loader version; checked in priority order
_LOADER_LIBS = (
    ("neoforge", ("net", "neoforged", "neoforge")),
    ("forge", ("net", "minecraftforge", "forge")),
    ("quilt-loader", ("org", "quiltmc", "quilt-loader")),
    ("fabric-loader", ("net", "fabricmc", "fabric-loader")),
)
_MC_VERSION_RE = re.compile(r"^1\.\d+(\.\d+)?$")


class JoinPackError(Exception):
    """The pack cannot be built (unknown Minecraft or loader version)."""


@dataclass
class JoinPackResult:
    path: str
    linked: int
    bundled: int
    warning: Optional[str] = None


def _version_key(v: str):
    # Tag each part so ints and strings never get compared directly ("1.0.1" vs "1.0.beta" raised TypeError).
    return [(0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"[.\-+]", v)]


def _subdirs(*parts) -> list[str]:
    path = os.path.join(*parts)
    if not os.path.isdir(path):
        return []
    return [d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d))]


def detect_pack_runtime(server_dir: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (mc_version, dependency_key, loader_version); dependency_key None means vanilla client."""
    libs = os.path.join(server_dir, "libraries")
    dep_key, loader_version, forge_mc = None, None, None
    for key, parts in _LOADER_LIBS:
        if os.path.isdir(os.path.join(libs, *parts)):
            dep_key = key
            # shortcut: several installed loader versions -> newest wins; upgrade to reading the server launch args if that guesses wrong
            versions = sorted(_subdirs(libs, *parts), key=_version_key)
            if versions:
                loader_version = versions[-1]
                if key == "forge" and "-" in loader_version:
                    forge_mc, loader_version = loader_version.split("-", 1)
            break

    mc_candidates = [d for d in _subdirs(server_dir, "versions") if _MC_VERSION_RE.match(d)]
    if len(mc_candidates) == 1:
        mc_version = mc_candidates[0]
    elif forge_mc:
        mc_version = forge_mc
    else:
        intermediary = [d for d in _subdirs(libs, "net", "fabricmc", "intermediary") if _MC_VERSION_RE.match(d)]
        mc_version = intermediary[0] if len(intermediary) == 1 else None
    return mc_version, dep_key, loader_version


def write_servers_dat(entries: list[tuple[str, str]]) -> bytes:
    """Uncompressed NBT for Minecraft's multiplayer list: {servers: [{name, ip}, ...]}."""

    def s(text: str) -> bytes:
        raw = text.encode("utf-8")
        return struct.pack(">H", len(raw)) + raw

    body = b""
    for name, ip in entries:
        body += b"\x08" + s("name") + s(name) + b"\x08" + s("ip") + s(ip) + b"\x00"
    return b"\x0a" + s("") + b"\x09" + s("servers") + b"\x0a" + struct.pack(">i", len(entries)) + body + b"\x00"


def _hash_file(path: str) -> tuple[str, str, int]:
    sha1, sha512, size = hashlib.sha1(), hashlib.sha512(), 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            sha1.update(chunk)
            sha512.update(chunk)
            size += len(chunk)
    return sha1.hexdigest(), sha512.hexdigest(), size


def build_join_pack(server_dir: str, server_name: str, address: str, out_path: str,
                    transport=None, lang: str = "tr") -> JoinPackResult:
    mc_version, dep_key, loader_version = detect_pack_runtime(server_dir)
    if not mc_version:
        raise JoinPackError(tx("Could not detect the server's Minecraft version.",
                               "Sunucunun Minecraft sürümü tespit edilemedi.", lang))
    if dep_key and not loader_version:
        raise JoinPackError(tx(f"Could not detect the {dep_key} version in the server's libraries folder.",
                               f"Sunucunun libraries klasöründe {dep_key} sürümü bulunamadı.", lang))

    dependencies = {"minecraft": mc_version}
    jars = []
    if dep_key:
        dependencies[dep_key] = loader_version
        mods_dir = os.path.join(server_dir, "mods")
        if os.path.isdir(mods_dir):
            for name in sorted(os.listdir(mods_dir)):
                path = os.path.join(mods_dir, name)
                if name.lower().endswith(".jar") and os.path.isfile(path):
                    jars.append((name, path, *_hash_file(path)))

    matches, warning = {}, None
    if jars:
        if transport is None:
            from mod_manager import ModrinthAPI
            transport = ModrinthAPI
        try:
            matches = transport.get_versions_by_hashes([j[3] for j in jars], algorithm="sha512") or {}
        except Exception:
            matches = {}
            warning = tx("Modrinth could not be reached; all mods were packed as files, so the pack may be large.",
                         "Modrinth'e ulaşılamadı; tüm modlar dosya olarak eklendi, paket büyük olabilir.", lang)

    files, bundled = [], []
    for name, path, sha1, sha512, size in jars:
        url = None
        for f in (matches.get(sha512) or {}).get("files", []):
            if (f.get("hashes") or {}).get("sha512") == sha512 and f.get("url"):
                url = f["url"]
                break
        if url:
            files.append({"path": f"mods/{name}", "hashes": {"sha1": sha1, "sha512": sha512},
                          "downloads": [url], "fileSize": size})
        else:
            bundled.append((name, path))

    index = {"formatVersion": 1, "game": "minecraft", "versionId": "1.0.0",
             "name": server_name, "files": files, "dependencies": dependencies}

    tmp_path = out_path + ".part"
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("modrinth.index.json", json.dumps(index, indent=2, ensure_ascii=False))
            z.writestr("overrides/servers.dat", write_servers_dat([(server_name, address)]))
            for name, path in bundled:
                z.write(path, f"overrides/mods/{name}")
        os.replace(tmp_path, out_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return JoinPackResult(path=out_path, linked=len(files), bundled=len(bundled), warning=warning)
