from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ConsoleEvent:
    event_type: str  # "online", "stopping", "player_joined", "player_left", "tunnel_detected", "claim_url", "playit_ip", "start_failed"
    data: Optional[str] = None
    raw: str = ""


class ServerConsoleParser:
    """
    Deep in-process stream parser for Minecraft dedicated server stdout logs.
    Decouples regex scanning, game lifecycle events, tunnel discoveries,
    and HTML coloring from Qt UI widgets.
    """

    RE_TUNNEL = re.compile(r'([a-zA-Z0-9.-]+\.(?:gl\.joinmc\.link|ply\.gg)(?::\d+)?)')
    # Matched against the start of the message, so chat text ("<Bob> x]: Saved joined the game") cannot fake them
    RE_PLAYER_JOIN = re.compile(r'([a-zA-Z0-9_]{3,16})(?: \(formerly known as [^)]*\))? joined the game')
    RE_PLAYER_LEAVE = re.compile(r'([a-zA-Z0-9_]{3,16}) left the game')
    RE_PLAYIT_CLAIM = re.compile(r'(https://playit\.gg/(?:claim|mc)/[a-zA-Z0-9\-]+)')
    RE_PLAYIT_IP = re.compile(r'\b([a-zA-Z0-9\-\.]+\.(?:playit\.gg|ply\.gg)(?::\d+)?)\b')
    RE_CHAT = re.compile(r'<\w+>|\*\s+\w+')
    # "[time] [thread/INFO] (logger):" in front of the message itself
    RE_LOG_PREFIX = re.compile(r'^(?:\[[^\]]*\]\s*)*(?:\([^)]*\)\s*)?:?\s*')
    # The server's own save lines, whole and right after the log prefix: a player's text has their name in between
    RE_SAVED = re.compile(r'(?:\[[^\]]*\]\s*)*\[[^\]]*INFO\]\s*(?:\[[^\]]*\])?:\s+'
                          r'(?:Saved the (?:game|world)|(?:ThreadedAnvilChunkStorage: )?All dimensions are saved)')
    # The server's own line, or "[Bob: Stopping the server]" after an in-game /stop
    RE_STOPPING = re.compile(r'(?:\[[^\]:]+: )?Stopping (?:the )?server')
    # NeoForge/Forge loggers print the mod id with an underscore: [playit_companion/]
    RE_PLAYIT_TAG = re.compile(r'\[playit(?:[-_]companion|\.gg)?(?::|\/|\])', re.IGNORECASE)
    # Fabric logs the agent under a thread name ("[Timer-1/INFO]: https://playit.gg/claim/x"); the message starts with
    # the link, which player text (<Name> ... / [Name] ...) cannot do
    RE_PLAYIT_AGENT_MSG = re.compile(r'\]:\s+(?:Visit \[)?https://playit\.gg/claim/')
    RE_START_FAILED = re.compile(r"\]:\s+(?:Failed to start the minecraft server|Incompatible mods found!)")

    def __init__(self, max_history: int = 2000):
        self.max_history = max_history
        self._history: deque[str] = deque()
        self._was_online = False
        self._opened_claim_links: set[str] = set()
        self._last_detected_ip: Optional[str] = None
        self._players: set[str] = set()

    @property
    def history(self) -> list[str]:
        return list(self._history)

    # "Dawn of the Flood (dotf) encountered an error" (Forge/NeoForge), "Mod 'Cull Less Leaves' (cull-less-leaves) ... requires" (Fabric)
    RE_FAILED_MOD = re.compile(r"(?:\b([A-Z][^\[\]:']{1,60}?) \(([a-z0-9_\-]+)\) encountered an error|Mod '([^']{1,60})' \(([a-z0-9_\-]+)\)[^\n]* requires)")
    RE_NEO_REQUIRES = re.compile(r"\bMod ([a-z0-9_\-]+) requires ([a-z0-9_\-]+)\s+([^\n]+)")
    RE_FABRIC_LOADER_REQ = re.compile(r"\bMod '([^']{1,60})' \([a-z0-9_\-]+\)[^\n]* requires ([^\n]+?) of (fabricloader|quilt_loader)\b")
    _LOADER_LABELS = {"neoforge": "NeoForge", "forge": "Forge", "fabricloader": "Fabric", "quilt_loader": "Quilt"}

    def outdated_loader(self) -> Optional[tuple[str, str, str]]:
        """(loader_label, mod_name, required_version) when a mod asks for a newer server loader than installed."""
        for line in self._history:
            m = self.RE_NEO_REQUIRES.search(line)
            if m and m.group(2).lower() in ("neoforge", "forge"):
                return (self._LOADER_LABELS[m.group(2).lower()], m.group(1), m.group(3).strip())
            m = self.RE_FABRIC_LOADER_REQ.search(line)
            if m:
                return (self._LOADER_LABELS[m.group(3).lower()], m.group(1).strip(), m.group(2).strip())
        return None

    def failing_mods(self) -> list[str]:
        """Display names of mods the log blames for a failed start, oldest first, without duplicates."""
        found = []
        for line in self._history:
            for m in self.RE_FAILED_MOD.finditer(line):
                name = (m.group(1) or m.group(3)).strip()
                if name not in found:
                    found.append(name)
            m = self.RE_NEO_REQUIRES.search(line)
            if m and m.group(2).lower() not in ("neoforge", "forge", "fabricloader", "quilt_loader", "minecraft", "java"):
                name = m.group(1).strip()
                if name not in found:
                    found.append(name)
        return found

    def clear_history(self) -> None:
        self._history.clear()

    def reset(self) -> None:
        """Reset parser history and state."""
        self._was_online = False
        self.clear_history()
        self._opened_claim_links.clear()
        self._last_detected_ip = None
        self._players.clear()

    def is_player_text(self, line: str) -> bool:
        """Chat, /me, or any message naming an online player (chat plugins, commands, death messages): a player can
        write anything there, so it must never drive the launcher."""
        if self.RE_CHAT.search(line):
            return True
        if not self._players or self.RE_SAVED.fullmatch(line.strip()):  # a player may be called "All" or "Saved"
            return False
        message = self.RE_LOG_PREFIX.sub("", line.strip(), count=1)
        return any(re.search(rf"\b{re.escape(p)}\b", message) for p in self._players)

    @staticmethod
    def classify_log_level(text: str) -> str:
        """Classify message level for filtering: ERROR, WARN, INFO, or NORMAL."""
        upper = text.upper()
        if "ERROR" in upper or "[HATA]" in upper or "FATAL" in upper or "EXCEPTION" in upper or "CRITICAL" in upper:
            return "ERROR"
        if "WARN" in upper or "[UYARI]" in upper:
            return "WARN"
        if "INFO" in upper or "[BİLGİ]" in upper or "[BILGI]" in upper:
            return "INFO"
        return "NORMAL"

    @staticmethod
    def line_color(text: str) -> str:
        return {
            "ERROR": "#EF4444",  # bright red
            "WARN": "#F59E0B",  # amber
            "INFO": "#D4D4D8",  # light zinc
        }.get(ServerConsoleParser.classify_log_level(text), "#F4F4F5")  # white zinc

    def feed_line(self, line: str) -> list[ConsoleEvent]:
        """
        Process a single stdout line, record history, and return any detected domain events.
        """
        clean = line.strip()
        if not clean:
            return []

        self._history.append(clean)
        if self.max_history > 0:
            while len(self._history) > self.max_history:
                self._history.popleft()

        events: list[ConsoleEvent] = []
        is_player_text = self.is_player_text(clean)
        message = self.RE_LOG_PREFIX.sub("", clean, count=1)

        # 1. Server Online detection
        if not is_player_text and ("Done (" in clean or 'For help, type "help"' in clean):
            self._was_online = True
            events.append(ConsoleEvent(event_type="online", raw=clean))

        # Vanilla's fatal start message; modded servers often hang after it instead of exiting. A crash once online is
        # left out: the world may still be saving
        if not is_player_text and (self.RE_START_FAILED.search(clean)
                                   or not self._was_online and message.startswith("This crash report has been saved to: ")):
            events.append(ConsoleEvent(event_type="start_failed", raw=clean))

        # 2. Server Shutdown detection
        if self.RE_STOPPING.match(message):
            events.append(ConsoleEvent(event_type="stopping", raw=clean))

        # 3. Player Join / Leave detection
        join_m = self.RE_PLAYER_JOIN.match(message)
        if join_m:
            self._players.add(join_m.group(1))
            events.append(ConsoleEvent(event_type="player_joined", data=join_m.group(1), raw=clean))
        else:
            leave_m = self.RE_PLAYER_LEAVE.match(message)
            if leave_m:
                self._players.discard(leave_m.group(1))
                events.append(ConsoleEvent(event_type="player_left", data=leave_m.group(1), raw=clean))

        # 4. Tunnel address detection (joinmc.link, ply.gg, etc.)
        if not is_player_text and (".gl.joinmc.link" in clean or ".ply.gg" in clean):
            m_tunnel = self.RE_TUNNEL.search(clean)
            if m_tunnel:
                events.append(ConsoleEvent(event_type="tunnel_detected", data=m_tunnel.group(1), raw=clean))

        # 5. Playit.gg companion link & IP detection
        has_playit_tag = bool(self.RE_PLAYIT_TAG.search(clean) or self.RE_PLAYIT_AGENT_MSG.search(clean))

        if not is_player_text and has_playit_tag:
            if "https://playit.gg/" in clean and ("/claim/" in clean or "/mc/" in clean):
                claim_m = self.RE_PLAYIT_CLAIM.search(clean)
                if claim_m:
                    claim_url = claim_m.group(1)
                    if claim_url not in self._opened_claim_links:
                        self._opened_claim_links.add(claim_url)
                        events.append(ConsoleEvent(event_type="claim_url", data=claim_url, raw=clean))

            if ("playit.gg" in clean or "ply.gg" in clean) and "claim" not in clean and "download" not in clean:
                ip_m = self.RE_PLAYIT_IP.search(clean)
                if ip_m and ip_m.group(1) != "playit.gg":
                    candidate_ip = ip_m.group(1)
                    if candidate_ip != self._last_detected_ip:
                        self._last_detected_ip = candidate_ip
                        events.append(ConsoleEvent(event_type="playit_ip", data=candidate_ip, raw=clean))

        return events
