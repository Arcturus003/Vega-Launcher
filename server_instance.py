from __future__ import annotations

import filecmp
import hashlib
import html
import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Optional

from profile_store import replace_file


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
    """The id a server with online-mode off gives this name."""
    return str(uuid.UUID(bytes=hashlib.md5(f"OfflinePlayer:{name}".encode()).digest(), version=3))


CLIENT_MODS_BLACKLIST = (
    "sodium",
    "embeddium",
    "rubidium",
    "iris",
    "oculus",
    "colorwheel",  # Flywheel+Oculus shader addon; hard-requires oculus, so the server crashes without it
    "optifine",
    "immediatelyfast",
    "xaero",
    "blur",
    "dynamiclights",
    "badoptimizations",
    "crashassistant",
    "memorysweep",  # declares both sides but keeps loading client classes on a server (log spam every second)
)


# Folders besides mods/ that change how a modpack plays: KubeJS keeps recipes and whole items in kubejs/, 1.12 packs
# in scripts/ (CraftTweaker), resources/ (ContentTweaker) and structures/ (Recurrent Complex).
PACK_DIRS = ("config", "kubejs", "defaultconfigs", "scripts", "resources", "structures")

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


def find_client_only_mods(mods_dir: str, names, transport=None) -> set[str]:
    """Entries of mods_dir that must not run on a server: known client mods by name, archives that are
    not mods at all (shader/resource packs) or are Fabric client mods, and mods Modrinth marks client_only.
    Any of these makes a dedicated server fail to start or spam errors. Network failures only skip the
    Modrinth step, never block the copy."""
    from mod_manager import content_kind
    bad, jars = set(), {}
    for name in names:
        path = os.path.join(mods_dir, name)
        if ServerInstance.is_client_only_mod(name):
            bad.add(name)
        elif os.path.isfile(path) and name.lower().endswith((".jar", ".zip")):
            if content_kind(path) != "mod":
                bad.add(name)
            elif name.lower().endswith(".jar"):
                jars[name] = path
    if not jars:
        return bad
    try:
        import hashlib
        if transport is None:
            from mod_manager import ModrinthAPI
            transport = ModrinthAPI
        by_hash = {}
        for name, path in jars.items():
            h = hashlib.sha512()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            by_hash[h.hexdigest()] = name
        versions = transport.get_versions_by_hashes(list(by_hash), algorithm="sha512") or {}
        owner = {v.get("project_id"): by_hash[h] for h, v in versions.items() if h in by_hash and isinstance(v, dict)}
        for p in transport.get_projects(sorted(k for k in owner if k)) or []:
            # exact "client_only": "client_only_server_optional" mods (e.g. Xaero's maps) are fine on a server
            if isinstance(p, dict) and "client_only" in (p.get("environment") or []):
                bad.add(owner.get(p.get("id")))
    except Exception:
        pass
    bad.discard(None)
    return bad | _dependents_of(mods_dir, names, bad)


def _dependents_of(mods_dir: str, names, removed: set) -> set[str]:
    """Kept mods that require a removed one (Cull Less Leaves needs Sodium): the server refuses to start with them."""
    from mod_metadata import read_mod_requirements
    info = {n: read_mod_requirements(os.path.join(mods_dir, n)) for n in names if n.lower().endswith(".jar")}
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

    def import_from_client_profile(self, client_dir: str | Path) -> None:
        c_dir = str(client_dir)
        self.initialize_directory()

        mods_dir = os.path.join(c_dir, "mods")
        target_mods = os.path.join(self.server_dir, "mods")
        if os.path.exists(mods_dir):
            skip = find_client_only_mods(mods_dir, os.listdir(mods_dir))

            def _ignore_client_mods(dir_path, filenames):
                if os.path.normcase(os.path.abspath(dir_path)) != os.path.normcase(os.path.abspath(mods_dir)):
                    return []
                return [f for f in filenames if f in skip]

            shutil.copytree(mods_dir, target_mods, dirs_exist_ok=True, ignore=_ignore_client_mods)
            self._write_synced_mods(f for f in os.listdir(mods_dir) if os.path.isfile(os.path.join(target_mods, f)))
        else:
            os.makedirs(target_mods, exist_ok=True)

        os.makedirs(os.path.join(self.server_dir, "config"), exist_ok=True)
        for name in PACK_DIRS:
            source = os.path.join(c_dir, name)
            if os.path.isdir(source):
                shutil.copytree(source, os.path.join(self.server_dir, name), dirs_exist_ok=True)

    def _write_synced_mods(self, names) -> None:
        path = os.path.join(self.server_dir, "vega_synced_mods.json")
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(sorted(names), f)
        os.replace(path + ".tmp", path)

    def sync_mods_from_client(self, client_dir: str | Path) -> SyncDiff:
        c_mods = os.path.join(str(client_dir), "mods")
        s_mods = os.path.join(self.server_dir, "mods")
        if not os.path.exists(c_mods):
            return SyncDiff(0, 0)
        if os.path.exists(c_mods + ".old_bak") and not os.path.exists(c_mods + ".old_bak.done"):
            return SyncDiff(0, 0)  # a modpack update is running: mods/ is incomplete, and a world loses missing mods' blocks

        mods_folder_lost = not os.path.isdir(s_mods)
        os.makedirs(s_mods, exist_ok=True)
        client_mods = set(os.listdir(c_mods))
        server_mods = set(os.listdir(s_mods))
        added = 0
        removed = 0
        failed = []
        client_skip = find_client_only_mods(c_mods, client_mods)
        # same-named files were just checked on the client side; only the server's own extras need a look
        server_bad = (client_skip & server_mods) | find_client_only_mods(s_mods, server_mods - client_mods)

        for f_name in server_mods:
            if f_name in server_bad:
                if "playit" in f_name.lower():
                    continue
                try:
                    s_path = os.path.join(s_mods, f_name)
                    if os.path.isdir(s_path):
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
        still_there = set()
        if client_mods:
            for f_name in (synced & server_mods) - client_mods - server_bad:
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
                        mid = read_mod_id(os.path.join(c_mods, f))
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
            c_path = os.path.join(c_mods, f_name)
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
                    shutil.copytree(c_path, s_path)
                    added += 1
                except Exception:
                    shutil.rmtree(s_path, ignore_errors=True)  # a half copy would look finished next time
                    failed.append(f_name)

        now_synced = still_there | removed_here | {
            f for f in client_mods - client_skip if os.path.isfile(os.path.join(s_mods, f))
        }
        self._write_synced_mods(now_synced)
        return SyncDiff(added=added, removed=removed, failed=tuple(sorted(failed)))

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
            with open(props_file, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except Exception:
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
            with open(props_file, "r", encoding="utf-8") as f:
                lines = f.readlines()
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
            with open(os.path.join(self.server_dir, "server.properties"), encoding="utf-8", errors="replace") as f:
                return any(re.match(r"\s*white-list\s*=\s*true\s*$", line, re.IGNORECASE) for line in f)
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
        Forge before 1.17 without its own patched Log4j: a chat line or player name can run code on this computer
        (CVE-2021-44228). Purpur and Fabric patch their old versions themselves.
        """
        from mod_compat import compare_versions
        from runtime_provisioner import RuntimeProvisioner
        spec = RuntimeProvisioner.detect_server_runtime(self.server_dir)
        if spec.loader != "forge" or not spec.mc_version or compare_versions(spec.mc_version, "1.17") >= 0:
            return False
        core = Path(self.server_dir, "libraries", "org", "apache", "logging", "log4j", "log4j-core")
        versions = [d.name for d in core.iterdir() if d.is_dir()] if core.is_dir() else []
        return not any(compare_versions(v, "2.15.0") >= 0 for v in versions)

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
