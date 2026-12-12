import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402


class ServerWidgetTests(unittest.TestCase):
    """Drives the real server screen offscreen against a throwaway APPDATA (never the user's config)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"APPDATA": self.tmp.name, "USERPROFILE": self.tmp.name})
        self.env.start()
        self.sound = mock.patch("sound_manager.SoundManager.get_instance")
        self.sound.start()
        i18n.set_language("tr")
        self.servers = os.path.join(self.tmp.name, ".vega_launcher", "servers")
        for name in ("Alpha", "Beta"):
            os.makedirs(os.path.join(self.servers, name, "backups"))
        with open(os.path.join(self.servers, "Beta", "server.properties"), "w", encoding="utf-8") as f:
            f.write("max-players=7\nmotd=Beta MOTD\ndifficulty=hard\nonline-mode=false\n")
        open(os.path.join(self.servers, "Beta", "backups", "b1.zip"), "wb").close()

        from server_widget import ServerWidget
        self.w = ServerWidget()

    def tearDown(self):
        self.w.cleanup()
        self.w.deleteLater()
        self.app.processEvents()
        self.sound.stop()
        self.env.stop()
        self.tmp.cleanup()

    def _console(self):
        return self.w.console_output.toPlainText()

    def test_uses_temp_appdata(self):
        self.assertEqual(os.path.normcase(self.w.servers_dir), os.path.normcase(self.servers))

    def test_select_server_loads_properties_and_backups(self):
        self.w.refresh_server_list(preferred_name="Beta")
        self.assertEqual(self.w.server_selector.currentText(), "Beta")
        self.assertEqual(self.w.spin_max_players.value(), 7)
        self.assertEqual(self.w.line_motd.text(), "Beta MOTD")
        self.assertEqual(self.w.combo_difficulty.currentText(), "hard")
        self.assertTrue(self.w.chk_crack.isChecked())
        self.assertEqual([self.w.backup_list.item(i).text() for i in range(self.w.backup_list.count())], ["b1.zip"])
        self.assertTrue(self.w.btn_start.isEnabled())
        self.assertEqual(self.w._load_last_server(), "Beta")

    def test_empty_server_list_disables_controls(self):
        for name in ("Alpha", "Beta"):
            import shutil
            shutil.rmtree(os.path.join(self.servers, name))
        self.w.refresh_server_list()
        self.assertEqual(self.w.server_selector.count(), 0)
        self.assertEqual(self.w.server_dir, "")
        self.assertFalse(self.w.btn_start.isEnabled())
        self.assertFalse(self.w.btn_delete_server.isEnabled())

    def test_save_settings_writes_properties(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.spin_max_players.setValue(12)
        self.w.line_motd.setText("Merhaba")
        self.w.chk_pvp.setChecked(False)
        self.w.save_server_properties()
        from server_instance import ServerInstance
        props = ServerInstance(os.path.join(self.servers, "Alpha")).read_properties()
        self.assertEqual((props.max_players, props.motd, props.pvp), (12, "Merhaba", False))
        self.assertIn("Ayarlar kaydedildi", self._console())

    def test_unexpected_stop_reports_crash(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w._user_stopped = False
        self.w.on_server_stopped()
        self.assertIn("beklenmedik şekilde çöktü", self._console())
        self.assertIn("Kapalı", self.w.lbl_server_status.text())

    def test_user_stop_is_not_reported_as_crash(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w._user_stopped = True
        self.w.on_server_stopped()
        self.assertNotIn("çöktü", self._console())
        self.assertFalse(self.w._user_stopped)

    def test_console_events_update_status(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.log('[Server/INFO]: Done (4.1s)! For help, type "help"')
        self.assertIn("Açık", self.w.lbl_server_status.text())
        self.w.log("[Server/INFO]: Stopping the server")
        self.assertIn("Kapatılıyor", self.w.lbl_server_status.text())
        self.assertTrue(self.w._user_stopped)
        self.w._stop_watchdog_timer.stop()

    def test_log_filter_hides_and_restores_lines(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.log("[Server/WARN]: tick lag")
        self.assertIn("tick lag", self._console())
        self.w.chk_warn.setChecked(False)
        self.w._on_filter_toggled("warn", False)
        self.assertNotIn("tick lag", self._console())
        self.w.log("[Server/WARN]: another warn")
        self.assertNotIn("another warn", self._console())
        self.w.chk_warn.setChecked(True)
        self.w._on_filter_toggled("warn", True)
        self.assertIn("tick lag", self._console())

    def test_player_join_and_leave_update_list(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.on_player_joined("Steve")
        items = [self.w.player_list.item(i).text() for i in range(self.w.player_list.count())]
        self.assertEqual(items, ["[Çevrimiçi] Steve"])
        self.w.on_player_left("Steve")
        self.assertEqual(self.w.player_list.count(), 0)

    def test_send_command_needs_running_server(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.cmd_input.setText("say hi")
        self.w.send_command()
        self.assertEqual(self.w.cmd_input.text(), "say hi")  # not consumed while offline

        class _Running:
            is_running = True
            sent = []

            def send_command(self, cmd):
                self.sent.append(cmd)

        fake = _Running()
        self.w.server_thread = fake
        self.w.send_command()
        self.w.server_thread = None
        self.assertEqual(fake.sent, ["say hi"])
        self.assertEqual(self.w.cmd_input.text(), "")

    def test_stale_force_stop_timer_ignores_restarted_server(self):
        old, new = mock.Mock(is_running=True), mock.Mock(is_running=True)
        self.w.server_thread = new
        self.w.btn_stop.setText("Sunucuyu Durdur")
        self.w._arm_force_stop(old)
        self.assertEqual(self.w.btn_stop.text(), "Sunucuyu Durdur")
        self.w._arm_force_stop(new)
        self.assertEqual(self.w.btn_stop.text(), "Kapatmaya Zorla")
        self.w.server_thread = None

    def test_resource_usage_reuses_process_objects_between_ticks(self):
        self.w.server_thread = mock.Mock(is_running=True, process=mock.Mock(pid=os.getpid()))
        self.w._update_resource_usage()
        first = self.w._psutil_cache[1][os.getpid()]
        self.w._update_resource_usage()
        self.assertIs(self.w._psutil_cache[1][os.getpid()], first)
        self.assertRegex(self.w.lbl_cpu_usage.text(), r"^CPU: \d+%$")
        self.assertRegex(self.w.lbl_ram_usage.text(), r"^RAM: \d+ MB")
        self.w.server_thread = None

    def test_restore_finished_reloads_properties(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        with open(os.path.join(self.servers, "Alpha", "server.properties"), "w", encoding="utf-8") as f:
            f.write("motd=Restored\n")
        self.w.on_restore_finished(True, "ok")
        self.assertEqual(self.w.line_motd.text(), "Restored")

    def test_language_switch_relabels_offline_status(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.set_language("en")
        self.assertIn("Offline", self.w.lbl_server_status.text())


class ServerThreadTests(unittest.TestCase):
    """Runs MinecraftServerThread.run() synchronously against a fake process."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_stdout_is_not_parsed_twice_into_shared_coordinator(self):
        import io
        from server_process_coordinator import ServerProcessCoordinator
        from server_thread import MinecraftServerThread

        proc = mock.Mock(pid=1, stdout=io.StringIO("[x/INFO]: Steve joined the game\n[x/INFO]: Done (1s)!\n"),
                         stdin=io.StringIO())
        proc.wait.return_value = 0
        coord = ServerProcessCoordinator()
        with tempfile.TemporaryDirectory() as d:
            t = MinecraftServerThread(d, coordinator=coord)
            joined, logs = [], []
            t.player_joined.connect(joined.append)
            t.log_ready.connect(logs.append)
            with mock.patch("server_thread.subprocess.Popen", return_value=proc), \
                 mock.patch.object(t, "_resolve_java_executable", return_value="java"):
                t.run()

        self.assertEqual(joined, ["Steve"])
        self.assertEqual(len(logs), 2)
        # The GUI's log() slot is the coordinator's only feeder; the worker thread must not touch its parser.
        self.assertEqual(coord.parser.history, [])
        self.assertEqual(coord.online_players, set())


if __name__ == "__main__":
    unittest.main()
