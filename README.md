<div align="center">

<img src="assets/ender_eye.png" width="96" alt="Vega Launcher logo">

# Vega Launcher

**A modded-Minecraft launcher and local server manager for Windows.**<br>
Install modpacks in one click, keep every profile isolated, and host a server for your friends without touching a config file.

[![Release](https://img.shields.io/github/v/release/Arcturus003/Vega-Launcher?style=for-the-badge&color=8B5CF6&label=Release)](https://github.com/Arcturus003/Vega-Launcher/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/Arcturus003/Vega-Launcher/total?style=for-the-badge&color=22D3EE&label=Downloads)](https://github.com/Arcturus003/Vega-Launcher/releases)
[![Tests](https://img.shields.io/github/actions/workflow/status/Arcturus003/Vega-Launcher/test.yml?style=for-the-badge&label=Tests)](https://github.com/Arcturus003/Vega-Launcher/actions)
![Platform](https://img.shields.io/badge/Windows-10%20%7C%2011-0EA5E9?style=for-the-badge&logo=windows&logoColor=white)

### [⬇ Download the latest installer](https://github.com/Arcturus003/Vega-Launcher/releases/latest)

English • [Türkçe](README_TR.md) • [Website](https://arcturus003.github.io/Vega-Launcher/)

<img src="assets/screenshots/discover.jpg" alt="Vega Launcher — Discover tab with the Pack of the Week carousel" width="100%">

</div>

---

## Why Vega?

Most launchers either hide everything (and break when a pack needs something special) or expose everything (and leave you editing JVM flags). Vega sits in between:

- **It picks the right Java for you.** Java 8, 17, 21 and 25 are downloaded and matched to each Minecraft version automatically.
- **Every profile is its own world.** Mods, saves, configs, resource packs and shaders never leak between profiles.
- **Hosting is a tab, not a tutorial.** Create a Purpur, Fabric, Forge or NeoForge server, start it, and send your friends a ready-made join pack.
- **When the game crashes, it tells you why.** When a game crashes, the built-in analyzer reads the crash report, points at the likely cause (a mixin conflict, a duplicate or missing mod, the wrong Java, too little memory) and suggests what to do.

---

## Features

### ▶ Play — Profiles
<img src="assets/screenshots/profiles.jpg" alt="Profiles tab" width="100%">

- Vanilla, Fabric, Quilt, Forge, NeoForge and OptiFine profiles, each with its own loader version.
- Installed content panel with **Mods, Resource Packs, Shaders, Worlds, Screenshots and Logs·Crash** tabs.
- Turn mods on and off, spot **conflicting mods** at a glance, and open any folder in one click.
- **Shaders tab:** see which shader pack is active and switch it (writes Iris/Oculus or OptiFine settings for you).
- Import `.mrpack` and `.zip` modpacks from disk, create desktop shortcuts, track playtime.
- Keyboard friendly: arrow keys to pick a profile, <kbd>Enter</kbd> to play.

### 🔭 Explore — Modpacks, Mods, Shaders
<img src="assets/screenshots/mods.jpg" alt="Mods browser with detail panel" width="100%">

- Search **Modrinth** and **CurseForge** from one place, filtered by version, loader and category.
- **Pack of the Week:** a carousel of five popular, recently updated modpacks that changes every week.
- Detail panel with gallery, download counts, version picker and an **Open in browser** link.
- Install straight into the profile you choose; already installed items are badged.
- "Show more" loads up to 96 Modrinth results per search.

### 🖥 Manage — My Server
- One-click server setup for **Purpur (plugins), Fabric, Forge and NeoForge**, with the right Java picked automatically.
- Live console with filters and search, player list (op, kick, ban, private message), TPS readout (numeric on Purpur).
- **Start / Restart / Stop**, LAN address copy and **UPnP port opening** for playing over the internet.
- Edit `server.properties` from a form, install mods/plugins from Modrinth, see and remove installed ones.
- Backups: take, restore and delete; server backups are also uploaded to **Google Drive** when it is set up.
- **Friend join pack:** builds a `.mrpack` your friends can import, with a setup guide next to it; server-only mods are left out.

### ⚙ Settings
<table>
<tr>
<td width="50%"><img src="assets/screenshots/java_memory.jpg" alt="Java and memory settings"></td>
<td width="50%"><img src="assets/screenshots/themes.jpg" alt="Theme settings"></td>
</tr>
</table>

- Java runtimes with install status, custom Java path, extra JVM arguments.
- **Safe RAM range** calculated from your PC so you don't starve Windows.
- Five themes named after Minecraft dimensions (End Amethyst, Eye of Ender, Nether Ember, Lush Cave, Sculk Echo), custom background image, ambient particles.
- English and Turkish interface, switchable without a restart.
- Microsoft account sign-in; session tokens are encrypted on your PC with Windows DPAPI.
- Built-in updater: new versions are announced and installed from inside the launcher.

---

## Installation

1. Download `VegaLauncher_Setup_vX.Y.Z.exe` from the [latest release](https://github.com/Arcturus003/Vega-Launcher/releases/latest).
2. Run it. If Windows SmartScreen shows *"Windows protected your PC"*, click **More info → Run anyway** (the installer is not code-signed yet).
3. Open Vega Launcher, sign in with your Microsoft account and press **PLAY**.

**Requirements:** Windows 10 or 11 (64-bit), a Minecraft: Java Edition account, an internet connection for the first install. Java is downloaded for you.

Updating: the launcher checks for new versions on start and offers to install them. You can also just run a newer installer over the old one; your profiles and settings are kept.

---

## FAQ

<details>
<summary><b>Where are my profiles and worlds stored?</b></summary>

Each profile has its own folder; use <b>Open Folder</b> on the profile header. Servers live in <code>%APPDATA%\.vega_launcher\servers</code>.
</details>

<details>
<summary><b>Can I use my existing .minecraft folder?</b></summary>

Yes. The <b>.MINECRAFT</b> button in the bottom bar opens it, and modpacks from other launchers can be imported as <code>.zip</code> or <code>.mrpack</code>.
</details>

<details>
<summary><b>The game crashed — what now?</b></summary>

A crash window opens automatically with the likely cause and a suggested fix. The profile's <b>Logs·Crash</b> tab keeps the latest log and crash report for you to read or share.
</details>

<details>
<summary><b>Does it collect any data?</b></summary>

No analytics or tracking. Network traffic goes to the services the launcher needs to work: Microsoft sign-in, Mojang, Modrinth, CurseForge, Java and loader download servers, GitHub for updates, and Google Drive only if you use server backups. See the <a href="PRIVACY_POLICY.md">privacy policy</a>.
</details>

---

## Building from source

Requirements: Windows and Python 3.12+.

```powershell
git clone https://github.com/Arcturus003/Vega-Launcher.git
cd Vega-Launcher
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Run the test suite (headless, ~20 s):

```powershell
python tests/run_tests.py
```

Release builds use PyInstaller and Inno Setup; see [RELEASING.md](RELEASING.md).

---

## Feedback

Found a bug or have an idea? [Open an issue](https://github.com/Arcturus003/Vega-Launcher/issues). Crash reports are much easier to fix if you attach the log from the **Logs·Crash** tab.

## License

Copyright © 2026 Arcturus. All rights reserved — see [LICENSE](LICENSE).
Vega Launcher is not affiliated with Mojang Studios or Microsoft. Minecraft is a trademark of Mojang Synergies AB.
