import re
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidgetItem, QPushButton, QVBoxLayout
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from server_console_parser import ServerConsoleParser
from server_process_coordinator import ServerProcessCoordinator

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
        return True

    def _format_log_html(self, text):
        parser = getattr(self, "console_parser", None) or ServerConsoleParser
        return parser.format_html(text)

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
        self._refilter_consoles()

    def _refilter_consoles(self):
        if not hasattr(self, 'console_output'):
            return
        self.console_output.clear()
        if hasattr(self, 'mini_console'):
            self.mini_console.clear()
        for entry in getattr(self, '_log_history', []):
            if self._passes_log_filter(entry):
                colored_html = self._format_log_html(entry)
                self.console_output.appendHtml(colored_html)
                if hasattr(self, 'mini_console'):
                    self.mini_console.appendHtml(colored_html)

    def log(self, text):
        if not hasattr(self, 'console_parser'):
            self.console_parser = ServerConsoleParser()
        if not hasattr(self, 'process_coordinator'):
            self.process_coordinator = ServerProcessCoordinator(parser=self.console_parser)
        events = self.process_coordinator.handle_stdout_line(text)
        self._log_history = self.console_parser.history

        for ev in events:
            if ev.event_type == "tunnel_detected":
                self._detected_tunnel_addr = ev.data
                self.update_dashboard_cards()
            elif ev.event_type == "online":
                if hasattr(self, 'lbl_server_status'):
                    en = getattr(self, "lang", "tr") == "en"
                    self.lbl_server_status.setText("🟢 Status: Online" if en else "🟢 Durum: Açık (Çevrimiçi)")
                    self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #2E8B57; margin-top: 10px; margin-bottom: 10px;")
            elif ev.event_type == "stopping":
                en = getattr(self, "lang", "tr") == "en"
                self._user_stopped = True
                if hasattr(self, 'lbl_server_status'):
                    self.lbl_server_status.setText("🟡 Status: Stopping..." if en else "🟡 Durum: Kapatılıyor...")
                    self.lbl_server_status.setStyleSheet("font-size: 16px; font-weight: bold; color: #DAA520; margin-top: 10px; margin-bottom: 10px;")
                if hasattr(self, 'btn_stop') and self.btn_stop.isEnabled():
                    self.btn_stop.setText("Force Stop" if en else "Kapatmaya Zorla")
                self._start_stop_watchdog(timeout_ms=10000)
            elif ev.event_type == "world_saved":
                self._start_stop_watchdog(timeout_ms=3000)

        if not hasattr(self, 'chk_info'):
            self.console_output.appendPlainText(text)
            if hasattr(self, 'mini_console'):
                self.mini_console.appendPlainText(text)
            return

        if not self._passes_log_filter(text):
            return

        colored_html = self.console_parser.format_html(text)
        self.console_output.appendHtml(colored_html)
        if hasattr(self, 'mini_console'):
            self.mini_console.appendHtml(colored_html)

    def send_command(self):
        cmd = self.cmd_input.text().strip()
        if cmd and self.server_thread and self.server_thread.is_running:
            if not hasattr(self, "process_coordinator"):
                self.process_coordinator = ServerProcessCoordinator(parser=getattr(self, "console_parser", None))
            if self.process_coordinator._thread is not self.server_thread:
                self.process_coordinator.attach_thread(self.server_thread)
            self.process_coordinator.send_command(cmd)
            self.cmd_input.clear()

    def send_mini_command(self):
        if not hasattr(self, 'mini_cmd_input'):
            return
        cmd = self.mini_cmd_input.text().strip()
        if cmd and self.server_thread and self.server_thread.is_running:
            if not hasattr(self, "process_coordinator"):
                self.process_coordinator = ServerProcessCoordinator(parser=getattr(self, "console_parser", None))
            if self.process_coordinator._thread is not self.server_thread:
                self.process_coordinator.attach_thread(self.server_thread)
            self.process_coordinator.send_command(cmd)
            self.mini_cmd_input.clear()

    def refresh_player_list(self):
        en = getattr(self, "lang", "tr") == "en"
        if not hasattr(self, 'online_players'):
            self.online_players = set()
            
        self.player_list.clear()
        inst = self._get_server_instance()
        statuses = inst.get_player_statuses(getattr(self, "online_players", set()))

        online_tag = "Online" if en else "Çevrimiçi"
        offline_tag = "Offline" if en else "Çevrimdışı"
        for st in statuses:
            tag = online_tag if st.online else offline_tag
            item = QListWidgetItem(f"[{tag}] {st.name}")
            item.setData(Qt.UserRole, st.name)
            item.setForeground(QColor("#2E8B57") if st.online else QColor("#AAAAAA"))
            self.player_list.addItem(item)
            
        # Update header
        if hasattr(self, 'lbl_online_count'):
            self.lbl_online_count.setText(f"Online: {len(self.online_players)}")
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

    def toggle_op_player(self):
        selected = self.player_list.currentItem()
        if not selected:
            return
        
        player_name = selected.data(Qt.UserRole)
        if not player_name:
            import re
            match = re.search(r'(?:\[[^\]]+\]|[🟢⚪])\s+([^\s]+)', selected.text())
            if not match:
                return
            player_name = match.group(1)
        if self.server_thread and self.server_thread.is_running:
            is_op = self._get_server_instance().is_player_op(player_name)
            if is_op:
                self.server_thread.send_command(f"deop {player_name}")
            else:
                self.server_thread.send_command(f"op {player_name}")

    def send_message_to_player(self):
        en = getattr(self, "lang", "tr") == "en"
        selected = self.player_list.currentItem()
        if not selected:
            return
            
        player_name = selected.data(Qt.UserRole)
        if not player_name:
            import re
            match = re.search(r'(?:\[[^\]]+\]|[🟢⚪])\s+([^\s]+)', selected.text())
            if not match:
                return
            player_name = match.group(1)
        
        if not (self.server_thread and self.server_thread.is_running):
            self.log("[ERROR] Cannot send messages while server is offline." if en else "[HATA] Sunucu kapalıyken mesaj gönderemezsiniz.")
            return
            
        from PySide6.QtWidgets import QInputDialog, QDialog, QVBoxLayout, QLabel, QLineEdit, QPushButton, QHBoxLayout
        
        # Özel bir diyalog penceresi oluşturalım ki hem gönderen ismini hem mesajı tek seferde sorabilelim.
        dialog = QDialog(self)
        dialog.setWindowTitle("Send Private Message" if en else "Özel Mesaj Gönder")
        layout = QVBoxLayout(dialog)
        
        layout.addWidget(QLabel("Sender Name (e.g. Admin, Owner, System):" if en else "Gönderen İsmi (Örn: Yönetici, Kurucu, Sistem):"))
        sender_input = QLineEdit("Admin" if en else "Yönetici")
        layout.addWidget(sender_input)
        
        layout.addWidget(QLabel(f"Message to {player_name}:" if en else f"{player_name} adlı oyuncuya mesajınız:"))
        msg_input = QLineEdit()
        layout.addWidget(msg_input)
        
        btn_layout = QHBoxLayout()
        btn_ok = QPushButton("Send" if en else "Gönder")
        btn_cancel = QPushButton("Cancel" if en else "İptal")
        btn_ok.clicked.connect(dialog.accept)
        btn_cancel.clicked.connect(dialog.reject)
        btn_layout.addWidget(btn_ok)
        btn_layout.addWidget(btn_cancel)
        layout.addLayout(btn_layout)
        
        if dialog.exec() == QDialog.Accepted:
            sender = sender_input.text().strip() or ("System" if en else "Sistem")
            msg = msg_input.text().strip()
            if msg:
                # Strip newlines and escape quotes to prevent console command injection
                safe_sender = sender.replace('\r', '').replace('\n', '').replace('"', '\\"')
                safe_msg = msg.replace('\r', '').replace('\n', '').replace('"', '\\"')
                
                # tellraw command for colored and formatted chat message
                cmd = f'tellraw {player_name} ["", {{"text":"[{safe_sender}] ","color":"aqua","bold":true}}, {{"text":"{safe_msg}","color":"yellow","bold":false}}]'
                self.server_thread.send_command(cmd)

    def execute_player_command(self, cmd_prefix):
        selected = self.player_list.currentItem()
        if not selected:
            return
        
        player_name = selected.data(Qt.UserRole)
        if not player_name:
            import re
            match = re.search(r'(?:\[[^\]]+\]|[🟢⚪])\s+([^\s]+)', selected.text())
            if not match:
                return
            player_name = match.group(1)
        
        if self.server_thread and self.server_thread.is_running:
            self.server_thread.send_command(f"{cmd_prefix} {player_name}")
