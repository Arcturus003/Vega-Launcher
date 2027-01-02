"""Which mod updates can be installed together, judged by the requirements the jars themselves declare (no Qt, no network)."""
from __future__ import annotations

import io
import json
import os
import re
import tomllib
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import zip_longest

from mod_metadata import _manifest_version, metadata_files

# A game or server that starts with an older Log4j can be attacked by a chat line (CVE-2021-44228)
LOG4J_JAR, LOG4J_SAFE = re.compile(r"log4j-core-(\d[\w.-]*)\.jar"), "2.15.0"
FABRIC_LOG4J_SAFE = "0.12.12"  # first Fabric Loader that closes it completely for every Minecraft version

_PRERELEASE = {"alpha": 0, "a": 0, "beta": 1, "b": 1, "milestone": 2, "m": 2, "rc": 3, "cr": 3, "pre": 3, "snapshot": 4}
_END = (1,)


@dataclass
class ModInfo:
    provides: dict = field(default_factory=dict)  # mod id -> [versions], jars bundled inside included
    deps: list = field(default_factory=list)  # (mod id, "required" | "optional" | "incompatible", version spec)


@lru_cache(maxsize=None)
def _tokens(version: str) -> tuple:
    # shortcut: one ordering for Maven and SemVer; they differ only on odd suffixes like "1.0-mc1.21"
    out = []
    for sep, tok in re.findall(r"([.\-_]?)(\d+|[a-z]+)", version.lower().split("+")[0]):
        if tok.isdigit():
            out.append((3 if sep == "-" else 4, int(tok)) if int(tok) else _END)
        elif tok in _PRERELEASE:
            out.append((0, _PRERELEASE[tok]))
        else:
            out.append(_END if tok in ("final", "ga", "release") else (2, tok))
    if version.endswith("-"):  # Fabric's "<0.6.10-": before every pre-release of 0.6.10
        out.append((-1,))
    return tuple(out)


def compare_versions(a: str, b: str) -> int:
    for x, y in zip_longest(_tokens(a), _tokens(b), fillvalue=_END):
        if x != y:
            return -1 if x < y else 1
    return 0


def _in_maven_range(version: str, spec: str) -> bool:
    ranges = re.findall(r"([\[(])([^\[\]()]*)([\])])", spec)
    for opening, body, closing in ranges:
        low, comma, high = (p.strip() for p in body.partition(","))
        if not comma:
            high = low
        above = not low or compare_versions(version, low) >= (0 if opening == "[" else 1)
        below = not high or compare_versions(version, high) <= (0 if closing == "]" else -1)
        if above and below:
            return True
    return not ranges  # "*" or a bare version only recommends


def _matches_fabric_term(version: str, term: str) -> bool:
    op, wanted = re.match(r"(>=|<=|>|<|=|\^|~)?(.*)", term).groups()
    nums = re.match(r"\d+(?:\.\d+)*", wanted)
    if not nums:
        return True  # "*"
    wildcard = re.search(r"\.[xX*]", wanted)
    if op in ("^", "~") or wildcard:
        parts = [int(n) for n in nums.group().split(".")]
        keep = len(parts) if wildcard else 1 if op == "^" else min(2, len(parts))
        upper = ".".join(map(str, parts[:keep - 1] + [parts[keep - 1] + 1])) + "-"
        return compare_versions(version, nums.group() if wildcard else wanted) >= 0 > compare_versions(version, upper)
    c = compare_versions(version, wanted)
    return {">=": c >= 0, "<=": c <= 0, ">": c > 0, "<": c < 0}.get(op, c == 0)


def version_matches(version: str, spec) -> bool:
    """spec: a Maven range (Forge/NeoForge) or a list of Fabric predicates, any of which may match."""
    version = version.strip().removeprefix("v")
    if not version[:1].isdigit():
        return True  # unknown version: nothing to compare
    if isinstance(spec, str):
        return _in_maven_range(version, spec)
    return any(all(_matches_fabric_term(version, t) for t in str(s).split()) for s in spec)


def _read_toml(z: zipfile.ZipFile, name: str, info: ModInfo) -> None:
    data = tomllib.loads(z.read(name).decode("utf-8-sig", "replace"))
    for mod in data.get("mods") or []:
        version = str(mod.get("version") or "")
        if "${" in version:
            version = _manifest_version(z)
        info.provides.setdefault(str(mod.get("modId") or ""), []).append(version)
    deps = data.get("dependencies")
    for dep_list in deps.values() if isinstance(deps, dict) else []:
        for d in dep_list if isinstance(dep_list, list) else []:
            kind = str(d.get("type") or ("required" if d.get("mandatory", True) else "optional")).lower()
            if kind in ("required", "optional", "incompatible") and str(d.get("side", "BOTH")).upper() != "SERVER":
                info.deps.append((str(d.get("modId") or ""), kind, str(d.get("versionRange") or "")))


def _read_fabric(z: zipfile.ZipFile, name: str, info: ModInfo) -> None:
    data = json.loads(z.read(name).decode("utf-8-sig", "replace"), strict=False)
    for mod_id in [data.get("id"), *(data.get("provides") or [])]:
        info.provides.setdefault(str(mod_id), []).append(str(data.get("version") or ""))
    for key, kind in (("depends", "required"), ("breaks", "incompatible")):
        for mod_id, spec in (data.get(key) or {}).items():
            if mod_id != "java":
                info.deps.append((mod_id, kind, spec if isinstance(spec, list) else [spec]))


def read_mod_info(jar, loader: str) -> ModInfo | None:
    """What the jar (path or file object) provides and needs under this loader; None if it cannot be read."""
    info = ModInfo()
    try:
        with zipfile.ZipFile(jar) as z:
            names = z.namelist()
            order = ["fabric.mod.json"] if loader in ("fabric", "quilt") else ["META-INF/mods.toml", "fabric.mod.json"]
            if loader == "neoforge":
                order.insert(0, "META-INF/neoforge.mods.toml")
            found = next((n for n in order if n in names), None)
            if found:
                (_read_fabric if found.endswith(".json") else _read_toml)(z, found, info)
            for name in names:
                if name.startswith("META-INF/") and name.endswith(".jar"):
                    inner = read_mod_info(io.BytesIO(z.read(name)), loader)
                    for mod_id, versions in (inner.provides if inner else {}).items():
                        info.provides.setdefault(mod_id, []).extend(versions)
    except Exception:  # third-party files: bad zip, bad toml, encrypted entry, wrong types…
        return None
    return info


def platform_versions(loader: str, engine_id: str | None) -> dict:
    """The loader as a pseudo mod; engine_id is the installed one ("neoforge-21.1.228"), empty if unknown."""
    m = re.search(re.escape(loader) + r"(?:-loader)?-(\d[\w.]*)", engine_id or "")
    version = m.group(1) if m else ""
    if loader == "quilt":
        return {"quilt_loader": version, "fabricloader": ""}
    return {"fabricloader" if loader == "fabric" else loader: version}


def _violations(mods: dict, platform: dict) -> dict:
    """{(file, needed mod id, kind)} that the loader would refuse to start with, in a stable order."""
    present = {mod_id: [(version, None)] for mod_id, version in platform.items()}
    for name, info in mods.items():
        for mod_id, versions in info.provides.items():
            present.setdefault(mod_id, []).extend((v, name) for v in versions)
    bad = {}
    for name, info in mods.items():
        for mod_id, kind, spec in info.deps:
            if mod_id == "minecraft":
                continue  # Modrinth's version tag decides; JEI, Iris and others declare "[1.21,1.21.1)" yet run on 1.21.1
            found = present.get(mod_id, [])
            if kind == "incompatible":
                broken = any(owner != name and version_matches(v, spec) for v, owner in found)
            else:
                broken = not any(version_matches(v, spec) for v, _ in found) and (kind == "required" or bool(found))
            if broken:
                bad[(name, mod_id, kind)] = None
    return bad


def find_held_updates(installed: dict, updated: dict, platform: dict) -> dict:
    """{file: what it clashes with} of the updates to leave out so that the rest adds no new conflict.

    installed / updated: {file name: ModInfo}. Problems the folder already has are not blamed on the updates."""
    baseline = _violations(installed, platform)
    active, held = dict(updated), {}

    def new_problems(without=()):
        mods = {**installed, **{k: v for k, v in active.items() if k not in without}}
        return [p for p in _violations(mods, platform) if p not in baseline]

    while problems := new_problems():
        # A mod that is not being updated cannot give way, so settle those first.
        name, mod_id, _kind = min(problems, key=lambda p: p[0] in active)
        others = [k for k in active if k != name
                  and (mod_id in active[k].provides or (k in installed and mod_id in installed[k].provides))]
        options = [o for o in ([name] if name in active else [], others) if o] or [list(active)]
        drop = min(options, key=lambda o: len(new_problems(o)) + len(o))
        for k in drop:
            held[k] = mod_id if k == name else name
            del active[k]
    return held


def find_moved_code(jars: dict[str, str], updated: dict[str, str]) -> dict[str, str]:
    """{updated file: mod that still uses its old code}, both as {file name: path}. Add-ons often call another mod without
    declaring it; when an update moved that mod's classes to another package, such an add-on stops the game.
    shortcut: only a moved main package is noticed, not a single removed class; compare all classes when that bites."""
    def classes(path: str) -> list[str]:
        try:
            with zipfile.ZipFile(path) as z:
                return [n for n in z.namelist() if n.endswith(".class") and "/" in n and not n.startswith("META-INF/")]
        except (OSError, zipfile.BadZipFile):
            return []

    moved: dict[str, str] = {}
    for name, new in updated.items():
        packages = Counter("/".join(n.split("/")[:-1][:3]) + "/" for n in classes(jars[name]))
        main = packages.most_common(1)[0][0] if packages else ""
        if main and not any(n.startswith(main) for n in classes(new)):
            moved[name] = main
    held: dict[str, str] = {}
    for user, path in {**jars, **updated}.items() if moved else ():
        names = classes(path)
        # a mod that has this package itself uses its own copy of a library
        wanted = {name: main.encode() for name, main in moved.items() if name != user and not any(n.startswith(main) for n in names)}
        if wanted and names:
            try:
                with zipfile.ZipFile(path) as z:
                    for code in map(z.read, names):
                        held.update({name: user for name, main in wanted.items() if name not in held and main in code})
            except Exception as e:  # a damaged or encrypted jar (zlib.error, RuntimeError...) must not stop the other updates
                print(f"Mod okunamadı: {user}: {e}")
    return held


_LOADER_MOD_IDS = {"neoforge": "neoforge", "forge": "forge", "fabric": "fabricloader", "quilt": "quilt_loader"}


def _needs_newer_version(version: str, spec) -> bool:
    """True when `version` fails `spec` because it is below a lower bound (upgrading can fix it, not upper-bound caps)."""
    version = version.strip().removeprefix("v")
    if not version[:1].isdigit() or version_matches(version, spec):
        return False
    if isinstance(spec, str):
        for opening, body, _closing in re.findall(r"([\[(])([^\[\]()]*)([\])])", spec):
            low = body.partition(",")[0].strip()
            if low and compare_versions(version, low) < (0 if opening == "[" else 1):
                return True
        return False
    for branch in spec:
        for term in str(branch).split():
            op, wanted = re.match(r"(>=|<=|>|<|=|\^|~)?(.*)", term).groups()
            if op in ("<", "<="):
                continue
            nums = re.match(r"\d+(?:\.\d+)*", wanted)
            if nums:
                target = nums.group() if re.search(r"\.[xX*]", wanted) else wanted
                if compare_versions(version, target) < (1 if op == ">" else 0):
                    return True
    return False


def loader_upgrade_needed(mods_dir: str, loader: str, current_version: str, side: str = "CLIENT") -> tuple[str, str] | None:
    """(mod_id, required_spec) for the first mod in mods_dir needing a newer loader than `current_version`, else None."""
    loader_key = (loader or "").lower().strip()
    target_id = _LOADER_MOD_IDS.get(loader_key)
    if not target_id or not current_version or not mods_dir or not os.path.isdir(mods_dir):
        return None
    if loader_key == "forge" and compare_versions(current_version, "25") < 0:
        return None  # Forge before Minecraft 1.13 does not read mods.toml; some jars carry one for newer versions
    exclude_side = "CLIENT" if side.upper() == "SERVER" else "SERVER"
    order = (
        ("fabric.mod.json",) if loader_key == "fabric" else
        ("quilt.mod.json", "fabric.mod.json") if loader_key == "quilt" else
        ("META-INF/neoforge.mods.toml", "META-INF/mods.toml") if loader_key == "neoforge" else
        ("META-INF/mods.toml",)
    )
    try:
        entries = sorted(os.listdir(mods_dir))
    except OSError:
        return None
    for fname in entries:
        if not fname.lower().endswith(".jar"):
            continue
        try:
            files = metadata_files(os.path.join(mods_dir, fname))
            found = next((m for m in order if m in files), None)
            if not found:
                continue
            text = files[found].decode("utf-8-sig", "replace")
            if found.endswith(".toml"):
                data = tomllib.loads(text)
                mod_name = str(((data.get("mods") or [{}])[0]).get("modId") or fname)
                deps = data.get("dependencies")
                for dep_list in deps.values() if isinstance(deps, dict) else []:
                    for d in dep_list if isinstance(dep_list, list) else []:
                        kind = str(d.get("type") or ("required" if d.get("mandatory", True) else "optional")).lower()
                        if (kind == "required" and str(d.get("modId") or "").lower() == target_id
                                and str(d.get("side", "BOTH")).upper() != exclude_side):
                            spec = str(d.get("versionRange") or "")
                            if _needs_newer_version(current_version, spec):
                                return (mod_name, spec)
            elif found == "fabric.mod.json":
                data = json.loads(text, strict=False)
                spec = (data.get("depends") or {}).get(target_id)
                if spec:
                    spec_list = spec if isinstance(spec, list) else [spec]
                    if _needs_newer_version(current_version, spec_list):
                        return (str(data.get("id") or fname), ", ".join(map(str, spec_list)))
            else:  # quilt.mod.json
                ql = json.loads(text, strict=False).get("quilt_loader") or {}
                for d in ql.get("depends") or []:
                    if isinstance(d, dict) and d.get("id") == target_id and not d.get("optional"):
                        spec = d.get("versions")
                        spec_list = spec if isinstance(spec, list) else ([spec] if spec else [])
                        if spec_list and _needs_newer_version(current_version, spec_list):
                            return (str(ql.get("id") or fname), ", ".join(map(str, spec_list)))
        except Exception:
            continue
    return None
