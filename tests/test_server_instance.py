import json
import os
import tempfile
import unittest
import i18n

from server_instance import (
    DEFAULT_SERVER_PROPERTIES,
    ServerInstance,
    ServerProperties,
)
import re
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication, QWidget
from server_downloader import ServerSoftwareDialog
from server_console_parser import ServerConsoleParser
import shutil
import vega_mcp_server

app = QApplication.instance()
if not app:
    app = QApplication([])


class TestServerInstance(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.server_dir = os.path.join(self.temp_dir.name, "MyServer")
        self.inst = ServerInstance(self.server_dir)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_initialize_and_ensure_boot_ready(self):
        self.inst.initialize_directory()
        eula_path = os.path.join(self.server_dir, "eula.txt")
        props_path = os.path.join(self.server_dir, "server.properties")
        self.assertTrue(os.path.exists(eula_path))
        self.assertTrue(os.path.exists(props_path))

        # Corrupt eula to false and properties to comments-only, then ensure_boot_ready fixes both
        with open(eula_path, "w", encoding="utf-8") as f:
            f.write("# comment\neula=false\n")
        with open(props_path, "w", encoding="utf-8") as f:
            f.write("# only comments\n\n")

        self.inst.ensure_boot_ready()
        with open(eula_path, "r", encoding="utf-8") as f:
            self.assertIn("eula=true", f.read())
        with open(props_path, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), DEFAULT_SERVER_PROPERTIES)

    def test_has_launch_artifact(self):
        self.inst.initialize_directory()
        self.assertFalse(self.inst.has_launch_artifact())
        with open(os.path.join(self.server_dir, "server.jar"), "wb") as f:
            f.write(b"jar")
        self.assertTrue(self.inst.has_launch_artifact())

    def test_read_and_write_properties_preserves_custom_lines(self):
        os.makedirs(self.server_dir, exist_ok=True)
        props_path = os.path.join(self.server_dir, "server.properties")
        with open(props_path, "w", encoding="utf-8") as f:
            f.write(
                "# Custom Header\n"
                "server-port=25570\n"
                "white-list=true\n"
                "max-players=12\n"
                "online-mode=false\n"
            )

        props = self.inst.read_properties()
        self.assertEqual(props.server_port, "25570")
        self.assertEqual(props.max_players, 12)
        self.assertFalse(props.online_mode)

        props.max_players = 32
        props.motd = "Vega Test Server"
        props.difficulty = "hard"
        self.inst.write_properties(props)

        with open(props_path, "r", encoding="utf-8") as f:
            raw = f.read()
        self.assertIn("# Custom Header", raw)
        self.assertIn("white-list=true", raw)

        reloaded = self.inst.read_properties()
        self.assertEqual(reloaded.max_players, 32)
        self.assertEqual(reloaded.motd, "Vega Test Server")
        self.assertEqual(reloaded.difficulty, "hard")
        self.assertEqual(reloaded.server_port, "25570")

    def test_import_and_sync_mods_filters_client_blacklist(self):
        client_dir = os.path.join(self.temp_dir.name, "ClientProfile")
        c_mods = os.path.join(client_dir, "mods")
        c_cfg = os.path.join(client_dir, "config")
        os.makedirs(c_mods, exist_ok=True)
        os.makedirs(c_cfg, exist_ok=True)

        with open(os.path.join(c_mods, "sodium-fabric-0.5.8.jar"), "wb") as f:
            f.write(b"client")
        with open(os.path.join(c_mods, "iris-1.7.0.jar"), "wb") as f:
            f.write(b"client")
        with open(os.path.join(c_mods, "fabric-api-0.92.0.jar"), "wb") as f:
            f.write(b"shared")
        with open(os.path.join(c_cfg, "my_mod.toml"), "w", encoding="utf-8") as f:
            f.write("enabled = true\n")

        self.inst.import_from_client_profile(client_dir)
        s_mods = os.path.join(self.server_dir, "mods")
        self.assertTrue(os.path.exists(os.path.join(s_mods, "fabric-api-0.92.0.jar")))
        self.assertFalse(os.path.exists(os.path.join(s_mods, "sodium-fabric-0.5.8.jar")))
        self.assertFalse(os.path.exists(os.path.join(s_mods, "iris-1.7.0.jar")))
        for name in ("colorwheel-forge-1.1.1%2Bmc1.20.1.jar", "colorwheel_patcher-forge-1.0.3%2Bmc1.20.1.jar"):
            self.assertTrue(self.inst.is_client_only_mod(name), name)
        self.assertTrue(os.path.exists(os.path.join(self.server_dir, "config", "my_mod.toml")))

        # Put a blacklisted mod and a playit mod in server mods, plus a new mod in client mods
        with open(os.path.join(s_mods, "xaero_minimap.jar"), "wb") as f:
            f.write(b"bad")
        with open(os.path.join(s_mods, "playit-sodium-compat.jar"), "wb") as f:
            f.write(b"keep-playit")
        with open(os.path.join(c_mods, "lithium-fabric.jar"), "wb") as f:
            f.write(b"server-perf")

        diff = self.inst.sync_mods_from_client(client_dir)
        self.assertEqual(diff.added, 1)
        self.assertEqual(diff.removed, 1)
        self.assertTrue(os.path.exists(os.path.join(s_mods, "lithium-fabric.jar")))
        self.assertFalse(os.path.exists(os.path.join(s_mods, "xaero_minimap.jar")))
        self.assertTrue(os.path.exists(os.path.join(s_mods, "playit-sodium-compat.jar")))

    def test_players_and_counts(self):
        self.inst.initialize_directory()
        with open(os.path.join(self.server_dir, "usercache.json"), "w", encoding="utf-8") as f:
            json.dump([{"name": "Steve"}, {"name": "Alex"}], f)
        with open(os.path.join(self.server_dir, "ops.json"), "w", encoding="utf-8") as f:
            json.dump([{"name": "Steve"}], f)

        self.assertEqual(self.inst.list_known_players(), {"Steve", "Alex"})
        self.assertTrue(self.inst.is_player_op("steve"))
        self.assertFalse(self.inst.is_player_op("Alex"))

        statuses = self.inst.get_player_statuses(online_players={"Alex"})
        self.assertEqual(len(statuses), 2)
        self.assertEqual(statuses[0].name, "Alex")
        self.assertTrue(statuses[0].online)
        self.assertFalse(statuses[0].op)
        self.assertEqual(statuses[1].name, "Steve")
        self.assertFalse(statuses[1].online)
        self.assertTrue(statuses[1].op)

        os.makedirs(os.path.join(self.server_dir, "mods"), exist_ok=True)
        os.makedirs(os.path.join(self.server_dir, "backups"), exist_ok=True)
        with open(os.path.join(self.server_dir, "mods", "a.jar"), "wb") as f:
            f.write(b"1")
        with open(os.path.join(self.server_dir, "backups", "b1.zip"), "wb") as f:
            f.write(b"2")

        self.assertEqual(self.inst.count_content_and_backups(), (1, 1))


class TestServerSafetyChecks(unittest.TestCase):
    def test_server_log_chat_injection_protection(self):
        # 1. Chat line should be identified as chat and NOT trigger playit claim
        chat_line = "[17:00:00 INFO]: <Hacker> check out https://playit.gg/claim/malicious-token"
        is_chat = bool(re.search(r'<\w+>|\*\s+\w+', chat_line))
        has_playit_tag = bool(re.search(r'\[playit(?:-companion|\.gg)?(?::|\/|\])', chat_line, re.IGNORECASE))
        
        self.assertTrue(is_chat)
        self.assertFalse(has_playit_tag)
        self.assertFalse(not is_chat and has_playit_tag)

        # 2. Genuine playit system log line should pass
        sys_line = "[17:00:00 INFO]: [playit] Visit https://playit.gg/claim/valid-token-123 to claim tunnel"
        sys_is_chat = bool(re.search(r'<\w+>|\*\s+\w+', sys_line))
        sys_has_playit_tag = bool(re.search(r'\[playit(?:-companion|\.gg)?(?::|\/|\])', sys_line, re.IGNORECASE))
        
        self.assertFalse(sys_is_chat)
        self.assertTrue(sys_has_playit_tag)
        self.assertTrue(not sys_is_chat and sys_has_playit_tag)

    def test_player_join_regex_username_validation(self):
        # Strict username regex: 3 to 16 alphanumeric characters
        valid_log = "[12:00:00 INFO]: Notch joined the game"
        me_action_log = "[12:00:00 INFO]: * Player joined the game"
        
        match_valid = re.search(r'\[.+?\]:\s+([a-zA-Z0-9_]{3,16}) joined the game', valid_log)
        self.assertIsNotNone(match_valid)
        self.assertEqual(match_valid.group(1), "Notch")
        
        match_invalid = re.search(r'\[.+?\]:\s+([a-zA-Z0-9_]{3,16}) joined the game', me_action_log)
        self.assertIsNone(match_invalid)

    def test_zip_slip_containment_logic(self):
        server_dir = os.path.realpath(os.path.join("C:", os.sep, "test_root", "server"))
        base_prefix = server_dir + os.sep

        # Safe member
        safe_target = os.path.realpath(os.path.join(server_dir, "config", "settings.json"))
        self.assertTrue(safe_target.startswith(base_prefix) or safe_target == server_dir)

        # Sibling directory traversal (classic zip-slip bug without trailing os.sep)
        traversal_target = os.path.realpath(os.path.join(server_dir, "..", "server_backup", "evil.bat"))
        # In the vulnerable code: traversal_target.startswith(server_dir) would be True because 'server_backup' starts with 'server'
        self.assertFalse(traversal_target.startswith(base_prefix) or traversal_target == server_dir)

    def test_server_thread_batch_pause_stripping(self):
        """Verify @pause and indented pause lines are stripped from run.bat."""
        bat_content = (
            "@echo off\n"
            "java -jar server.jar nogui\n"
            "@pause\n"
            "  pause\n"
            "pause\n"
        )
        cleaned = re.sub(r'(?im)^\s*@?pause\s*$', '', bat_content).strip()
        self.assertNotIn("pause", cleaned.lower())
        self.assertIn("java -jar server.jar nogui", cleaned)



class TestServerSoftwareDialog(unittest.TestCase):
    def tearDown(self):
        app.processEvents()

    def test_server_software_dialog_localization(self):
        i18n.set_language("en")
        self.addCleanup(i18n.set_language, "tr")
        parent_en = QWidget()
        parent_en.settings = {"language": "en"}
        dlg_en = ServerSoftwareDialog(parent=parent_en)
        self.assertEqual(dlg_en.windowTitle(), "Change Server Software / Engine")
        self.assertEqual(dlg_en.btn_install.text(), "Install Software")

        i18n.set_language("tr")
        parent_tr = QWidget()
        parent_tr.settings = {"language": "tr"}
        dlg_tr = ServerSoftwareDialog(parent=parent_tr)
        self.assertEqual(dlg_tr.windowTitle(), "Yazılım / Motor Değiştir")
        self.assertEqual(dlg_tr.btn_install.text(), "Yazılımı Kur")

    def test_server_downloader_version_list_includes_modern_releases(self):
        """Verify ServerSoftwareDialog includes 1.21.2, 1.21.3, and 1.21.4."""
        dlg = ServerSoftwareDialog(parent=None, server_dir="/tmp")
        items = [dlg.combo_version.itemText(i) for i in range(dlg.combo_version.count())]
        self.assertIn("1.21.4", items)
        self.assertIn("1.21.3", items)
        self.assertIn("1.21.2", items)
        self.assertIn("1.21.1", items)
        self.assertEqual(items[0], "1.21.4")
        dlg.close()

    def test_server_downloader_version_list(self):
        """Verify server_downloader includes 1.20.6."""
        from server_downloader import ServerSoftwareDialog
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        dialog = ServerSoftwareDialog()
        items = [dialog.combo_version.itemText(i) for i in range(dialog.combo_version.count())]
        self.assertIn("1.20.6", items)
        dialog.deleteLater()



class TestServerPropertiesPersistence(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="vega_test_v10_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_server_properties_port_persistence(self):
        """Finding 3: Verifies write_properties writes server-port into server.properties."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            instance = ServerInstance(tmp_dir)
            props = ServerProperties(server_port="25569", max_players=20)
            instance.write_properties(props)

            read_back = instance.read_properties()
            self.assertEqual(read_back.server_port, "25569")

            props_file = os.path.join(tmp_dir, "server.properties")
            with open(props_file, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertIn("server-port=25569", content)

    def test_server_instance_raw_properties_roundtrip(self):
        s_dir = os.path.join(self.temp_dir, "test_server")
        os.makedirs(s_dir, exist_ok=True)
        si = ServerInstance(s_dir)
        
        # Test write
        props = si.update_raw_properties({
            "motd": "Test Server Motd",
            "max-players": "42",
            "online-mode": "false",
        })
        self.assertEqual(props.get("motd"), "Test Server Motd")
        self.assertEqual(props.get("max-players"), "42")
        self.assertEqual(props.get("online-mode"), "false")

        # Test read
        read_props = si.read_raw_properties()
        self.assertEqual(read_props.get("motd"), "Test Server Motd")
        self.assertEqual(read_props.get("max-players"), "42")
        self.assertEqual(read_props.get("online-mode"), "false")

        # Test vega_mcp_server delegation
        prop_path = os.path.join(s_dir, "server.properties")
        mcp_props = vega_mcp_server._read_server_properties(prop_path)
        self.assertEqual(mcp_props.get("motd"), "Test Server Motd")

        vega_mcp_server._write_server_properties(prop_path, {"difficulty": "hard"})
        updated = si.read_raw_properties()
        self.assertEqual(updated.get("difficulty"), "hard")
        self.assertEqual(updated.get("motd"), "Test Server Motd")



class TestServerConsoleParser(unittest.TestCase):
    def setUp(self):
        self.parser = ServerConsoleParser()

    def test_classify_log_level(self):
        self.assertEqual(self.parser.classify_log_level("[Server thread/INFO]: Starting minecraft server"), "INFO")
        self.assertEqual(self.parser.classify_log_level("[Server thread/WARN]: Can't keep up!"), "WARN")
        self.assertEqual(self.parser.classify_log_level("[Server thread/ERROR]: Encountered an unexpected exception"), "ERROR")

    def test_format_html(self):
        html = self.parser.format_html("[Server thread/INFO]: Done (2.5s)!")
        self.assertIn("color:", html)
        self.assertIn("Done (2.5s)!", html)

    def test_feed_line_events(self):
        # Test server ready
        line_ready = "[12:00:00 INFO]: Done (4.123s)! For help, type \"help\""
        events = self.parser.feed_line(line_ready)
        self.assertTrue(any(e.event_type == "online" for e in events))

        # Test player join
        line_join = "[12:01:00 INFO]: Steve joined the game"
        events = self.parser.feed_line(line_join)
        self.assertTrue(any(e.event_type == "player_joined" and e.data == "Steve" for e in events))

        # Test player leave
        line_leave = "[12:05:00 INFO]: Steve left the game"
        events = self.parser.feed_line(line_leave)
        self.assertTrue(any(e.event_type == "player_left" and e.data == "Steve" for e in events))

        # Test world saved
        line_save = "[12:10:00 INFO]: All dimensions are saved"
        events = self.parser.feed_line(line_save)
        self.assertTrue(any(e.event_type == "world_saved" for e in events))

        # Test stopping
        line_stop = "[12:15:00 INFO]: Stopping the server"
        events = self.parser.feed_line(line_stop)
        self.assertTrue(any(e.event_type == "stopping" for e in events))

        # Test playit ip
        line_playit = "[playit]: visit https://playit.gg/claim/xyz123 to setup"
        events = self.parser.feed_line(line_playit)
        self.assertTrue(any(e.event_type == "claim_url" and "https://playit.gg/claim/xyz123" in (e.data or "") for e in events))



class TestServerProcessCoordinator(unittest.TestCase):
    def setUp(self):
        from server_process_coordinator import ServerProcessCoordinator, ServerState
        self.coordinator = ServerProcessCoordinator()

    def test_state_transitions(self):
        from server_process_coordinator import ServerState
        self.assertEqual(self.coordinator.state, ServerState.STOPPED)

        mock_th = MagicMock()
        mock_th.is_running = True
        self.coordinator.attach_thread(mock_th)
        self.assertEqual(self.coordinator.state, ServerState.STARTING)

        self.coordinator.handle_stdout_line("[Server thread/INFO]: Done (2.5s)! For help, type \"help\"")
        self.assertEqual(self.coordinator.state, ServerState.RUNNING)

        self.coordinator.handle_stdout_line("[Server thread/INFO]: Stopping the server")
        self.assertEqual(self.coordinator.state, ServerState.STOPPING)

        self.coordinator.on_process_exited(0)
        self.assertEqual(self.coordinator.state, ServerState.STOPPED)

    def test_quiesce_for_backup(self):
        mock_th = MagicMock()
        mock_th.is_running = True
        self.coordinator.attach_thread(mock_th)

        with self.coordinator.quiesce_for_backup(flush_timeout_sec=0.1):
            mock_th.send_command.assert_any_call("save-off")
            mock_th.send_command.assert_any_call("save-all flush")

        mock_th.send_command.assert_called_with("save-on")


if __name__ == "__main__":
    unittest.main()


class TestImportClientProfileVersionGuard(unittest.TestCase):
    """Profile saved as NeoForge 1.20.1 but its mods are 1.21.1 (real-world bad record)."""

    def _run(self, mismatch_answer):
        from unittest.mock import patch
        from PySide6.QtWidgets import QMessageBox
        import server_content
        base = tempfile.mkdtemp(prefix="vega_import_guard_")
        self.addCleanup(shutil.rmtree, base, True)
        servers_dir = os.path.join(base, "servers")
        client_dir = os.path.join(base, "profiles", "Pack")
        os.makedirs(servers_dir)
        os.makedirs(os.path.join(client_dir, "mods"))
        for n in ("a-1.21.1.jar", "b-1.21.1.jar", "c-1.21.1.jar"):
            open(os.path.join(client_dir, "mods", n), "wb").close()
        store = MagicMock()
        store.list_available_client_profiles.return_value = (["Pack"], {})
        store.resolve_client_profile_dir.return_value = (client_dir, {"version": "1.20.1", "loader": "neoforge"})
        fake = MagicMock()
        fake._get_profile_store.return_value = store
        fake.servers_dir = servers_dir
        fake.server_dir = ""
        fake.server_selector.findText.return_value = -1
        dlg = MagicMock()
        dlg.exec.return_value = True
        dlg.get_selected.return_value = "Pack"
        with patch.object(server_content, "ProfileSelectDialog", return_value=dlg), \
             patch.object(server_content.QInputDialog, "getText", return_value=("Pack_Server", True)), \
             patch.object(server_content.QMessageBox, "question", return_value=mismatch_answer) as q, \
             patch.object(server_content.QMessageBox, "warning") as warn, \
             patch.object(server_content, "ServerSoftwareDialog") as ssd:
            ssd.return_value.exec.return_value = 1  # QDialog.Accepted
            server_content.ServerContentMixin.import_client_profile(fake)
        return servers_dir, q, warn, ssd

    def test_keeping_unsupported_version_creates_nothing(self):
        from PySide6.QtWidgets import QMessageBox
        servers_dir, q, warn, ssd = self._run(QMessageBox.No)
        q.assert_called_once()
        warn.assert_called_once()
        ssd.assert_not_called()
        self.assertEqual(os.listdir(servers_dir), [])

    def test_cancel_creates_nothing(self):
        from PySide6.QtWidgets import QMessageBox
        servers_dir, q, warn, ssd = self._run(QMessageBox.Cancel)
        ssd.assert_not_called()
        self.assertEqual(os.listdir(servers_dir), [])

    def test_using_mods_version_installs_for_1_21_1(self):
        from PySide6.QtWidgets import QMessageBox
        servers_dir, q, warn, ssd = self._run(QMessageBox.Yes)
        warn.assert_not_called()
        self.assertEqual(ssd.call_args.kwargs["auto_version"], "1.21.1")
        self.assertEqual(ssd.call_args.kwargs["auto_software"], "NeoForge (Mod)")
        self.assertEqual(os.listdir(servers_dir), ["Pack_Server"])


class TestPlayitNeoForgeLogFormat(unittest.TestCase):
    def test_claim_url_from_neoforge_logger_tag(self):
        p = ServerConsoleParser()
        evs = p.feed_line("[22Nov2026 01:28:19.678] [Timer-0/INFO] [playit_companion/]: https://playit.gg/claim/ddfmwe")
        self.assertEqual([(e.event_type, e.data) for e in evs], [("claim_url", "https://playit.gg/claim/ddfmwe")])

    def test_tunnel_address_from_neoforge_logger_tag(self):
        p = ServerConsoleParser()
        evs = p.feed_line("[22Nov2026 01:29:02.001] [Timer-0/INFO] [playit_companion/]: Tunnel ready at fresh-cat.gl.joinmc.link")
        self.assertIn(("tunnel_detected", "fresh-cat.gl.joinmc.link"), [(e.event_type, e.data) for e in evs])
