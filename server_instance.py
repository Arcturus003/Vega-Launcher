from __future__ import annotations

import filecmp
import gzip
import hashlib
import html
import io
import json
import os
import re
import shutil
import uuid
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Optional

from profile_store import long_path, replace_file


DEFAULT_SERVER_PROPERTIES = (
    "#Minecraft server properties\n"
    "allow-flight=false\n"
    "allow-nether=true\n"
    "difficulty=easy\n"
    "enable-command-block=false\n"
    "gamemode=survival\n"
    "level-name=world\n"
    "max-players=20\n"
    "motd=A Minecraft Server\n"
    "online-mode=true\n"
    "pvp=true\n"
    "server-port=25565\n"
    "simulation-distance=10\n"
    "spawn-animals=true\n"
    "spawn-monsters=true\n"
    "spawn-npcs=true\n"
    "view-distance=10\n"
    "max-tick-time=-1\n"
)

# Old server.properties files store these as numbers
_DIFFICULTIES = {"0": "peaceful", "1": "easy", "2": "normal", "3": "hard"}
_GAMEMODES = {"0": "survival", "1": "creative", "2": "adventure", "3": "spectator"}



def offline_player_id(name: str) -> str:
    """The id a server with online-mode off gives this name: Java's nameUUIDFromBytes, MD5 without a namespace."""
    return str(uuid.UUID(bytes=hashlib.md5(f"OfflinePlayer:{name}".encode()).digest(), version=3))


CLIENT_MODS_BLACKLIST = (
    "sodium",
    "embeddium",
    "rubidium",
    "iris",
    "oculus",
    "emberlens",  # Oculus fork
    "colorwheel",  # Flywheel+Oculus shader addon; hard-requires oculus, so the server crashes without it
    "optifine",
    "immediatelyfast",
    "xaero",
    "blur",
    "badoptimizations",
    "crashassistant",
    "memorysweep",  # declares both sides but keeps loading client classes on a server (log spam every second)
    # CurseForge-only, so Modrinth cannot tell; they load client classes and the server refuses to start
    "stop_rendering",
    "holdmyitems",
    "super_early",
)


# Folders besides mods/ that change how a modpack plays: KubeJS keeps recipes and whole items in kubejs/, 1.12 packs
# in scripts/ (CraftTweaker), resources/ (ContentTweaker) and structures/ (Recurrent Complex). CustomNPCs keeps its
# NPCs in customnpcs/ and TaCZ its guns and recipes in tacz/. Backups take these and
# every folder the server got from its profile (synced_dirs).
PACK_DIRS = ("config", "kubejs", "defaultconfigs", "scripts", "resources", "structures", "customnpcs", "tacz")

# Profile folders that belong to the player or are not the pack's: everything else goes to the server, because any mod
# can keep its data in a folder of its own.
NOT_PACK_DIRS = {
    "saves", "logs", "crash-reports", "screenshots", "resourcepacks", "texturepacks", "shaderpacks", "bendspacks",
    "downloads", "local", "libraries", "versions", "assets", "natives", "runtime", "plugins", "changelogs", "journeymap",
    "xaero", "voxelmap", "schematics", "blueprints", "replay_recordings", "replay_videos", "dynamic-resource-pack-cache",
    "modernfix", "fancymenu_data", "fancymenu_setups", "justzoom_instance_data", "visual_keybinder",
    "distant_horizons_server_data", "figura", "essential", "emotes", "mcef-libraries",
}

# Where mods go that crashed the server because they only work on a player's computer.
CLIENT_MODS_DIR = "mods_sadece_istemci"

# Section-sign colour codes of the game, as the server list draws them.
MOTD_COLORS = dict(zip("0123456789abcdef", (
    "#000000", "#0000AA", "#00AA00", "#00AAAA", "#AA0000", "#AA00AA", "#FFAA00", "#AAAAAA",
    "#555555", "#5555FF", "#55FF55", "#55FFFF", "#FF5555", "#FF55FF", "#FFFF55", "#FFFFFF")))
MOTD_STYLES = {"l": "font-weight:700", "o": "font-style:italic", "n": "text-decoration:underline", "m": "text-decoration:line-through"}


def escape_property(value: str) -> str:
    """Java .properties escaping in plain ASCII: servers before 1.20 read the file as Latin-1 and garble Turkish letters."""
    out = value.replace("\\", "\\\\").replace("\n", "\\n")
    units = out.encode("utf-16-be")
    out = "".join(chr(u) if u < 128 else f"\\u{u:04X}" for u in (units[i] << 8 | units[i + 1] for i in range(0, len(units), 2)))
    return "\\" + out if out.startswith(" ") else out


def unescape_property(value: str) -> str:
    """Undo Java's escaping: the server rewrites the file with "\\!", "\\n" and "\\u00A7" in it."""
    def _one(m):
        c = m.group(1)
        return chr(int(c[1:], 16)) if len(c) == 5 else {"n": "\n", "t": "\t", "r": "", "f": ""}.get(c, c)
    text = re.sub(r"\\(u[0-9a-fA-F]{4}|.)", _one, value)
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")  # joins emoji halves


def _motd_chars(line: str) -> list[tuple[int, str, str, str]]:
    """The visible characters of a MOTD line: (index in the line, character, colour code, style codes)."""
    chars, color, styles, i = [], "", "", 0
    while i < len(line):
        if line[i] == "\u00a7" and i + 1 < len(line):
            code = line[i + 1].lower()
            if code in MOTD_COLORS or code == "r":  # a colour also ends bold, italic and so on, like in the game
                color, styles = code.replace("r", ""), ""
            elif code == "k" or code in MOTD_STYLES:
                styles += code if code not in styles else ""
            i += 2
            continue
        chars.append((i, line[i], color, styles))
        i += 1
    return chars


def format_motd(line: str, start: int, end: int, code: str) -> tuple[str, int, int]:
    """Apply a colour, a style (again = off) or "r" (plain) to line[start:end], or to the whole line when that is
    empty. Returns the new line and where the same characters are now."""
    chars = _motd_chars(line)
    picked = [n for n, c in enumerate(chars) if start <= c[0] < end] or list(range(len(chars)))
    if not picked:  # nothing typed yet: what comes next gets the format
        new = "" if code == "r" else ("" if code in MOTD_COLORS else line) + "\u00a7" + code
        return new, len(new), len(new)
    remove = all(code in chars[n][3] for n in picked)
    out, last, where = "", ("", ""), []
    for n, (_, char, color, styles) in enumerate(chars):
        if n in picked:
            if code == "r":
                color = styles = ""
            elif code in MOTD_COLORS:
                color = code
            else:
                styles = styles.replace(code, "") + ("" if remove else code)
        if (color, styles) != last:
            added = styles[len(last[1]):] if color == last[0] and styles.startswith(last[1]) else None
            out += "".join("\u00a7" + c for c in (added if added is not None else (color or "r") + styles))
            last = (color, styles)
        where.append(len(out))
        out += char
    return out, where[picked[0]], where[picked[-1]] + 1


def motd_to_html(motd: str) -> str:
    """The first two lines of a MOTD as the game's server list shows them."""
    lines = []
    for line in (motd.split("\n") + [""])[:2]:
        runs = []
        for (color, styles), run in groupby(_motd_chars(line), key=lambda c: c[2:]):
            css = [f"color:{MOTD_COLORS.get(color, '#AAAAAA')}", *(MOTD_STYLES[s] for s in styles if s in MOTD_STYLES)]
            runs.append(f'<span style="{";".join(css)}">{html.escape("".join(c[1] for c in run))}</span>')
        lines.append("".join(runs) or "&nbsp;")
    return "<br>".join(lines)


def read_property_lines(server_dir: str) -> list[str]:
    """Lines of server.properties. An old editor on a Turkish Windows saves it as cp1254 instead of UTF-8."""
    with open(os.path.join(server_dir, "server.properties"), "rb") as f:
        data = f.read()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("cp1254", errors="replace")
    return io.StringIO(text, newline=None).readlines()


def _copy_tree(src: str, dst: str, **options) -> None:
    shutil.copytree(long_path(src), long_path(dst), dirs_exist_ok=True, **options)


def pack_dirs(profile_dir: str) -> list[str]:
    """Top-level folders of a profile that a server of the same pack needs."""
    def _wanted(name: str) -> bool:
        low = name.lower()
        return low not in NOT_PACK_DIRS and not low.startswith((".", "mods", "xaero")) \
            and not re.search(r"^world\b|^world_|backup|yedek|cache", low)  # but "worldshape" is a mod's data
    return sorted(n for n in os.listdir(profile_dir) if _wanted(n) and os.path.isdir(os.path.join(profile_dir, n)))


_FATAL = re.compile(r'Exception in thread "main"|Failed to start the minecraft server'
                    r'|Encountered an unexpected exception|---- Minecraft Crash Report ----')


def fatal_part(text: str) -> str:
    """The console or crash report from the exception that ended the start; empty when nothing did."""
    fatal = [m.end() for m in _FATAL.finditer(text)]
    return text[fatal[-1]:] if fatal else ""


def client_mod_in_trace(text: str, mods_dir: str, names) -> set[str]:
    """The jar whose code asked for a client class in the exception that ended the start (Sodium stops the server before
    any report is written, so only the stack trace tells). `text` is the console or a plain crash report."""
    text = fatal_part(text).split("-- System Details --")[0]
    if not text:
        return set()
    if _MIXIN_OF.search(text):
        return _mixin_jars(text, mods_dir, names) if _CLIENT_CLASS.search(text) else set()
    from mod_metadata import read_mod_requirements
    plain = lambda mod_id: mod_id.replace("-", "_")
    asked, frames = False, []
    for line in text.splitlines():
        frame = re.match(r"\s*at (?:.*/)?([\w.$]+)\.([\w$<>]+)\(", line)
        if frame:
            if asked and re.match(r"(?:handler|redirect|modify\w*|wrap\w*|localvar|constant)\$", frame.group(2)):
                # code another mod put into this class: only "handler$zza000$<mod id>$name" tells whose
                parts = frame.group(2).split("$")
                culprit = {n for n in names if n.endswith(".jar") and len(parts) > 3 and not frames
                           and plain(parts[2]) in map(plain, read_mod_requirements(os.path.join(mods_dir, n))[0])}
                if culprit:
                    return culprit
                asked = False
                continue
            cls = frame.group(1).split("$$")[0]
            if asked and not cls.startswith(_NOT_A_MOD) and cls not in frames:
                frames.append(cls)
        elif not re.match(r"\s*(?:\.\.\. \d+ more|at )", line):
            asked = bool(_CLIENT_CLASS.search(line)) and "asm.mixin" not in line  # a failed mixin: the trace shows its victim
    if not frames:
        return set()
    wanted = [c.replace(".", "/") + ".class" for c in frames]
    owner = {}
    for name in names:
        try:
            with zipfile.ZipFile(os.path.join(mods_dir, name)) as z:
                inside = set(z.namelist())
                for nested in [n for n in inside if n.endswith(".jar")]:
                    with zipfile.ZipFile(io.BytesIO(z.read(nested))) as inner:
                        inside.update(inner.namelist())
        except Exception:
            continue
        for cls in wanted:
            if cls in inside:
                owner.setdefault(cls, name)
    return next(({owner[c]} for c in wanted if c in owner), set())


def _blocks_joining(jar: str) -> bool:
    """The mod opens a network channel that is not marked optional: Forge and NeoForge then refuse players when the
    server does not have the mod, even if Modrinth calls it client_only (Pretty Rain, Particular)."""
    try:
        with zipfile.ZipFile(jar) as z:
            for name in z.namelist():
                if name.endswith(".class"):
                    code = z.read(name)
                    # fml/network: Minecraft 1.13-1.16
                    if re.search(rb"net/minecraftforge/(?:fml/)?network/NetworkRegistry", code) or (
                            b"net/neoforged/neoforge/network/registration/PayloadRegistrar" in code
                            and b"\x00\x08optional" not in code):  # the call to PayloadRegistrar.optional()
                        return True
    except Exception:
        pass
    return False


# A class that exists only in the game client is missing: the mod can never run on a server. Fabric's names for the
# game's classes are numbers (class_310 is the client itself).
_CLIENT_CLASS = re.compile(r"invalid dist DEDICATED_SERVER|in environment type SERVER|(?:NoClassDefFoundError|ClassNotFoundException|ClassMetadataNotFoundException): "
                           r"(?:net[/.]minecraft[/.](?:client[/.]|class_\d)|(?:net[/.]fabricmc[/.]fabric[/.]api[/.]client|com[/.]mojang[/.]blaze3d|org[/.]lwjgl)[/.])")
_NOT_A_MOD = ("java.", "javax.", "jdk.", "sun.", "cpw.mods.", "net.minecraft.", "net.minecraftforge.", "net.neoforged.",
              "net.fabricmc.loader.", "org.spongepowered.", "com.mojang.", "org.lwjgl.")


# "Mixin [shouldersurfing.mixins.json:create.ClientMixin from mod shouldersurfing]": that mod's change to another mod
# failed. Older versions leave out "from mod", but the config file lies in the culprit's jar.
_MIXIN_OF = re.compile(r"(?:Mixin \[|Attach error for )([^\]:\s]+):[^\]\s]+(?: from mod ([\w\-]+))?")


def _mixin_jars(text: str, mods_dir: str, names) -> set[str]:
    """Jars whose mixins the text blames. The report names the mod they were applied to (Create), which is innocent."""
    from mod_metadata import read_mod_requirements
    configs, ids = (set(found) - {""} for found in zip(*_MIXIN_OF.findall(text)))
    jars = set()
    for name in names:
        path = os.path.join(mods_dir, name)
        try:
            with zipfile.ZipFile(path) as z:
                if configs & set(z.namelist()) or ids & read_mod_requirements(path)[0]:
                    jars.add(name)
        except (OSError, zipfile.BadZipFile):
            continue
    return jars


def _mixins_into(victim: str, missing: str, mods_dir: str, names) -> set[str]:
    """For a mixin failure that names nobody (Forge 1.20.1): the one jar with a mixin, not a client one, that mentions
    both a class of the victim and the missing class. Several such jars: nobody."""
    utf8 = lambda s: len(s).to_bytes(2, "big") + s.encode()  # how a class file stores a name
    found = set()
    try:
        with zipfile.ZipFile(os.path.join(mods_dir, victim)) as z:
            classes = [n[:-6] for n in z.namelist() if n.endswith(".class")]
    except (OSError, zipfile.BadZipFile):
        return found
    targets = [utf8(form) for c in classes for form in (f"L{c};", c, c.replace("/", "."))]
    wanted = missing.replace(".", "/").encode()
    for name in names:
        if not name.endswith(".jar"):
            continue
        try:
            with zipfile.ZipFile(os.path.join(mods_dir, name)) as z:
                inside = set(z.namelist())
                for config in [n for n in inside if n.endswith(".json") and "/" not in n]:
                    try:
                        data = json.loads(z.read(config))
                        mixins = [f"{data['package']}.{m}".replace(".", "/") + ".class"
                                  for m in (data.get("mixins") or []) + (data.get("server") or [])]
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue  # some other json file
                    codes = (z.read(m) for m in mixins if m in inside)
                    if any(wanted in code and any(t in code for t in targets) for code in codes):
                        found.add(name)
        except (OSError, zipfile.BadZipFile, zlib.error):
            continue
    return found if len(found) == 1 else set()


_CONTENT_ENTRY = re.compile(r"(?:data|assets)/(?!minecraft/)[^/]+/(?:recipes?|loot_tables?|blockstates)/.")


def _archive_adds_content(z: zipfile.ZipFile) -> bool:
    return any(_CONTENT_ENTRY.match(n) for n in z.namelist())


def _adds_content(jar: str) -> bool:
    """Recipes, loot tables or blocks of its own: it is no client-only mod, whatever a crash or a label says (1.12 uses
    assets/). Files under minecraft/ only change what the game already has."""
    try:
        with zipfile.ZipFile(jar) as z:
            return _archive_adds_content(z)
    except Exception:
        return True


def _declares_client_only(z: zipfile.ZipFile) -> bool:
    """The author wrote clientSideOnly in the file: Forge does not run the mod on a server even when it is there. A jar can
    hold several 1.12 mods, so all must say it. One with an API stays: other mods use its classes (Chisel: CTM)."""
    try:
        names = z.namelist()
        for toml in ("META-INF/mods.toml", "META-INF/neoforge.mods.toml"):
            if toml in names:
                return bool(re.search(rb'(?im)^\s*clientSideOnly\s*=\s*"?true', z.read(toml)))
        if "mcmod.info" not in names or any("/api/" in n for n in names):
            return False
        # shortcut: an explicit "clientSideOnly = false" reads as true; parse the annotation if such a mod turns up
        mods = [code for code in (z.read(n) for n in names if n.endswith(".class"))
                if b"Lnet/minecraftforge/fml/common/Mod;" in code]
        return bool(mods) and all(b"clientSideOnly" in code for code in mods)
    except Exception:
        return False


def client_mods_in_crash(text: str, mods_dir: str, names) -> set[str]:
    """Jars a mod loading report blames because they need classes only the game client has."""
    jars = set()
    for section in re.split(r"^-- ", text.split("-- System Details --")[0], flags=re.M):
        name = re.search(r"^\s*Mod File: (.+\.jar)\s*$", section, re.M | re.I)
        if not name or "Failure message:" not in section:
            continue
        # only the errors themselves, not the stack trace: a trace names other mods' problems too
        errors = section[name.end():].split("Stacktrace:")[0]
        if not _CLIENT_CLASS.search(errors):
            continue
        if _MIXIN_OF.search(section):
            jars |= _mixin_jars(section, mods_dir, names)
            continue
        jar = re.split(r"[/\\]", name.group(1))[-1]
        if "org.spongepowered.asm.mixin" in errors:  # another mod's change to this one failed
            missing = re.search(r"(?:NotFoundException|NoClassDefFoundError): ([\w/.$]+)", errors)
            jars |= _mixins_into(jar, missing.group(1), mods_dir, names) if missing else set()
        else:
            jars.add(jar)
    return jars


def failed_mods_in_table(report: str) -> set[str]:
    """Forge up to 1.12 lists every mod with its states, E for the ones that failed: "UE craftpresence{..} [..] (x.jar)"
    or "| UE | craftpresence | .. | x.jar |". Read only when a client class was missing; the trace often names no mod."""
    head = report.split("-- System Details --")[0]
    if not _CLIENT_CLASS.search(head):
        return set()
    return {m.group(1).strip() for m in re.finditer(r"^[ \t|]*[ULCHIJAD]+E[ \t|].*?[(|]([^|\n]*?\.jar)(?:\)|[ \t]*\|)", report, re.M)}


def find_client_only_mods(mods_dir: str, names, transport=None, known=()) -> set[str]:
    """Entries of mods_dir that must not run on a server: known client mods by name, archives that are
    not mods at all (shader/resource packs) or are Fabric client mods, and mods that Modrinth, the file itself or
    our researched list calls client-only.
    Any of these makes a dedicated server fail to start or spam errors. Network failures only skip the
    Modrinth step, never block the copy; `known`, the names found last time, then stands in for its answer."""
    from mod_manager import archive_content_kind
    from mod_metadata import JAR_FACTS, read_mod_requirements
    from client_mod_names import is_listed_client_mod
    bad, fabric_client, jars, hashes = set(), set(), {}, {}
    content, declared_client = set(), set()

    def read_requirements(name):
        return read_mod_requirements(os.path.join(mods_dir, name))

    def sha512(path):
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha512").hexdigest()

    def look_inside(path):
        with zipfile.ZipFile(path) as z:
            kind = archive_content_kind(z)
            is_mod = kind == "mod" and path.lower().endswith(".jar")
            content = is_mod and _archive_adds_content(z)
            return kind, content, is_mod and not content and _declares_client_only(z)

    hasher = ThreadPoolExecutor(2)  # hashes while this thread reads the jars
    for name in names:
        path = os.path.join(mods_dir, name)
        if ServerInstance.is_client_only_mod(name):
            bad.add(name)
        elif os.path.isfile(path) and name.lower().endswith((".jar", ".zip")):
            try:
                kind, adds_content, says_client = JAR_FACTS.get("server", path, look_inside)
                if kind == "mod" and name.lower().endswith(".jar"):
                    jars[name] = path
                    hashes[name] = hasher.submit(JAR_FACTS.get, "sha512", path, sha512)
                    if adds_content:
                        content.add(name)
                    elif says_client:
                        declared_client.add(name)
            except (OSError, zipfile.BadZipFile, zlib.error):
                kind = "unknown"
            if kind == "client_mod":
                fabric_client.add(name)
            elif kind != "mod":
                bad.add(name)
    hasher.shutdown(wait=False)
    if not jars:
        return bad | fabric_client
    try:
        if transport is None:
            from mod_manager import ModrinthAPI
            transport = ModrinthAPI
        by_hash = {h.result(): name for name, h in hashes.items()}
        versions = transport.get_versions_by_hashes(list(by_hash), algorithm="sha512") or {}
    except Exception:
        versions = {}
        bad |= set(known) & set(jars)
    owner, client_label, server_side = {}, set(), set()
    for h, v in versions.items():
        if h not in by_hash or not isinstance(v, dict):
            continue
        # The file's own label decides: a project lists the labels of all its versions, old ones included.
        # Exact "client_only": "client_only_server_optional" mods (e.g. Xaero's maps) are fine on a server.
        side = v.get("environment") or "unknown"
        if side == "client_only":
            client_label.add(by_hash[h])
        elif side == "unknown":
            owner[v.get("project_id")] = by_hash[h]
        elif not side.startswith("client_only"):
            server_side.add(by_hash[h])
    try:
        for p in transport.get_projects(sorted(k for k in owner if k)) or []:
            if isinstance(p, dict) and p.get("id") in owner and "client_only" in (p.get("environment") or []):
                client_label.add(owner[p["id"]])
    except Exception:
        bad |= set(known) & set(jars)
    client_label |= declared_client | {n for n in jars if n not in server_side and is_listed_client_mod(n)}
    # Labels are typed by people. What is inside the file wins: items, or a network channel the players need.
    client_label = {n for n in client_label - content if not _blocks_joining(jars[n])}
    # Fabric itself switches off its client mods on a server, but a mod that requires one (Chipped: CTM) needs the file there.
    client_label |= fabric_client
    bad |= client_label - _needed_by((server_side | content) - bad, client_label, read_requirements)
    bad |= _dependents_of(mods_dir, names, bad, read=read_requirements)
    JAR_FACTS.save()
    return bad


def _needed_by(keepers, candidates, read) -> set[str]:
    """Candidates that a mod which must run on the server requires (Curious Lanterns needs Radiant Gear)."""
    if not candidates:
        return set()
    info, needed, queue = {n: read(n) for n in candidates}, set(), list(keepers)
    while queue:
        name = queue.pop()
        requires = (info.get(name) or read(name))[1]
        new = {n for n in candidates if n not in needed and info[n][0] & requires}
        needed |= new
        queue += new
    return needed


def _dependents_of(mods_dir: str, names, removed: set, *, read=None) -> set[str]:
    """Kept mods that require a removed one (Cull Less Leaves needs Sodium): the server refuses to start with them."""
    if not removed:
        return set()
    if read is None:
        from mod_metadata import read_mod_requirements
        def read(name):
            return read_mod_requirements(os.path.join(mods_dir, name))
    info = {n: read(n) for n in names if n.lower().endswith(".jar")}
    removed, extra = set(removed), set()
    while True:
        gone = set().union(*(info[n][0] for n in removed if n in info))
        kept_ids = set().union(*(i[0] for n, i in info.items() if n not in removed))
        new = {n for n, i in info.items() if n not in removed and (i[1] & gone) - kept_ids}
        if not new:
            return extra
        removed |= new
        extra |= new


@dataclass
class ServerProperties:
    max_players: int = 20
    view_distance: int = 10
    difficulty: str = "easy"
    level_seed: str = ""
    level_name: str = "world"
    gamemode: str = "survival"
    motd: str = "A Minecraft Server"
    spawn_protection: int = 16
    simulation_distance: int = 10
    online_mode: bool = True
    pvp: bool = True
    server_port: str = "25565"


@dataclass(frozen=True)
class SyncDiff:
    added: int = 0
    removed: int = 0
    failed: tuple[str, ...] = ()  # could not be copied: starting without them would delete their blocks from the world
    kept: tuple[str, ...] = ()  # switched off in the profile, but the world uses them


@dataclass(frozen=True)
class PlayerStatus:
    name: str
    online: bool
    op: bool


class ServerInstance:
    """
    Deep module representing a local Minecraft server directory (`servers/<name>/`).
    Encapsulates eula.txt consent, server.properties bootstrapping, round-trip ServerProperties
    parsing/saving, client-to-server mod blacklist synchronization, and usercache/ops inspection.
    """

    def __init__(self, server_dir: str | Path):
        self.server_dir = str(server_dir) if server_dir else ""

    @staticmethod
    def is_client_only_mod(filename: str) -> bool:
        for kw in CLIENT_MODS_BLACKLIST:
            if re.search(rf"(^|[-_ \.])({re.escape(kw)})([-_ \.]|$)", filename, re.IGNORECASE):
                return True
        return False

    def initialize_directory(self) -> None:
        if not self.server_dir:
            return
        os.makedirs(self.server_dir, exist_ok=True)
        with open(os.path.join(self.server_dir, "server.properties"), "w", encoding="utf-8") as f:
            f.write(DEFAULT_SERVER_PROPERTIES)

    DEFAULT_RAM_GB = 4

    def _read_vega_settings(self) -> dict:
        try:
            with open(os.path.join(self.server_dir, "vega_server.json"), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_vega_setting(self, key: str, value) -> None:
        path = os.path.join(self.server_dir, "vega_server.json")
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({**self._read_vega_settings(), key: value}, f)
        replace_file(path + ".tmp", path)

    def read_ram_gb(self) -> int:
        try:
            return int(self._read_vega_settings()["ram_gb"])
        except (ValueError, KeyError, TypeError):
            return self.DEFAULT_RAM_GB

    def write_ram_gb(self, ram_gb: int) -> None:
        self._write_vega_setting("ram_gb", ram_gb)

    def read_profile_id(self) -> str:
        return str(self._read_vega_settings().get("profile_id") or "")

    def write_profile_id(self, profile_id: str) -> None:
        self._write_vega_setting("profile_id", profile_id)

    @property
    def icon_path(self) -> str:
        return os.path.join(self.server_dir, "server-icon.png")

    def write_icon(self, image_path: str) -> bool:
        """Save any picture as the 64x64 PNG the game asks for, cropped to a square. False when it is not a picture."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImageReader
        reader = QImageReader(image_path)
        reader.setDecideFormatFromContent(True)
        reader.setAutoTransform(True)  # phone photos carry their rotation separately
        image = reader.read()
        if image.isNull():
            return False
        pixel_art = max(image.width(), image.height()) <= 64
        image = image.scaled(64, 64, Qt.KeepAspectRatioByExpanding, Qt.FastTransformation if pixel_art else Qt.SmoothTransformation)
        image = image.copy((image.width() - 64) // 2, (image.height() - 64) // 2, 64, 64)
        tmp = self.icon_path + ".tmp"
        if not image.save(tmp, "PNG"):
            raise OSError(f"Could not write {self.icon_path}")
        os.replace(tmp, self.icon_path)
        return True

    def has_launch_artifact(self) -> bool:
        if not self.server_dir or not os.path.exists(self.server_dir):
            return False
        jar_path = os.path.join(self.server_dir, "server.jar")
        bat_path = os.path.join(self.server_dir, "run.bat")
        return os.path.exists(jar_path) or os.path.exists(bat_path)

    def eula_accepted(self) -> bool:
        try:
            with open(os.path.join(self.server_dir, "eula.txt"), encoding="utf-8", errors="replace") as f:
                return bool(re.search(r"^\s*eula\s*=\s*true\s*$", f.read(), re.IGNORECASE | re.MULTILINE))
        except OSError:
            return False

    def accept_eula(self) -> None:
        """Only after the user agreed to Mojang's terms."""
        with open(os.path.join(self.server_dir, "eula.txt"), "w", encoding="utf-8") as f:
            f.write("eula=true\n")

    def ensure_boot_ready(self) -> None:
        if not self.server_dir:
            return
        os.makedirs(self.server_dir, exist_ok=True)
        props_path = os.path.join(self.server_dir, "server.properties")
        needs_props = False
        if not os.path.exists(props_path) or os.path.getsize(props_path) == 0:
            needs_props = True
        else:
            try:
                with open(props_path, "r", encoding="utf-8") as f:
                    non_comment_lines = [
                        line.strip() for line in f if line.strip() and not line.strip().startswith("#")
                    ]
                if not non_comment_lines:
                    needs_props = True
            except Exception:
                pass
        if needs_props:
            with open(props_path, "w", encoding="utf-8") as f:
                f.write(DEFAULT_SERVER_PROPERTIES)
        self._number_old_properties()

    def _number_old_properties(self) -> None:
        """Before 1.14 the server knows only numbers here: "hard" became easy and "creative" survival (seen on 1.12.2)."""
        from mod_compat import compare_versions
        from runtime_provisioner import RuntimeProvisioner
        mc_version = RuntimeProvisioner.detect_server_runtime(self.server_dir).mc_version
        if not mc_version or compare_versions(mc_version, "1.14") >= 0:
            return
        props = self.read_properties()
        numbers = {}
        for key, value, names in (("difficulty", props.difficulty, _DIFFICULTIES), ("gamemode", props.gamemode, _GAMEMODES)):
            number = next((n for n, name in names.items() if name == value), None)
            if number is not None:
                numbers[key] = number
        try:
            self._update_property_file(numbers)
        except UnicodeError:
            pass  # a file in another encoding: read_properties could not read it either

    def import_from_client_profile(self, client_dir: str | Path, profile_id: str = "") -> None:
        c_dir = str(client_dir)
        self.initialize_directory()
        self._write_names("vega_synced_dirs.json", [])  # cut short (launcher closed), the next start copies what is missing
        if profile_id:  # the server may get any name, and the profile another one later
            self.write_profile_id(profile_id)

        mods_dir = os.path.join(c_dir, "mods")
        target_mods = os.path.join(self.server_dir, "mods")
        if os.path.exists(mods_dir):
            skip = self._client_only_mods(mods_dir, os.listdir(mods_dir))

            def _ignore_client_mods(dir_path, filenames):
                if os.path.normcase(dir_path) != os.path.normcase(long_path(mods_dir)):
                    return []
                return [f for f in filenames if f in skip]

            _copy_tree(mods_dir, target_mods, ignore=_ignore_client_mods)
        else:
            os.makedirs(target_mods, exist_ok=True)

        os.makedirs(os.path.join(self.server_dir, "config"), exist_ok=True)
        names = pack_dirs(c_dir)
        for name in names:
            _copy_tree(os.path.join(c_dir, name), os.path.join(self.server_dir, name))
        self._write_names("vega_synced_dirs.json", names)

        if self.count_content_and_backups()[0]:  # flying mod items get players kicked otherwise; most packs' own servers allow it
            self._update_property_file({"allow-flight": "true"})
        from mod_manager import SERVER_ONLY_DIR
        extra = os.path.join(c_dir, SERVER_ONLY_DIR)
        if os.path.isdir(extra):  # never eula.txt: only the user can accept it
            _copy_tree(extra, self.server_dir, ignore=shutil.ignore_patterns("eula.txt", "vega_*.json"))
        from launch_pipeline import recommended_ram_mb
        self.write_ram_gb(max(self.DEFAULT_RAM_GB, recommended_ram_mb(self.server_dir) // 1024))
        self._write_synced_mods(f for f in self._profile_mods(c_dir) if os.path.isfile(os.path.join(target_mods, f)))

    @staticmethod
    def _profile_mods(client_dir: str) -> dict[str, str]:
        """{name: path} of what a server of this profile can get: its mods/ and the pack's server-only mods."""
        from mod_manager import SERVER_ONLY_DIR
        found = {}
        for folder in (os.path.join(client_dir, SERVER_ONLY_DIR, "mods"), os.path.join(client_dir, "mods")):
            if os.path.isdir(folder):
                found.update((n, os.path.join(folder, n)) for n in os.listdir(folder))
        return found

    def _client_only_mods(self, mods_dir: str, names) -> set[str]:
        """find_client_only_mods for the profile's mods. Remembers the answer: without internet, a mod left out before
        would otherwise come back and could crash the server."""
        file_name = "vega_client_mods.json"
        try:
            with open(os.path.join(self.server_dir, file_name), encoding="utf-8") as f:
                known = set(json.load(f))
        except (OSError, ValueError, TypeError):
            known = set()
        found = find_client_only_mods(mods_dir, names, known=known)
        from mod_manager import content_kind
        # a damaged jar is left out too, but once it is repaired it must not count as client-only
        self._write_names(file_name, {n for n in found if content_kind(os.path.join(mods_dir, n)) != "unknown"})
        return found

    @staticmethod
    def _pack_update_running(client_dir: str | Path) -> bool:
        backup = os.path.join(str(client_dir), "mods.old_bak")
        return os.path.exists(backup) and not os.path.exists(backup + ".done")

    def synced_dirs(self) -> set[str]:
        """Pack folders this server already got from its profile."""
        try:
            with open(os.path.join(self.server_dir, "vega_synced_dirs.json"), encoding="utf-8") as f:
                return set(json.load(f))
        except (OSError, ValueError, TypeError):
            return {"config", "kubejs", "defaultconfigs", "scripts", "resources", "structures"}

    def add_missing_pack_dirs(self, client_dir: str | Path) -> list[str]:
        """Give an older server the pack folders it never got (3.2.0 copied six known names only), each folder once.
        Files the server already has stay as they are."""
        if not os.path.isdir(client_dir) or self._pack_update_running(client_dir):
            return []
        done = self.synced_dirs()
        new = [n for n in pack_dirs(str(client_dir)) if n not in done]

        def _copy_if_absent(src, dst):
            if not os.path.exists(dst):
                shutil.copy2(src, dst)

        for name in new:
            _copy_tree(os.path.join(str(client_dir), name), os.path.join(self.server_dir, name), copy_function=_copy_if_absent)
        if new:
            self._write_names("vega_synced_dirs.json", done | set(new))
        return new

    def _played_world_data(self) -> Optional[bytes]:
        """level.dat, which names the world's mods; None while nobody has played there (the first start writes it even
        when it fails)."""
        world = os.path.join(self.server_dir, self.read_properties().level_name or "world")
        players = (os.path.join(world, *p) for p in (("playerdata",), ("players",), ("players", "data")))
        if not os.path.exists(os.path.join(world, "level.dat")) or not any(os.path.isdir(p) and os.listdir(p) for p in players):
            return None
        with gzip.open(os.path.join(world, "level.dat")) as f:
            return f.read()

    def _must_stay(self, name: str, world: Optional[bytes]) -> bool:
        """This server mod adds items, or the played world (see _played_world_data) names it."""
        from mod_metadata import read_mod_requirements
        path = os.path.join(self.server_dir, "mods", name)
        ids = read_mod_requirements(path)[0]
        return _adds_content(path) or (world is not None and (not ids or any(i.encode() in world for i in ids)))

    def _still_used_in_world(self, names: set[str]) -> set[str]:
        """Those of these server mods that a played world needs, with the libraries they require."""
        try:
            world = self._played_world_data() if names else None
        except (OSError, EOFError, zlib.error):  # a damaged level.dat; Minecraft starts from its older copy
            return names
        if world is None:
            return set()
        s_mods = os.path.join(self.server_dir, "mods")
        return {n for n in names if any(self._must_stay(m, world) for m in {n} | _dependents_of(s_mods, names, {n}))}

    def set_aside_client_mods(self, crash_text: str, console: str = "") -> tuple[list[str], list[str]]:
        """Move the client-only mods a failed start blames, and mods that need them, out of mods/. Returns (moved, kept):
        a mod that adds items or that a played world uses stays, because opening the world without it deletes its blocks."""
        s_mods = os.path.join(self.server_dir, "mods")
        names = os.listdir(s_mods) if os.path.isdir(s_mods) else []
        blamed = (client_mods_in_crash(crash_text, s_mods, names) or client_mod_in_trace(crash_text, s_mods, names)
                  or client_mod_in_trace(console, s_mods, names) or failed_mods_in_table(crash_text)) & set(names)
        if not blamed:
            return [], []
        world = self._played_world_data()

        moved, kept = set(), set()
        for name in blamed:
            group = {name} | _dependents_of(s_mods, names, {name})
            if any(self._must_stay(n, world) for n in group):
                kept.add(name)
            else:
                moved |= group
        target = os.path.join(self.server_dir, CLIENT_MODS_DIR)
        os.makedirs(target, exist_ok=True)
        done = []
        try:
            for name in moved:
                os.replace(os.path.join(s_mods, name), os.path.join(target, name))
                done.append(name)
        except OSError:  # one is locked: all of them wait for the next start, or some would be gone without a word
            for name in done:
                os.replace(os.path.join(target, name), os.path.join(s_mods, name))
            raise
        return sorted(moved), sorted(kept)

    def _write_synced_mods(self, names) -> None:
        self._write_names("vega_synced_mods.json", names)

    def _write_names(self, file_name: str, names) -> None:
        path = os.path.join(self.server_dir, file_name)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(sorted(names), f)
        replace_file(path + ".tmp", path)

    def sync_mods_from_client(self, client_dir: str | Path) -> SyncDiff:
        c_mods = os.path.join(str(client_dir), "mods")
        s_mods = os.path.join(self.server_dir, "mods")
        if not os.path.exists(c_mods) or self._pack_update_running(client_dir):
            return SyncDiff(0, 0)  # an updating mods/ is incomplete, and a world loses missing mods' blocks

        mods_folder_lost = not os.path.isdir(s_mods)
        os.makedirs(s_mods, exist_ok=True)
        sources = self._profile_mods(str(client_dir))
        client_mods, own_mods = set(sources), set(os.listdir(c_mods))
        server_mods = set(os.listdir(s_mods))
        added = 0
        removed = 0
        failed = []
        client_skip = self._client_only_mods(c_mods, own_mods)
        # same-named files were just checked on the client side; only the server's own extras need a look
        server_bad = (client_skip & server_mods) | find_client_only_mods(s_mods, server_mods - client_mods)
        from mod_manager import content_kind
        # Damaged or locked in the profile: the server's own good copy stays, or the world loses the mod's blocks
        unreadable = {f for f in client_skip & server_mods
                      if content_kind(sources[f]) == "unknown" != content_kind(os.path.join(s_mods, f))}
        server_bad -= unreadable

        for f_name in server_mods:
            if f_name in server_bad:
                if "playit" in f_name.lower():
                    continue
                try:
                    s_path = os.path.join(s_mods, f_name)
                    if f_name not in client_mods:  # the only copy there is: set aside, never deleted
                        aside = os.path.join(self.server_dir, CLIENT_MODS_DIR)
                        os.makedirs(aside, exist_ok=True)
                        os.replace(s_path, os.path.join(aside, f_name))
                    elif os.path.isdir(s_path):
                        shutil.rmtree(s_path)
                    else:
                        os.remove(s_path)
                    removed += 1
                except Exception:
                    pass

        # Remove what an earlier sync brought and the client no longer has; a mod only the server has was never listed.
        synced_file = os.path.join(self.server_dir, "vega_synced_mods.json")
        try:
            with open(synced_file, encoding="utf-8") as f:
                synced = set(json.load(f))
        except (OSError, ValueError, TypeError):
            synced = set()
        # Copied before, gone from the server but still in the client: the user removed or replaced it here, so it stays out.
        # shortcut: remembered by file name, so a client update of that mod brings it back; compare mod ids if that annoys
        removed_here = set() if mods_folder_lost else (synced & client_mods) - server_mods
        still_there, kept = unreadable, set()
        if own_mods:
            from mod_metadata import mod_keys
            gone = {f: mod_keys(os.path.join(s_mods, f)) for f in (synced & server_mods) - client_mods - server_bad}
            off = {f: mod_keys(sources[f]) for f in client_mods if f.lower().endswith(".jar.disabled")}  # perhaps updated since
            kept = self._still_used_in_world({f for f in gone if any(gone[f] & keys for keys in off.values())})
            if kept:
                from mod_metadata import read_mod_id
                active = {read_mod_id(sources[f]) for f in client_mods if f.lower().endswith(".jar")} - {None, ""}
                kept = {f for f in kept if read_mod_id(os.path.join(s_mods, f)) not in active}  # not an old version of an updated mod
            still_there |= kept
            client_skip = client_skip | {f for f in off if any(off[f] & gone[k] for k in kept)}
            for f_name in gone.keys() - kept:
                try:
                    os.remove(os.path.join(s_mods, f_name))
                    removed += 1
                except OSError:
                    still_there.add(f_name)  # locked: try again next time
            # Also drop older versions of mods now coming from the client (e.g. servers created before vega_synced_mods.json).
            extra_server = [
                f for f in (server_mods - client_mods - server_bad - synced)
                if f.lower().endswith(".jar") and "playit" not in f.lower()
            ]
            if extra_server:
                from mod_metadata import read_mod_id
                extra_ids = {f: mid for f in extra_server if (mid := read_mod_id(os.path.join(s_mods, f)))}
                if extra_ids:
                    wanted = set(extra_ids.values())
                    active_ids = set()
                    for f in (client_mods - client_skip - removed_here):
                        if not f.lower().endswith(".jar"):
                            continue
                        mid = read_mod_id(sources[f])
                        if mid in wanted:
                            active_ids.add(mid)
                            if len(active_ids) == len(wanted):
                                break
                    for f_name, mid in extra_ids.items():
                        if mid in active_ids:
                            try:
                                os.remove(os.path.join(s_mods, f_name))
                                removed += 1
                            except OSError:
                                pass
        else:
            still_there = synced & server_mods  # an emptied client folder is more likely a broken profile

        for f_name in client_mods:
            if f_name in client_skip or f_name in removed_here:
                continue
            c_path = sources[f_name]
            s_path = os.path.join(s_mods, f_name)
            if os.path.isfile(c_path):
                try:
                    # cmp: same size and time (copy2 keeps the time) is enough, otherwise it compares the bytes
                    if not os.path.exists(s_path) or not filecmp.cmp(c_path, s_path):
                        shutil.copy2(c_path, s_path)
                        added += 1
                except Exception:
                    failed.append(f_name)
            elif os.path.isdir(c_path) and not os.path.exists(s_path):
                try:
                    _copy_tree(c_path, s_path)
                    added += 1
                except Exception:
                    shutil.rmtree(long_path(s_path), ignore_errors=True)  # a half copy would look finished next time
                    failed.append(f_name)

        now_synced = still_there | removed_here | {
            f for f in client_mods - client_skip if os.path.isfile(os.path.join(s_mods, f))
        }
        self._write_synced_mods(now_synced)
        return SyncDiff(added=added, removed=removed, failed=tuple(sorted(failed)), kept=tuple(sorted(kept)))

    def is_world_locked(self) -> bool:
        from backup_manager import is_world_dir_locked
        return is_world_dir_locked(os.path.join(self.server_dir, self.read_properties().level_name or "world"))

    def read_properties(self) -> ServerProperties:
        props = ServerProperties()
        if not self.server_dir:
            return props
        props_file = os.path.join(self.server_dir, "server.properties")
        if not os.path.exists(props_file):
            return props

        try:
            lines = read_property_lines(self.server_dir)
        except OSError:
            return props

        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, val = stripped.split("=", 1)
            key = key.strip()
            val = val.strip()
            if key == "max-players":
                try:
                    props.max_players = int(val)
                except Exception:
                    pass
            elif key == "view-distance":
                try:
                    props.view_distance = int(val)
                except Exception:
                    pass
            elif key == "difficulty" and val:
                props.difficulty = _DIFFICULTIES.get(val, val.lower())
            elif key == "online-mode":
                props.online_mode = val.lower() != "false"
            elif key == "pvp":
                props.pvp = val.lower() == "true"
            elif key == "level-seed":
                props.level_seed = unescape_property(val)
            elif key == "level-name":
                props.level_name = unescape_property(val)
            elif key == "gamemode" and val:
                props.gamemode = _GAMEMODES.get(val, val.lower())
            elif key == "motd":
                props.motd = unescape_property(val)
            elif key == "spawn-protection":
                try:
                    props.spawn_protection = int(val)
                except Exception:
                    pass
            elif key == "simulation-distance":
                try:
                    props.simulation_distance = int(val)
                except Exception:
                    pass
            elif key == "server-port" and val:
                props.server_port = val

        return props

    def write_properties(self, props: ServerProperties) -> None:
        lvl = (props.level_name or "").strip() or "world"
        seed = (props.level_seed or "").strip()
        online_str = "true" if props.online_mode else "false"
        pvp_str = "true" if props.pvp else "false"

        key_map = {
            "server-port": str(props.server_port),
            "max-players": str(props.max_players),
            "view-distance": str(props.view_distance),
            "difficulty": str(props.difficulty),
            "online-mode": online_str,
            "pvp": pvp_str,
            "level-seed": escape_property(seed),
            "level-name": escape_property(lvl),
            "gamemode": str(props.gamemode),
            "motd": escape_property(str(props.motd)),
            "spawn-protection": str(props.spawn_protection),
            "simulation-distance": str(props.simulation_distance),
        }

        self._update_property_file(key_map)

    def _update_property_file(self, key_map: dict[str, str]) -> None:
        """Change these keys in server.properties and keep every other line."""
        if not self.server_dir:
            return
        os.makedirs(self.server_dir, exist_ok=True)
        props_file = os.path.join(self.server_dir, "server.properties")
        if os.path.exists(props_file):
            lines = read_property_lines(self.server_dir)
        else:
            lines = []

        updated_lines: list[str] = []
        handled_keys: set[str] = set()

        for line in lines:
            stripped = line.strip()
            if stripped.startswith("#") or not stripped or "=" not in stripped:
                updated_lines.append(line)
                continue
            key, _ = stripped.split("=", 1)
            key = key.strip()
            if key in key_map:
                updated_lines.append(f"{key}={key_map[key]}\n")
                handled_keys.add(key)
            else:
                updated_lines.append(line)

        if updated_lines and not updated_lines[-1].endswith("\n"):
            updated_lines[-1] += "\n"

        for k, v in key_map.items():
            if k not in handled_keys:
                updated_lines.append(f"{k}={v}\n")

        # A full disk or a crash halfway must not leave an empty server.properties
        tmp_path = f"{props_file}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.writelines(updated_lines)
        replace_file(tmp_path, props_file)

    def is_whitelist_on(self) -> bool:
        try:
            return any(re.match(r"\s*white-list\s*=\s*true\s*$", line, re.IGNORECASE)
                       for line in read_property_lines(self.server_dir))
        except OSError:
            return False

    def set_whitelist_on(self, on: bool) -> None:
        self._update_property_file({"white-list": "true" if on else "false"})

    def read_whitelist(self) -> list[dict]:
        """Raises on a broken file: saving over it would lose the players in it."""
        path = os.path.join(self.server_dir, "whitelist.json")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            entries = json.load(f)
        if not isinstance(entries, list):
            raise ValueError("whitelist.json")
        return [e for e in entries if isinstance(e, dict) and e.get("name")]

    def change_whitelist(self, add: str = "", remove: str = "") -> None:
        """
        `add` is only for servers with online-mode off. There "whitelist add" stores the id of the paid account with
        that name (seen on 1.12.2), so the player who joins with the offline id is turned away.
        """
        entries = [e for e in self.read_whitelist() if e["name"].lower() not in (add.lower(), remove.lower())]
        if add:
            entries.append({"uuid": offline_player_id(add), "name": add})
        path = os.path.join(self.server_dir, "whitelist.json")
        with open(f"{path}.tmp", "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=2)
        replace_file(f"{path}.tmp", path)

    def list_known_players(self) -> set[str]:
        known: set[str] = set()
        if not self.server_dir:
            return known
        usercache_path = os.path.join(self.server_dir, "usercache.json")
        if os.path.exists(usercache_path):
            try:
                with open(usercache_path, "r", encoding="utf-8") as f:
                    cache = json.load(f)
                if isinstance(cache, list):
                    for entry in cache:
                        if isinstance(entry, dict):
                            name = entry.get("name")
                            if name:
                                known.add(str(name))
            except Exception:
                pass
        return known

    def has_paid_account_id(self, file_name: str, player_name: str) -> bool:
        """
        With online-mode off, 1.12.2 saves a player it has not seen for a month under the id of the paid account with
        that name, so their "ban" or "op" in ops.json / banned-players.json does nothing.
        """
        if self.read_properties().online_mode:
            return False
        try:
            with open(os.path.join(self.server_dir, file_name), encoding="utf-8") as f:
                return any(str(e.get("name", "")).lower() == player_name.lower() and e.get("uuid") != offline_player_id(e["name"])
                           for e in json.load(f) if isinstance(e, dict))
        except (OSError, ValueError, TypeError):
            return False

    def has_log4j_hole(self) -> bool:
        """
        Minecraft before 1.18.1 on a Forge without its own patched Log4j or on an old Fabric Loader: a chat line or
        player name can run code on this computer (CVE-2021-44228). Purpur patches its old versions itself.
        """
        from mod_compat import FABRIC_LOG4J_SAFE, LOG4J_SAFE, compare_versions
        from runtime_provisioner import RuntimeProvisioner
        spec = RuntimeProvisioner.detect_server_runtime(self.server_dir)
        if spec.loader not in ("forge", "fabric") or not spec.mc_version or compare_versions(spec.mc_version, "1.18.1") >= 0:
            return False
        if spec.loader == "fabric":
            build = RuntimeProvisioner._fabric_loader_inside_server_jar(os.path.join(self.server_dir, "server.jar"))
            return not build or compare_versions(build, FABRIC_LOG4J_SAFE) < 0
        started = self._started_log4j()
        core = Path(self.server_dir, "libraries", "org", "apache", "logging", "log4j", "log4j-core")
        versions = [started] if started else [d.name for d in core.iterdir() if d.is_dir()] if core.is_dir() else []
        return not any(compare_versions(v, LOG4J_SAFE) >= 0 for v in versions)

    def _started_log4j(self) -> Optional[str]:
        """Version of Log4j the server really starts with, from the argument file run.bat names or else server.jar;
        libraries/ can still hold a newer one of an engine used before. None when neither names it."""
        from mod_compat import LOG4J_JAR
        run_bat = Path(self.server_dir, "run.bat")
        try:
            if run_bat.exists():
                args = re.search(r"@(libraries\S+win_args\.txt)", run_bat.read_text(encoding="utf-8", errors="replace"))
                text = Path(self.server_dir, args.group(1)).read_text(encoding="utf-8", errors="replace") if args else ""
            else:
                with zipfile.ZipFile(os.path.join(self.server_dir, "server.jar")) as z:
                    text = re.sub(r"\r?\n ", "", z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace"))  # wrapped lines
        except (OSError, zipfile.BadZipFile, KeyError):
            return None
        core = LOG4J_JAR.search(text)
        return core.group(1) if core else None

    def is_player_op(self, player_name: str) -> bool:
        return bool(player_name) and player_name.lower() in self._op_names()

    def _op_names(self) -> set[str]:
        """Lower-case names in ops.json; empty if there is none or it cannot be read."""
        if not self.server_dir:
            return set()
        try:
            with open(os.path.join(self.server_dir, "ops.json"), "r", encoding="utf-8") as f:
                ops = json.load(f)
        except (OSError, ValueError):
            return set()
        return {str(op.get("name", "")).lower() for op in ops if isinstance(op, dict)} if isinstance(ops, list) else set()

    def get_player_statuses(self, online_players: Optional[set[str]] = None) -> list[PlayerStatus]:
        online_set = set(online_players or ())
        known = self.list_known_players()
        all_names = set(online_set) | known
        ops = self._op_names()

        statuses = []
        for name in sorted(all_names, key=lambda n: (n not in online_set, n.lower())):
            is_online = name in online_set
            statuses.append(PlayerStatus(name=name, online=is_online, op=name.lower() in ops))
        return statuses

    def count_content_and_backups(self) -> tuple[int, int]:
        if not self.server_dir or not os.path.exists(self.server_dir):
            return 0, 0
        mod_cnt = 0
        for sub in ("mods", "plugins"):
            mdir = os.path.join(self.server_dir, sub)
            if os.path.exists(mdir):
                try:
                    mod_cnt += sum(1 for f in os.listdir(mdir) if f.lower().endswith(".jar"))
                except Exception:
                    pass
        bkp_cnt = 0
        bdir = os.path.join(self.server_dir, "backups")
        if os.path.exists(bdir):
            try:
                bkp_cnt = sum(1 for f in os.listdir(bdir) if f.lower().endswith(".zip"))
            except Exception:
                pass
        return mod_cnt, bkp_cnt
