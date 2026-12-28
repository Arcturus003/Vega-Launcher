"""Installs OptiFine as a standalone engine, the way its own (GUI-only) installer does."""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import tempfile
import zipfile
from typing import Callable, Optional

from i18n import tx
from java_provisioner import console_java
from net import requests, save_response

SITE = "https://optifine.net"


def pick_build(page: str, mc_version: str, edition: Optional[str] = None) -> Optional[tuple[str, str]]:
    """(file name, edition) for exactly this Minecraft version on the downloads page, which lists the newest first.
    The newest release, or the newest preview when there is no release."""
    builds = []
    for name, ver, ed in re.findall(r"adloadx\?f=((?:preview_)?OptiFine_([\d.]+)_([\w.]+?)\.jar)", page):
        if re.sub(r"^(\d+\.\d+)\.0$", r"\1", ver) == mc_version and edition in (None, ed):  # the site writes 1.8 as 1.8.0
            builds.append((name, ed))
    return next((b for b in builds if not b[0].startswith("preview_")), builds[0] if builds else None)


def version_json(base: dict, version_id: str, libraries: list[str]) -> dict:
    data = {
        "id": version_id,
        "inheritsFrom": base["id"],
        "type": "release",
        "mainClass": "net.minecraft.launchwrapper.Launch",
        "libraries": [{"name": name} for name in libraries],
    }
    tweak = ["--tweakClass", "optifine.OptiFineTweaker"]
    if "minecraftArguments" in base:  # Minecraft 1.12.2 and older
        data["minecraftArguments"] = " ".join([base["minecraftArguments"], *tweak])
    else:
        data["arguments"] = {"game": tweak}
    return data


def _download(mc_version: str, edition: Optional[str], dest: str, check: Callable[[], None]) -> str:
    # shortcut: optifine.net has no API, so this reads its pages; a new page layout ends in one of the errors below
    page = requests.get(f"{SITE}/downloads", timeout=20)
    page.raise_for_status()
    build = pick_build(page.text, mc_version, edition)
    if not build:
        raise RuntimeError(tx(f"No OptiFine build was found for Minecraft {mc_version}.",
                              f"Minecraft {mc_version} için OptiFine sürümü bulunamadı."))
    name, edition = build
    page = requests.get(f"{SITE}/adloadx", params={"f": name}, timeout=20)
    page.raise_for_status()
    link = re.search(r"downloadx\?f=" + re.escape(name) + r"&x=\w+", html.unescape(page.text))
    if not link:
        raise RuntimeError(tx("The download link was not found on optifine.net; the site may have changed.",
                              "optifine.net'te indirme bağlantısı bulunamadı; site değişmiş olabilir."))
    with requests.get(f"{SITE}/{link.group(0)}", stream=True, timeout=30) as response:
        response.raise_for_status()
        save_response(response, dest, lambda _written: check())
    return edition


def _library_path(mc_dir: str, name: str) -> str:
    group, artifact, version = name.split(":")
    return os.path.join(mc_dir, "libraries", *group.split("."), artifact, version, f"{artifact}-{version}.jar")


def install(mc_version: str, mc_dir: str, edition: Optional[str], callback: Optional[dict], java: Optional[str],
            install_version: Callable[..., None]) -> str:
    """`install_version(id, mc_dir, callback=)` downloads or completes a version; returns the new version id."""
    def check():  # the status callback raises when the user cancels
        if callback and "setStatus" in callback:
            callback["setStatus"](tx(f"Installing OptiFine {mc_version}...", f"OptiFine {mc_version} kuruluyor..."))

    versions = os.path.join(mc_dir, "versions")
    with tempfile.TemporaryDirectory(prefix="vega_optifine_") as tmp:
        jar = os.path.join(tmp, "optifine.jar")
        edition = _download(mc_version, edition, jar, check)
        if not zipfile.is_zipfile(jar):
            raise RuntimeError(tx("optifine.net did not send a valid OptiFine file. Try again later.",
                                  "optifine.net geçerli bir OptiFine dosyası göndermedi. Daha sonra tekrar deneyin."))
        install_version(mc_version, mc_dir, callback=callback)
        check()

        optifine_lib = f"optifine:OptiFine:{mc_version}_{edition}"
        lib_path = _library_path(mc_dir, optifine_lib)
        os.makedirs(os.path.dirname(lib_path), exist_ok=True)
        with zipfile.ZipFile(jar) as z:
            names = set(z.namelist())
            wrapper = "net.minecraft:launchwrapper:1.12"
            if "launchwrapper-of.txt" in names:
                wrapper_version = z.read("launchwrapper-of.txt").decode("ascii").strip()
                if not re.fullmatch(r"[0-9.]+", wrapper_version):
                    raise RuntimeError(f"Invalid launchwrapper version: {wrapper_version!r}")
                wrapper = f"optifine:launchwrapper-of:{wrapper_version}"
                os.makedirs(os.path.dirname(_library_path(mc_dir, wrapper)), exist_ok=True)
                with open(_library_path(mc_dir, wrapper), "wb") as f:
                    f.write(z.read(f"launchwrapper-of-{wrapper_version}.jar"))

        if "optifine/Patcher.class" in names:  # the file holds only differences to the game's own classes
            patched = os.path.join(tmp, "patched.jar")
            client = os.path.join(versions, mc_version, f"{mc_version}.jar")
            run = subprocess.run([console_java(java or "java"), "-cp", jar, "optifine.Patcher", client, jar, patched],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                 errors="replace", timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if run.returncode != 0 or not zipfile.is_zipfile(patched):
                raise RuntimeError(tx("OptiFine could not be applied to the game:", "OptiFine oyuna uygulanamadı:")
                                   + "\n" + run.stdout[-500:])
            jar = patched
        with open(jar, "rb") as src, open(lib_path + ".part", "wb") as f:
            f.write(src.read())
        os.replace(lib_path + ".part", lib_path)

    version_id = f"{mc_version}-OptiFine_{edition}"
    with open(os.path.join(versions, mc_version, f"{mc_version}.json"), encoding="utf-8") as f:
        data = version_json(json.load(f), version_id, [optifine_lib, wrapper])
    json_path = os.path.join(versions, version_id, f"{version_id}.json")
    os.makedirs(os.path.dirname(json_path), exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    try:
        install_version(version_id, mc_dir, callback=callback)  # natives, launchwrapper 1.12 and the client jar
    except BaseException:
        os.remove(json_path)  # the json marks the engine as installed
        raise
    return version_id
