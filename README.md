<div align="center">

<img src="readme_art/hero-en.webp" alt="Vega Launcher. Pick the mods. Vega sets up the rest." width="100%">

One Minecraft launcher that installs modpacks, finds the right Java and opens a server for your friends.

<a href="https://github.com/Arcturus003/Vega-Launcher/releases/latest"><img src="readme_art/download-en.webp" alt="Download for Windows" height="62"></a>

Free, no ads. Windows 10 and 11, 64-bit.

English • [Türkçe](README_TR.md) • [Website](https://arcturus003.github.io/Vega-Launcher/)

[![Release](https://img.shields.io/github/v/release/Arcturus003/Vega-Launcher?style=flat-square&labelColor=0e1420&color=2b4f7d&label=Release)](https://github.com/Arcturus003/Vega-Launcher/releases/latest) [![Downloads](https://img.shields.io/github/downloads/Arcturus003/Vega-Launcher/total?style=flat-square&labelColor=0e1420&color=2b4f7d&label=Downloads)](https://github.com/Arcturus003/Vega-Launcher/releases) [![Tests](https://img.shields.io/github/actions/workflow/status/Arcturus003/Vega-Launcher/test.yml?style=flat-square&labelColor=0e1420&label=Tests)](https://github.com/Arcturus003/Vega-Launcher/actions)

</div>

<img src="readme_art/java-en.webp" alt="Stop hunting for Java. Minecraft 1.16.5 and older: Java 8. 1.17 to 1.20.4: Java 17. 1.20.5 to 1.21.x: Java 21. 26.1 and newer: Java 25." width="100%">

Each Minecraft version needs its own Java, and the wrong one keeps the game from starting. Vega knows which one, downloads it and ties it to that profile.

<br>

<img src="readme_art/packs-en.webp" alt="Modrinth and CurseForge in one place. The modpacks page in Vega Launcher." width="100%">

Find a pack, install it, play. Every profile keeps its mods, worlds and settings in its own folder, so a broken one never touches the others.

<br>

<img src="readme_art/server-en.webp" alt="Your friends, on your server, tonight. Server address and the button that creates a pack for friends." width="100%">

1. **Create the server.** Choose Purpur, Fabric, Forge or NeoForge. Vega downloads the files and Java.
2. **Press Start.** Run the console, players and backups from the same window.
3. **Send the pack.** Vega makes one file with the mods and the address. Your friends import it and join.

<br>

<img src="readme_art/crash-en.webp" alt="Game crashed? See why. Example crash: Vega names the mod that caused it." width="100%">

Vega reads the crash report for you: a mod conflict, a missing mod, the wrong Java or too little memory. Then it tells you what to do.

## All features

<details>
<summary><b>Play: Profiles</b></summary>
<br>

<img src="assets/screenshots/profiles.jpg" alt="Profiles tab" width="100%">

- Vanilla, Fabric, Quilt, Forge, NeoForge and OptiFine profiles, each with its own loader version.
- Installed content panel with **Mods, Resource Packs, Shaders, Worlds, Screenshots and Logs·Crash** tabs.
- Turn mods on and off, spot **conflicting mods** at a glance, and open any folder in one click.
- **Shaders tab:** see which shader pack is active and switch it (writes Iris/Oculus or OptiFine settings for you).
- Import `.mrpack` and `.zip` modpacks from disk, create desktop shortcuts, track playtime.
- Keyboard friendly: arrow keys to pick a profile, <kbd>Enter</kbd> to play.

</details>

<details>
<summary><b>Explore: Modpacks, Mods, Shaders</b></summary>
<br>

<img src="assets/screenshots/mods.jpg" alt="Mods browser with detail panel" width="100%">

- Search **Modrinth** and **CurseForge** from one place, filtered by version, loader and category.
- **Pack of the Week:** a carousel of five popular, recently updated modpacks that changes every week.
- Detail panel with gallery, download counts, version picker and an **Open in browser** link.
- Install straight into the profile you choose; already installed items are badged.
- Numbered pages (1 2 3 …) to browse every result.

</details>

<details>
<summary><b>Manage: My Server</b></summary>
<br>

- One-click server setup for **Purpur (plugins), Fabric, Forge and NeoForge**, with the right Java picked automatically.
- Live console with filters and search, player list (op, kick, ban, private message), TPS readout (numeric on Purpur).
- **Start / Restart / Stop**, LAN address copy and **UPnP port opening** for playing over the internet.
- Edit `server.properties` from a form, install mods/plugins from Modrinth, see and remove installed ones.
- Backups: take, restore and delete; server backups are also uploaded to **Google Drive** when it is set up.
- **Friend join pack:** builds a `.mrpack` your friends can import, with a setup guide next to it; server-only mods are left out.

</details>

<details>
<summary><b>Settings</b></summary>
<br>

<table>
<tr>
<td width="50%"><img src="assets/screenshots/java_memory.jpg" alt="Java and memory settings"></td>
<td width="50%"><img src="assets/screenshots/themes.jpg" alt="Appearance settings"></td>
</tr>
</table>

- Java runtimes with install status, custom Java path, extra JVM arguments.
- **Safe RAM range** calculated from your PC so you don't starve Windows.
- Custom background image, ambient particles.
- English and Turkish interface, switchable without a restart.
- Microsoft account sign-in; session tokens are encrypted on your PC with Windows DPAPI.
- Built-in updater: new versions are announced and installed from inside the launcher.

</details>

## Installation

1. Download `VegaLauncher_Setup_vX.Y.Z.exe` from the [latest release](https://github.com/Arcturus003/Vega-Launcher/releases/latest).
2. Run it. If Windows SmartScreen shows *"Windows protected your PC"*, click **More info → Run anyway** (the installer is not code-signed yet).
3. Open Vega Launcher, sign in with your Microsoft account and press **PLAY**.

**Requirements:** Windows 10 or 11 (64-bit), a Minecraft: Java Edition account, an internet connection for the first install. Java is downloaded for you.

Updating: the launcher checks for new versions on start and offers to install them. You can also just run a newer installer over the old one; your profiles and settings are kept.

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

No analytics or tracking. Network traffic goes to the services the launcher needs to work: Microsoft sign-in, Mojang, Modrinth, CurseForge, Java and loader download servers, GitHub for updates, and minotar.net for your avatar. Google Drive, mclo.gs (crash log sharing) and Playit are contacted only if you use them. See the <a href="PRIVACY_POLICY.md">privacy policy</a>.
</details>

## Building from source

Requirements: Windows and Python 3.12+.

```powershell
git clone https://github.com/Arcturus003/Vega-Launcher.git
cd Vega-Launcher
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Run the test suite (headless, ~40 s):

```powershell
python tests/run_tests.py
```

Release builds use PyInstaller and Inno Setup; see [RELEASING.md](RELEASING.md).

## Feedback

Found a bug or have an idea? [Open an issue](https://github.com/Arcturus003/Vega-Launcher/issues). Crash reports are much easier to fix if you attach the log from the **Logs·Crash** tab.

## License

Copyright © 2026 Arcturus. All rights reserved — see [LICENSE](LICENSE).
**NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.** Minecraft is a trademark of Mojang Synergies AB.

The scenery was captured in Minecraft: Java Edition with the Photon (SixthSurge) shader. The window captures come from the app itself, with sample data.
