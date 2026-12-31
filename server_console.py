import os
import re
import time
from collections import deque
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget, QFrame)
from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from server_console_parser import ServerConsoleParser
from server_process_coordinator import ServerProcessCoordinator
from i18n import tx

_RE_ANSI_AND_MC = re.compile(r'\x1b\[[0-9;]*[A-Za-z]|§[0-9a-fk-orA-FK-OR]')
# Purpur puts a 5-second value first; the 1-minute one is group 2 either way
_RE_TPS_OUTPUT = re.compile(r'TPS from last (5s,\s*)?1m,\s*5m,\s*15m:\s*(?(1)\*?[\d.]+,\s*)\*?(\d+(?:\.\d+)?)', re.IGNORECASE)
_RE_TPS_FOLLOWUP = re.compile(r'^(?:Current Memory Usage:|Tick durations|\s*tps<--\[HERE\])', re.IGNORECASE)
_RE_UNKNOWN_CMD = re.compile(r'Unknown(?: or incomplete)? command', re.IGNORECASE)
_RE_BUKKIT_BANNER = re.compile(
    r'This server is running (?:Paper|Purpur|Spigot|CraftBukkit|Pufferfish|Folia)',
    re.IGNORECASE,
)
_RE_CANT_KEEP_UP = re.compile(r"Can't keep up!.*?Running\s+(\d+)\s*ms behind", re.IGNORECASE)
_OVERLOAD_WINDOW_SEC = 300.0


def parse_tps_line(text: str):
    """Extract the 1-minute TPS float from Paper/Purpur/Spigot `tps` output, or None."""
    plain = _RE_ANSI_AND_MC.sub("", text or "").strip()
    m = _RE_TPS_OUTPUT.search(plain)
    if not m:
        return None
    try:
        return float(m.group(2))
    except ValueError:
        return None


def parse_overload_ms(text: str):
    """Extract lag milliseconds from 'Can't keep up! ... Running Nms behind', or None."""
    plain = _RE_ANSI_AND_MC.sub("", text or "").strip()
    m = _RE_CANT_KEEP_UP.search(plain)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


_PLAYER_DIALOG_QSS = """
QDialog {
    background-color: #111322;
    color: #F1F5F9;
    font-family: 'Segoe UI', sans-serif;
}
QLabel {
    color: #CBD5E1;
    font-size: 13px;
    background: transparent;
    border: none;
}
QLineEdit {
    background-color: #0D0E18;
    color: #F1F5F9;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
}
QLineEdit:focus {
    border: 1px solid #22D3EE;
}
QPushButton {
    background-color: #171A2B;
    color: #E2E8F0;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton:hover {
    border: 1px solid #22D3EE;
    color: #F1F5F9;
}
"""


class ServerConsoleMixin:
    def _classify_log(self, text):
        parser = getattr(self, "console_parser", None) or ServerConsoleParser
        return parser.classify_log_level(text)

    def _passes_log_filter(self, text):
        lvl = self._classify_log(text)
        if lvl == "INFO" and not self.chk_info.isChecked():
            return False
        if lvl == "WARN" and not self.chk_warn.isChecked():
            return False
        if lvl == "ERROR" and not self.chk_error.isChecked():
            return False
        search_input = getattr(self, "console_search_input", None)
        if search_input is not None:
            query = search_input.text().strip().lower()
            if query and query not in text.lower():
                return False
        return True

    def _show_lines(self, lines):
        """Add lines to both consoles in one edit: one by one, a mod that logs thousands a second froze the window."""
        for widget in (self.console_output, getattr(self, "mini_console", None)):
            if widget is None or not lines:
                continue
            sb = widget.verticalScrollBar()
            prev_val = sb.value()
            cursor = QTextCursor(widget.document())
            cursor.movePosition(QTextCursor.End)
            cursor.beginEditBlock()
            first = widget.document().isEmpty()
            for text in lines:
                if not first:
                    cursor.insertBlock()
                first = False
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(ServerConsoleParser.line_color(text)))
                cursor.insertText(text, fmt)
            cursor.endEditBlock()
            sb.setValue(sb.maximum() if getattr(self, "_autoscroll_enabled", True) else prev_val)

    def _flush_console(self):
        """Show what log() collected, and keep collecting for a moment if there was anything."""
        lines, self._waiting_lines = list(self._waiting_lines), deque(maxlen=5000)  # console_output shows 5000 at most
        if lines:
            self._show_lines(lines)
            self._flush_timer.start()

    def _schedule_filter_counts(self):
        """Recount at most four times a second: it reads the whole history, and a modpack start logs thousands of lines."""
        timer = getattr(self, "_filter_count_timer", None)
        if timer is None:
            timer = self._filter_count_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(250)
            timer.timeout.connect(self._update_filter_counts)
        if not timer.isActive():
            timer.start()

    def _update_filter_counts(self):
        if not hasattr(self, "chk_info"):
            return
        c_info = c_warn = c_error = 0
        for entry in self.console_parser.history:
            lvl = self._classify_log(entry)
            if lvl == "INFO":
                c_info += 1
            elif lvl == "WARN":
                c_warn += 1
            elif lvl == "ERROR":
                c_error += 1
        lang = getattr(self, "lang", "tr")
        if hasattr(self, "btn_filter_all"):
            self.btn_filter_all.setText(tx("All", "Tümü", lang))
            all_on = self.chk_info.isChecked() and self.chk_warn.isChecked() and self.chk_error.isChecked()
            self.btn_filter_all.blockSignals(True)
            self.btn_filter_all.setChecked(all_on)
            self.btn_filter_all.blockSignals(False)
        self.chk_info.setText(f"INFO {c_info}")
        self.chk_warn.setText(f"WARN {c_warn}")
        self.chk_error.setText(f"ERROR {c_error}")

    def _on_filter_all_clicked(self):
        for attr in ("chk_info", "chk_warn", "chk_error", "mini_chk_info", "mini_chk_warn", "mini_chk_error"):
            w = getattr(self, attr, None)
            if w is not None:
                w.blockSignals(True)
                w.setChecked(True)
                w.blockSignals(False)
        if hasattr(self, "btn_filter_all"):
            self.btn_filter_all.blockSignals(True)
            self.btn_filter_all.setChecked(True)
            self.btn_filter_all.blockSignals(False)
        self._refilter_consoles()

    def _on_autoscroll_toggled(self, enabled):
        self._autoscroll_enabled = bool(enabled)
        lang = getattr(self, "lang", "tr")
        if hasattr(self, "btn_autoscroll"):
            self.btn_autoscroll.setText(
                tx("Scroll: on", "Kaydır: açık", lang)
                if self._autoscroll_enabled
                else tx("Scroll: off", "Kaydır: kapalı", lang)
            )
        if self._autoscroll_enabled:
            for attr in ("console_output", "mini_console"):
                w = getattr(self, attr, None)
                if w is not None and w.verticalScrollBar() is not None:
                    w.verticalScrollBar().setValue(w.verticalScrollBar().maximum())

    def _on_filter_toggled(self, kind, val):
        pairs = {
            "info": (self.chk_info, getattr(self, 'mini_chk_info', None)),
            "warn": (self.chk_warn, getattr(self, 'mini_chk_warn', None)),
            "error": (self.chk_error, getattr(self, 'mini_chk_error', None)),
        }
        for chk in pairs.get(kind, ()):
            if chk and chk.isChecked() != val:
                chk.blockSignals(True)
                chk.setChecked(val)
                chk.blockSignals(False)
        if hasattr(self, "btn_filter_all"):
            all_on = self.chk_info.isChecked() and self.chk_warn.isChecked() and self.chk_error.isChecked()
            self.btn_filter_all.blockSignals(True)
            self.btn_filter_all.setChecked(all_on)
            self.btn_filter_all.blockSignals(False)
        self._refilter_consoles()

    def _refilter_consoles(self):
        if not hasattr(self, 'console_output'):
            return
        self.console_output.clear()
        if hasattr(self, 'mini_console'):
            self.mini_console.clear()
        self._waiting_lines.clear()  # they are in the history too
        self._show_lines([entry for entry in self.console_parser.history if self._passes_log_filter(entry)])

    def _prune_overload_events(self, now=None):
        now = time.monotonic() if now is None else now
        events = getattr(self, "_overload_events", None)
        if not events:
            self._overload_events = []
            return []
        recent = [(ts, ms) for ts, ms in events if (now - ts) <= _OVERLOAD_WINDOW_SEC]
        self._overload_events = recent
        return recent

    def _update_tps_card(self):
        if not hasattr(self, "lbl_card_tps"):
            return
        lang = getattr(self, "lang", "tr")
        recent_overloads = self._prune_overload_events()
        online = bool(getattr(self, "_server_is_online", False))
        tps_val = getattr(self, "_last_tps_value", None)

        if not online:
            status_txt = self.lbl_server_status.text() if hasattr(self, "lbl_server_status") else ""
            if "Başlatılıyor" in status_txt or "Starting" in status_txt:
                sub = tx("Starting...", "Başlatılıyor...", lang)
            else:
                sub = tx("Offline", "Kapalı", lang)
            self.lbl_card_tps.setText("—")
            self.lbl_card_tps_sub.setText(sub)
            self.lbl_card_tps_sub.setStyleSheet(
                "font-family: 'Segoe UI', sans-serif; font-size: 12px; color: #94A3B8; "
                "background: transparent; border: none;"
            )
            return

        if tps_val is not None:
            self.lbl_card_tps.setText(f"{tps_val:.1f}")
            if tps_val >= 18.0:
                sub, color = tx("Smooth", "Akıcı", lang), "#34D399"
            elif tps_val >= 15.0:
                sub, color = tx("Slow", "Yavaş", lang), "#FBBF24"
            else:
                sub, color = tx("Slow", "Yavaş", lang), "#F87171"
        else:
            self.lbl_card_tps.setText("—")
            is_slow = any(ms >= 2000 for _, ms in recent_overloads) or len(recent_overloads) >= 2
            if is_slow:
                sub, color = tx("Slow", "Yavaş", lang), "#FBBF24"
            else:
                sub, color = tx("Smooth", "Akıcı", lang), "#34D399"

        self.lbl_card_tps_sub.setText(sub)
        self.lbl_card_tps_sub.setStyleSheet(
            f"font-family: 'Segoe UI', sans-serif; font-size: 12px; color: {color}; "
            "background: transparent; border: none;"
        )

    def _poll_server_tps(self):
        if not self.is_running() or not getattr(self, "_server_is_online", False):
            if hasattr(self, "_tps_timer") and self._tps_timer.isActive():
                self._tps_timer.stop()
            return
        self._update_tps_card()
        if getattr(self, "_supports_tps_cmd", False):
            self.server_thread.send_command("tps", echo=False)
            self._silent_tps_started_at = time.monotonic()
            self._pending_silent_tps_until = self._silent_tps_started_at + 5.0

    def log(self, text):
        if not hasattr(self, 'console_parser'):
            self.console_parser = ServerConsoleParser()
        if not hasattr(self, 'process_coordinator'):
            self.process_coordinator = ServerProcessCoordinator(parser=self.console_parser)

        text = _RE_ANSI_AND_MC.sub("", text or "")  # Paper/Purpur color their console; raw codes showed up as [38;5;9m
        plain = text.strip()
        if any(m in plain for m in ("All dimensions are saved", "Closing Server")) and not self.console_parser.is_player_text(plain):  # "All chunks are saved" is per dimension
            self._world_saved_since_stop = True  # lets the stop watchdog kill a server that hangs after saving
        now = time.monotonic()
        in_silent_tps = now <= getattr(self, "_pending_silent_tps_until", 0.0)
        if in_silent_tps and getattr(self, "_last_user_cmd_at", 0.0) >= getattr(self, "_silent_tps_started_at", 0.0):  # equal: same clock tick
            in_silent_tps = False  # the user typed a command meanwhile: its reply (even "Unknown command") is theirs

        if _RE_BUKKIT_BANNER.search(plain):
            self._supports_tps_cmd = True

        tps_val = parse_tps_line(plain)
        if tps_val is not None:
            self._supports_tps_cmd = True
            self._last_tps_value = tps_val
            self._update_tps_card()
            if in_silent_tps:
                return

        if in_silent_tps:
            if _RE_TPS_FOLLOWUP.search(plain):
                return
            if _RE_UNKNOWN_CMD.search(plain):
                self._supports_tps_cmd = False
                self._pending_silent_tps_until = 0.0
                self._update_tps_card()
                return

        overload_ms = parse_overload_ms(plain)
        if overload_ms is not None:
            if not hasattr(self, "_overload_events"):
                self._overload_events = []
            self._overload_events.append((now, overload_ms))
            self._update_tps_card()

        events = self.process_coordinator.handle_stdout_line(text)
        self._schedule_filter_counts()

        for ev in events:
            if ev.event_type == "tunnel_detected":
                self._detected_tunnel_addr = ev.data
                self.update_dashboard_cards()
            elif ev.event_type == "online":
                self._server_is_online = True
                if hasattr(self, 'lbl_server_status'):
                    self.lbl_server_status.setText(tx("Online", "Açık", getattr(self, "lang", None)))
                    if hasattr(self, '_sync_status_ui'):
                        self._sync_status_ui()
                    else:
                        self.lbl_server_status.setStyleSheet(
                            "font-family: 'Segoe UI', sans-serif; font-size: 18px; font-weight: 800; "
                            "color: #34D399; background: transparent; border: none;"
                        )
                self._update_tps_card()
                if hasattr(self, "_tps_timer") and self.is_running():
                    if not self._tps_timer.isActive():
                        self._tps_timer.start()
                    if getattr(self, "_supports_tps_cmd", False):
                        self._poll_server_tps()
            elif ev.event_type == "stopping":
                self._user_stopped = True
                if hasattr(self, 'lbl_server_status'):
                    self.lbl_server_status.setText(tx("Stopping...", "Kapatılıyor...", getattr(self, "lang", None)))
                    if hasattr(self, '_sync_status_ui'):
                        self._sync_status_ui()
                    else:
                        self.lbl_server_status.setStyleSheet(
                            "font-family: 'Segoe UI', sans-serif; font-size: 18px; font-weight: 800; "
                            "color: #FBBF24; background: transparent; border: none;"
                        )
                if hasattr(self, 'btn_stop') and self.btn_stop.isEnabled():
                    self.btn_stop.setText(tx("Force Stop", "Kapatmaya Zorla", getattr(self, "lang", None)))
                if hasattr(self, 'btn_restart'):
                    self.btn_restart.setEnabled(False)
                # console/in-game /stop takes this path too, so the save guard starts here as well
                self._world_saved_since_stop = False
                self._stop_requested_at = time.monotonic()
                self._start_stop_watchdog(timeout_ms=10000)
            elif ev.event_type == "world_saved" and getattr(self, "_user_stopped", False):
                # a backup's "save-all flush" prints the same line; only a stopping server may be killed after it
                self._start_stop_watchdog(timeout_ms=3000)

        if not hasattr(self, 'chk_info'):
            self.console_output.appendPlainText(text)
            if hasattr(self, 'mini_console'):
                self.mini_console.appendPlainText(text)
            return

        if not self._passes_log_filter(text):
            return

        self._waiting_lines.append(text)
        if not self._flush_timer.isActive():
            self._flush_console()

    def _send_server_command(self, cmd: str) -> bool:
        clean = (cmd or "").strip()
        if not (clean and self.server_thread and self.server_thread.is_running):
            return False
        if not hasattr(self, "process_coordinator"):
            self.process_coordinator = ServerProcessCoordinator(parser=getattr(self, "console_parser", None))
        if self.process_coordinator._thread is not self.server_thread:
            self.process_coordinator.attach_thread(self.server_thread)
        self.process_coordinator.send_command(clean)
        self._last_user_cmd_at = time.monotonic()
        return True

    def _warn_offline_command(self, cmd):
        if cmd and not (self.server_thread and self.server_thread.is_running):
            self.log(tx("[ERROR] Server is offline; command not sent.", "[HATA] Sunucu kapalı; komut gönderilmedi."))

    def send_command(self):
        cmd = self.cmd_input.text().strip()
        if self._send_server_command(cmd):
            self.cmd_input.clear()
        else:
            self._warn_offline_command(cmd)

    def send_mini_command(self):
        if not hasattr(self, 'mini_cmd_input'):
            return
        cmd = self.mini_cmd_input.text().strip()
        if self._send_server_command(cmd):
            self.mini_cmd_input.clear()
        else:
            self._warn_offline_command(cmd)

    def kick_player_with_confirm(self, player_name: str):
        if not player_name or not self._require_running():
            return
        lang = getattr(self, "lang", "tr")
        reply = QMessageBox.question(
            self,
            tx("Kick Player", "Oyuncuyu At", lang),
            tx(
                f"Kick '{player_name}' from the server?",
                f"'{player_name}' adlı oyuncuyu sunucudan atmak istiyor musunuz?",
                lang,
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self._send_server_command(f"kick {player_name}")

    def _make_player_row_widget(self, name: str, online: bool, is_op: bool, compact: bool = False) -> QWidget:
        lang = getattr(self, "lang", "tr")
        row = QFrame()
        row.setObjectName("OnlinePlayerRow")
        row.setStyleSheet("""
            QFrame#OnlinePlayerRow {
                background-color: #0D0E18;
                border: none;
                border-radius: 8px;
            }
        """ if compact else "QFrame#OnlinePlayerRow { background: transparent; border: none; }")
        r_layout = QHBoxLayout(row)
        r_layout.setContentsMargins(10, 5, 8, 5) if compact else r_layout.setContentsMargins(6, 2, 6, 2)
        r_layout.setSpacing(8)

        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot_color = "#10B981" if online else "#64748B"
        dot.setStyleSheet(f"background-color: {dot_color}; border-radius: 4px; border: none;")
        r_layout.addWidget(dot)

        lbl_name = QLabel(name)
        lbl_name.setStyleSheet(
            f"font-family: 'Segoe UI', sans-serif; font-size: 13px; font-weight: 700; "
            f"color: {'#F1F5F9' if online else '#94A3B8'}; background: transparent; border: none;"
        )
        r_layout.addWidget(lbl_name)

        if is_op:
            lbl_op = QLabel("OP")
            lbl_op.setStyleSheet(
                "font-family: Consolas, monospace; font-size: 10px; font-weight: 700; color: #FBBF24; "
                "background-color: #171A2B; border: 1px solid rgba(251, 191, 36, 0.35); "
                "border-radius: 5px; padding: 1px 6px;"
            )
            r_layout.addWidget(lbl_op)

        if not compact:
            tag = tx("Online", "Çevrimiçi", lang) if online else tx("Offline", "Çevrimdışı", lang)
            lbl_tag = QLabel(tag)
            lbl_tag.setStyleSheet(
                f"font-family: 'Segoe UI', sans-serif; font-size: 11px; "
                f"color: {'#34D399' if online else '#8391A7'}; background: transparent; border: none;"
            )
            r_layout.addWidget(lbl_tag)

        r_layout.addStretch(1)

        if online:
            btn_kick_row = QPushButton(tx("Kick", "At", lang))
            btn_kick_row.setObjectName("PlayerRowKickBtn")
            btn_kick_row.setCursor(Qt.PointingHandCursor)
            btn_kick_row.setFixedHeight(26)
            btn_kick_row.setStyleSheet("""
                QPushButton {
                    background-color: #171A2B;
                    color: #94A3B8;
                    border: 1px solid rgba(255, 255, 255, 0.10);
                    border-radius: 8px;
                    padding: 0 10px;
                    font-family: 'Segoe UI', sans-serif;
                    font-size: 12px;
                    font-weight: 600;
                }
                QPushButton:hover {
                    background-color: rgba(239, 68, 68, 0.14);
                    color: #FCA5A5;
                    border: 1px solid rgba(239, 68, 68, 0.55);
                }
            """)
            btn_kick_row.clicked.connect(lambda checked=False, p=name: self.kick_player_with_confirm(p))
            r_layout.addWidget(btn_kick_row)

        return row

    def _refresh_dashboard_online_players(self, statuses):
        layout = getattr(self, "_dash_players_layout", None)
        if layout is None:
            return
        empty_lbl = getattr(self, "lbl_dash_players_empty", None)
        for i in reversed(range(layout.count())):
            item = layout.itemAt(i)
            w = item.widget() if item else None
            if w is not None and w is not empty_lbl:
                layout.removeWidget(w)
                w.deleteLater()

        online_statuses = [st for st in statuses if st.online]
        if empty_lbl is not None:
            empty_lbl.setVisible(len(online_statuses) == 0)
        for st in online_statuses[:5]:
            layout.addWidget(self._make_player_row_widget(st.name, True, st.op, compact=True))

    def refresh_player_list(self):
        if not hasattr(self, 'online_players'):
            self.online_players = set()

        self.player_list.clear()
        inst = self._get_server_instance()
        statuses = inst.get_player_statuses(getattr(self, "online_players", set()))

        lang = getattr(self, "lang", None)
        online_tag = tx("Online", "Çevrimiçi", lang)
        offline_tag = tx("Offline", "Çevrimdışı", lang)
        for st in statuses:
            tag = online_tag if st.online else offline_tag
            item = QListWidgetItem(f"[{tag}] {st.name}")
            item.setData(Qt.UserRole, st.name)
            item.setSizeHint(QSize(0, 40))
            self.player_list.addItem(item)
            self.player_list.setItemWidget(item, self._make_player_row_widget(st.name, st.online, st.op, compact=False))

        self._refresh_dashboard_online_players(statuses)

        # Update header
        if hasattr(self, 'lbl_online_count'):
            self.lbl_online_count.setText(tx("Online", "Çevrimiçi") + f": {len(self.online_players)}")
        self.update_dashboard_cards()

    def on_player_joined(self, name):
        if not hasattr(self, 'online_players'):
            self.online_players = set()
        self.online_players.add(name)
        self.refresh_player_list()

    def on_player_left(self, name):
        if not hasattr(self, 'online_players'):
            self.online_players = set()
        if name in self.online_players:
            self.online_players.remove(name)
        self.refresh_player_list()

    def _require_running(self) -> bool:
        if self.server_thread and self.server_thread.is_running:
            return True
        QMessageBox.information(self, tx("Server offline", "Sunucu kapalı"),
                                tx("Start the server first to use this.", "Bunu kullanmak için önce sunucuyu başlatın."))
        return False

    def _selected_player_name(self):
        selected = self.player_list.currentItem()
        player_name = selected.data(Qt.UserRole) if selected else None
        if selected and not player_name:
            match = re.search(r'(?:\[[^\]]+\]|[🟢⚪])\s+([^\s]+)', selected.text())
            player_name = match.group(1) if match else None
        if not player_name:
            QMessageBox.information(self, tx("No player selected", "Oyuncu seçilmedi"),
                                    tx("Select a player in the list first.", "Önce listeden bir oyuncu seçin."))
        return player_name

    def toggle_op_player(self):
        player_name = self._selected_player_name()
        if not player_name or not self._require_running():
            return
        is_op = self._get_server_instance().is_player_op(player_name)
        self._send_server_command(f"{'deop' if is_op else 'op'} {player_name}")
        QTimer.singleShot(1500, self, self.refresh_player_list)  # ops.json is rewritten by the server, not watched
        if not is_op:
            self._check_saved_id("ops.json", player_name)

    def _check_saved_id(self, file_name: str, player_name: str) -> None:
        inst = self._get_server_instance()

        def check():
            if inst.has_paid_account_id(file_name, player_name):
                self.log(tx(f"[WARNING] This has no effect on {player_name}: the server saved the id of the paid account with that name. "
                            "Do it again while the player is online.",
                            f"[UYARI] Bu işlem {player_name} için etkili olmadı: sunucu, bu adı taşıyan orijinal hesabın kimliğini kaydetti. "
                            "Oyuncu çevrimiçiyken yeniden yap."))
        QTimer.singleShot(3000, self, check)  # the server asks Mojang first

    def open_whitelist(self):
        if not self.server_dir or not os.path.isdir(self.server_dir):
            self.log(tx("[ERROR] Please select or create a server first.", "[HATA] Lütfen önce bir sunucu seçin veya oluşturun."))
            return
        inst = self._get_server_instance()
        offline_mode = not inst.read_properties().online_mode
        dialog = QDialog(self)
        dialog.setWindowTitle(tx("Whitelist", "Beyaz Liste"))
        dialog.setStyleSheet(_PLAYER_DIALOG_QSS)
        dialog.setMinimumWidth(420)
        layout = QVBoxLayout(dialog)
        layout.setSpacing(8)

        chk_on = QCheckBox(tx("Only players in this list can join", "Yalnızca bu listedeki oyuncular girebilsin"))
        chk_on.setChecked(inst.is_whitelist_on())
        layout.addWidget(chk_on)
        hint = QLabel()
        hint.setWordWrap(True)
        layout.addWidget(hint)
        names = QListWidget()
        names.setAccessibleName(tx("Players in the whitelist", "Beyaz listedeki oyuncular"))
        layout.addWidget(names, 1)
        add_row = QHBoxLayout()
        name_input = QLineEdit()
        name_input.setPlaceholderText(tx("Player name", "Oyuncu adı"))
        btn_add = QPushButton(tx("Add", "Ekle"))
        btn_remove = QPushButton(tx("Remove", "Çıkar"))
        for widget, stretch in ((name_input, 1), (btn_add, 0), (btn_remove, 0)):
            add_row.addWidget(widget, stretch)
        layout.addLayout(add_row)
        btn_close = QPushButton(tx("Close", "Kapat"))
        btn_close.clicked.connect(dialog.accept)
        for btn in (btn_add, btn_remove, btn_close):
            btn.setAutoDefault(False)  # Enter in the name field adds the player, it must not close the window
        layout.addWidget(btn_close)

        def refresh():
            names.clear()
            names.addItems(sorted((e["name"] for e in inst.read_whitelist()), key=str.lower))
            btn_remove.setEnabled(False)
            if not names.count():
                text = tx("The list is empty: while it is on, only OPs can join.",
                          "Liste boş: açıkken OP'ler dışında kimse giremez.")
            elif offline_mode:
                text = tx("Names must match exactly, including capital letters. This server accepts any name, so share the "
                          "address and the names only with people you trust.",
                          "Adlar büyük/küçük harfine kadar aynı olmalı. Sunucu her adı kabul ettiği için adresi ve listedeki "
                          "adları yalnızca güvendiğin kişilerle paylaş.")
            else:
                text = tx("Only these accounts can join.", "Yalnızca bu hesaplar girebilir.")
            hint.setText(text)

        def attempt(action):
            try:
                action()
                refresh()
            except (OSError, ValueError) as e:
                QMessageBox.warning(dialog, tx("Whitelist", "Beyaz Liste"),
                                    tx(f"The whitelist could not be read or saved: {e}", f"Beyaz liste okunamadı ya da kaydedilemedi: {e}"))

        def edit(**change):
            inst.change_whitelist(**change)
            self._send_server_command("whitelist reload")

        def add():
            name = name_input.text().strip()
            if not re.fullmatch(r"[A-Za-z0-9_.]{1,16}", name):
                hint.setText(tx("Type a player name: at most 16 letters, digits or _.",
                                "Bir oyuncu adı yaz: en fazla 16 harf (Türkçe harf olmaz), rakam ya da _."))
                return
            if offline_mode:
                attempt(lambda: edit(add=name))
            elif self._require_running():  # the server looks up the account
                self._send_server_command(f"whitelist add {name}")
                QTimer.singleShot(2000, dialog, lambda: attempt(lambda: None))
            else:
                return
            name_input.clear()

        def toggle(on):
            if not self._send_server_command(f"whitelist {'on' if on else 'off'}"):
                attempt(lambda: inst.set_whitelist_on(on))

        chk_on.toggled.connect(toggle)
        btn_add.clicked.connect(lambda checked=False: add())
        name_input.returnPressed.connect(add)
        names.itemSelectionChanged.connect(lambda: btn_remove.setEnabled(bool(names.selectedItems())))
        btn_remove.clicked.connect(lambda checked=False: attempt(lambda: edit(remove=names.currentItem().text())))
        attempt(lambda: None)
        dialog.exec()

    def send_message_to_player(self):
        player_name = self._selected_player_name()
        if not player_name or not self._require_running():
            return

        # Özel bir diyalog penceresi oluşturalım ki hem gönderen ismini hem mesajı tek seferde sorabilelim.
        dialog = QDialog(self)
        dialog.setWindowTitle(tx("Send Private Message", "Özel Mesaj Gönder"))
        dialog.setStyleSheet(_PLAYER_DIALOG_QSS)
        layout = QVBoxLayout(dialog)
        layout.setSpacing(8)

        layout.addWidget(QLabel(tx("Sender Name (e.g. Admin, Owner, System):", "Gönderen İsmi (Örn: Yönetici, Kurucu, Sistem):")))
        sender_input = QLineEdit(tx("Admin", "Yönetici"))
        layout.addWidget(sender_input)

        layout.addWidget(QLabel(tx(f"Message to {player_name}:", f"{player_name} adlı oyuncuya mesajınız:")))
        msg_input = QLineEdit()
        layout.addWidget(msg_input)

        btn_layout = QHBoxLayout()
        btn_ok = QPushButton(tx("Send", "Gönder"))
        btn_cancel = QPushButton(tx("Cancel", "İptal"))
        btn_ok.clicked.connect(dialog.accept)
        btn_cancel.clicked.connect(dialog.reject)
        btn_layout.addWidget(btn_ok)
        btn_layout.addWidget(btn_cancel)
        layout.addLayout(btn_layout)

        if dialog.exec() == QDialog.Accepted:
            sender = sender_input.text().strip() or (tx("System", "Sistem"))
            msg = msg_input.text().strip()
            if msg:
                import json
                # newlines would split the console command; json.dumps escapes quotes and backslashes
                safe_sender = sender.replace('\r', '').replace('\n', '')
                safe_msg = msg.replace('\r', '').replace('\n', '')
                payload = ["", {"text": f"[{safe_sender}] ", "color": "aqua", "bold": True},
                           {"text": safe_msg, "color": "yellow", "bold": False}]
                cmd = f"tellraw {player_name} {json.dumps(payload, ensure_ascii=True)}"
                self._send_server_command(cmd)

    def execute_player_command(self, cmd_prefix):
        player_name = self._selected_player_name()
        if not player_name or not self._require_running():
            return
        if cmd_prefix == "kick":
            self.kick_player_with_confirm(player_name)
            return
        if cmd_prefix == "ban":
            reply = QMessageBox.question(
                self, tx("Ban Player", "Oyuncuyu Yasakla"),
                tx(f"Ban '{player_name}' from the server? They can't rejoin until pardoned.",
                   f"'{player_name}' sunucudan yasaklansın mı? Affedilene kadar geri giremez."),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply != QMessageBox.Yes:
                return
        self._send_server_command(f"{cmd_prefix} {player_name}")
        if cmd_prefix == "ban":
            self._check_saved_id("banned-players.json", player_name)
