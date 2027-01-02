"""Build a Modrinth .mrpack that lets friends join a local server with the same mods.

Pure logic, no Qt: safe to run in a worker thread.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import struct
import zipfile
from dataclasses import dataclass, field
from typing import Optional

from i18n import tx
from mc_versions import _YEAR

# libraries/<path> holding one folder per installed loader version; checked in priority order
_LOADER_LIBS = (
    ("neoforge", ("net", "neoforged", "neoforge")),
    ("forge", ("net", "minecraftforge", "forge")),
    ("quilt-loader", ("org", "quiltmc", "quilt-loader")),
    ("fabric-loader", ("net", "fabricmc", "fabric-loader")),
)
_MC_VERSION_RE = re.compile(r"^(1|" + _YEAR + r")\.\d+(\.\d+)?$")  # 1.21.1 and year-based 26.1


class JoinPackError(Exception):
    """The pack cannot be built (unknown Minecraft or loader version)."""


@dataclass
class JoinPackResult:
    path: str
    linked: int
    bundled: int
    warning: Optional[str] = None
    server_only: list[str] = field(default_factory=list)  # left out: Modrinth marks them unsupported on clients
    guide_path: Optional[str] = None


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
    from runtime_provisioner import RuntimeProvisioner
    active = RuntimeProvisioner.active_server_engine(server_dir)
    if active and active.mc_version:
        key = {"forge": "forge", "neoforge": "neoforge", "fabric": "fabric-loader"}.get(active.loader)
        if not key or active.loader_version:
            return active.mc_version, key, active.loader_version if key else None
    libs = os.path.join(server_dir, "libraries")
    if active and active.mc_version:
        # old Forge does not name its own version; folders of another Minecraft are left from before a software switch
        versions = _subdirs(libs, *dict(_LOADER_LIBS)[key])
        if key == "forge":
            mc = active.mc_version
            versions = [v.removeprefix(f"{mc}-").removesuffix(f"-{mc}") for v in versions if v.startswith(f"{mc}-")]
        return active.mc_version, key, max(versions, key=_version_key, default=None)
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
    elif len(server_mc := {d.split("-", 1)[0] for d in _subdirs(libs, "net", "minecraft", "server")
                           if _MC_VERSION_RE.match(d.split("-", 1)[0])}) == 1:
        mc_version = server_mc.pop()  # NeoForge installs: no versions/ dir; folders may be "1.20.4-20231207.."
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

    matches, warnings = {}, []
    if jars:
        if transport is None:
            from mod_manager import ModrinthAPI
            transport = ModrinthAPI
        try:
            matches = transport.get_versions_by_hashes([j[3] for j in jars], algorithm="sha512") or {}
        except Exception:
            matches = {}
            warnings.append(tx("Modrinth could not be reached; all mods were packed as files, so the pack may be large.",
                               "Modrinth'e ulaşılamadı; tüm modlar dosya olarak eklendi, paket büyük olabilir.", lang))
    client_side = _client_sides(transport, matches)

    files, bundled, server_only = [], [], []
    for name, path, sha1, sha512, size in jars:
        version = matches.get(sha512) or {}
        if client_side.get(version.get("project_id")) == "unsupported":
            server_only.append(name)  # server-only mods crash or do nothing on a client
            continue
        url = None
        for f in version.get("files", []):
            if (f.get("hashes") or {}).get("sha512") == sha512 and f.get("url"):
                url = f["url"]
                break
        if url:
            files.append({"path": f"mods/{name}", "hashes": {"sha1": sha1, "sha512": sha512},
                          "env": {"client": "required", "server": "required"},
                          "downloads": [url], "fileSize": size})
        else:
            bundled.append((name, path))  # not on Modrinth: its side is unknown, and a missing mod blocks joining

    address_note = address_warning(address, lang)
    if address_note:
        warnings.insert(0, address_note)

    index = {"formatVersion": 1, "game": "minecraft", "versionId": "1.0.0",
             "name": server_name, "files": files, "dependencies": dependencies}

    tmp_path = out_path + ".part"
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            z.writestr("modrinth.index.json", json.dumps(index, indent=2, ensure_ascii=False))
            z.writestr("overrides/servers.dat", write_servers_dat([(server_name, address)]))
            for name, path in bundled:
                z.write(path, f"overrides/mods/{name}")
            # KubeJS items must exist on both sides. The rest of kubejs/ (server scripts, web server password) stays home.
            for sub in ("startup_scripts", "client_scripts", "assets"):
                for root, _dirs, names in os.walk(os.path.join(server_dir, "kubejs", sub)):
                    for name in names:
                        path = os.path.join(root, name)
                        z.write(path, "overrides/" + os.path.relpath(path, server_dir).replace(os.sep, "/"))
        os.replace(tmp_path, out_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    result = JoinPackResult(path=out_path, linked=len(files), bundled=len(bundled),
                            warning="\n".join(warnings) or None, server_only=server_only)
    props = read_server_properties(server_dir)
    guide = install_guide_text(server_name, address, mc_version, dep_key, loader_version, result,
                               online_mode=props.get("online-mode", "true").lower() != "false",
                               whitelist=props.get("white-list", "false").lower() == "true", lang=lang)
    guide_path = os.path.splitext(out_path)[0] + tx("-INSTALL.txt", "-KURULUM.txt", lang)
    try:
        with open(guide_path, "w", encoding="utf-8-sig", newline="\r\n") as f:  # BOM + CRLF: Notepad shows Turkish letters
            f.write(guide)
        result.guide_path = guide_path
    except OSError:
        pass  # the pack itself is ready; the guide is a convenience
    return result


def _client_sides(transport, matches: dict) -> dict:
    """{project_id: client_side} for matched mods; empty when the lookup fails (then nothing is left out)."""
    ids = sorted({v.get("project_id") for v in matches.values() if isinstance(v, dict) and v.get("project_id")})
    if not ids or not hasattr(transport, "get_projects"):
        return {}
    try:
        projects = [p for p in transport.get_projects(ids) or [] if isinstance(p, dict)]
    except Exception:
        return {}
    # "environment" replaces the deprecated client_side; e.g. LuckPerms: ["server_only"] / "unsupported"
    sides = {p.get("id"): "unsupported" if any("server_only" in str(e) for e in p.get("environment") or [])
             else p.get("client_side") for p in projects}
    # The file's own label wins: a project lists the labels of all its versions (Create: also "server_only_client_optional").
    for v in matches.values():
        env = v.get("environment") if isinstance(v, dict) else None
        if env and env != "unknown":
            sides[v.get("project_id")] = "unsupported" if "server_only" in env else "required"
    return sides


def read_server_properties(server_dir: str) -> dict:
    from server_instance import read_property_lines
    props = {}
    try:
        for line in read_property_lines(server_dir):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, val = line.split("=", 1)
                props[key.strip()] = val.strip()
    except OSError:
        pass
    return props


def address_warning(address: str, lang: str = "tr") -> Optional[str]:
    """Why friends may not reach `address`, or None for a public address/hostname."""
    host = address.strip()
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    if host.lower() == "localhost":
        return tx("The address is \"localhost\": it only works on this computer. Allow Playit when the server starts and use its address.",
                  "Adres \"localhost\": yalnızca bu bilgisayarda çalışır. Sunucu başlarken Playit'e izin verip onun adresini kullan.", lang)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None  # a hostname such as xyz.ply.gg
    if ip.is_loopback or ip.is_unspecified:
        return tx(f"The address {host} only works on this computer. Allow Playit when the server starts and use its address.",
                  f"{host} adresi yalnızca bu bilgisayarda çalışır. Sunucu başlarken Playit'e izin verip onun adresini kullan.", lang)
    if ip.is_private:
        return tx(f"{host} is a home-network address: only friends on the same Wi-Fi/network can join with it.",
                  f"{host} bir ev ağı adresi: yalnızca aynı Wi-Fi/ağdaki arkadaşlar bununla girebilir.", lang)
    if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):  # shared by internet providers; Tailscale uses it too
        return tx(f"{host} is not a public address: only friends in the same Tailscale network can join with it. "
                  "Otherwise allow Playit when the server starts and use its address.",
                  f"{host} internete açık bir adres değil: yalnızca aynı Tailscale ağındaki arkadaşlar bununla girebilir. "
                  "Tailscale kullanmıyorsan sunucu başlarken Playit'e izin verip onun adresini kullan.", lang)
    return None


def recommended_ram_gb(mod_count: int) -> int:
    if mod_count == 0:
        return 2
    if mod_count <= 40:
        return 4
    if mod_count <= 120:
        return 6
    return 8


_LOADER_NAMES = {"neoforge": "NeoForge", "forge": "Forge", "fabric-loader": "Fabric", "quilt-loader": "Quilt"}


def install_guide_text(server_name, address, mc_version, dep_key, loader_version, result: JoinPackResult,
                       online_mode: bool = True, whitelist: bool = False, lang: str = "tr") -> str:
    """The step-by-step text that goes next to the pack for friends."""
    t = lambda en, tr: tx(en, tr, lang)  # noqa: E731
    pack = os.path.basename(result.path)
    mods = result.linked + result.bundled
    loader = f"{_LOADER_NAMES.get(dep_key, dep_key)} {loader_version}" if dep_key else t("none (vanilla)", "yok (vanilla)")
    lines = [
        t(f"{server_name} - setup for friends", f"{server_name} - arkadaşlar için kurulum"),
        "=" * 50,
        t(f"Server address : {address}", f"Sunucu adresi  : {address}"),
        f"Minecraft      : {mc_version}",
        t(f"Mod loader     : {loader}", f"Mod yükleyici  : {loader}"),
        t(f"Pack file      : {pack} ({mods} mods)", f"Paket dosyası  : {pack} ({mods} mod)"),
        "",
        t("WHAT YOU NEED", "GEREKENLER"),
    ]
    if online_mode:
        lines.append(t("- A Minecraft: Java Edition account (the server checks accounts; Bedrock/console accounts cannot join).",
                       "- Minecraft: Java Edition hesabı (sunucu hesap doğruluyor; Bedrock/konsol hesabıyla girilemez)."))
    else:
        lines.append(t("- No Microsoft account check: the server is in offline mode, a player name is enough.",
                       "- Microsoft hesap kontrolü yok: sunucu çevrimdışı modda, oyuncu adı yeterli."))
    lines += [
        t("- One of these launchers: Vega Launcher, Prism Launcher or Modrinth App (the CurseForge app cannot open .mrpack).",
          "- Şu başlatıcılardan biri: Vega Launcher, Prism Launcher veya Modrinth App (CurseForge uygulaması .mrpack açamaz)."),
        t(f"- About {recommended_ram_gb(mods)} GB of RAM for the game (set it in the profile/instance settings).",
          f"- Oyuna yaklaşık {recommended_ram_gb(mods)} GB RAM ayır (profil/örnek ayarlarından)."),
        t("- No separate Java install: these launchers download the right Java themselves.",
          "- Ayrıca Java kurmana gerek yok: bu başlatıcılar doğru Java'yı kendileri indirir."),
    ]
    if result.linked:
        lines.append(t(f"- Internet on first install: {result.linked} mods are downloaded from Modrinth.",
                       f"- İlk kurulumda internet: {result.linked} mod Modrinth'ten indirilir."))
    lines += [
        "",
        t("INSTALL (pick one)", "KURULUM (birini seç)"),
        t(f"A) Vega Launcher: Profiles screen > \"Install Zip\" > choose {pack} > the profile is created > Play.",
          f"A) Vega Launcher: Profiller ekranı > \"Zip'ten Kur\" > {pack} dosyasını seç > profil oluşur > Oyna."),
        t(f"B) Prism Launcher: Add Instance > Import > choose {pack} > OK > Launch.",
          f"B) Prism Launcher: Add Instance (Örnek Ekle) > Import (İçe Aktar) > {pack} dosyasını seç > OK > Launch."),
        t(f"C) Modrinth App: + (Create instance) > Import from file > choose {pack} > Play.",
          f"C) Modrinth App: + (Create instance) > Import from file > {pack} dosyasını seç > Play."),
        t("Use the new profile/instance as it is: adding, removing or updating mods breaks joining.",
          "Kurulan profili olduğu gibi kullan: mod eklemek, silmek veya güncellemek sunucuya girmeyi bozar."),
        "",
        t("JOIN", "BAĞLANMA"),
        t(f"1. Start the game > Multiplayer. \"{server_name}\" is already in the list.",
          f"1. Oyunu başlat > Çok Oyunculu (Multiplayer). \"{server_name}\" listede hazır gelir."),
        t(f"2. If it is missing: Add Server > address: {address}",
          f"2. Listede yoksa: Sunucu Ekle (Add Server) > adres: {address}"),
    ]
    if whitelist:
        lines.append(t("3. The server has a whitelist: send your exact player name to the server owner before joining.",
                       "3. Sunucuda beyaz liste açık: girmeden önce oyuncu adını tam olarak sunucu sahibine gönder."))
    if result.warning:
        lines += ["", t("NOTE", "NOT"), *[f"- {w}" for w in result.warning.splitlines()]]
    lines += [
        "",
        t("PROBLEMS", "SORUN ÇÖZME"),
        t("- \"Mismatched mods\" / \"missing registry entries\": the server's mods changed; ask for the new pack and install it.",
          "- \"Mismatched mods\" / \"missing registry entries\": sunucunun modları değişmiş; yeni paketi iste ve onu kur."),
        t("- \"Outdated client/server\": do not change the Minecraft or loader version of the installed profile.",
          "- \"Outdated client/server\": kurulan profilin Minecraft veya yükleyici sürümünü değiştirme."),
        t("- \"Connection timed out\" / \"refused\": make sure the server is running; a Playit address can change, ask for the current one.",
          "- \"Connection timed out\" / \"refused\": sunucunun açık olduğundan emin ol; Playit adresi değişebilir, güncel adresi sor."),
        t("- \"Failed to verify username\": sign in with your Microsoft account in the launcher.",
          "- \"Failed to verify username\": başlatıcıda Microsoft hesabınla giriş yap."),
    ]
    return "\n".join(lines) + "\n"
