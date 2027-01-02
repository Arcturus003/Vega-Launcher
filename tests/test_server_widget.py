import contextlib
import os
import shutil
import tempfile
import time
import zipfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox, QApplication  # noqa: E402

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

    def test_open_folder_without_server_explains_instead_of_doing_nothing(self):
        self.w.server_dir = None
        with mock.patch("ui_components.safe_open_path") as opener, mock.patch.object(self.w, "log") as log:
            self.w.open_server_folder()
        opener.assert_not_called()
        self.assertIn("önce bir sunucu", log.call_args[0][0])

    def tearDown(self):
        self.w.server_thread = None  # tests leave fakes here; cleanup would wait for them to save
        self.w.cleanup()
        self.w.deleteLater()
        self.app.processEvents()
        self.sound.stop()
        self.env.stop()
        self.tmp.cleanup()

    def _console(self):
        self.w._flush_console()
        return self.w.console_output.toPlainText()

    def test_a_flood_of_log_lines_is_shown_complete_in_order_and_as_text(self):
        lines = [f"[Worker/ERROR]: <b>far chunk</b> {i}" for i in range(1500)]
        with mock.patch.object(self.w, "_show_lines", wraps=self.w._show_lines) as show:
            for line in lines:
                self.w.log(line)
            console = self._console()
        self.assertLess(show.call_count, 200)  # not one edit per line
        self.assertEqual(console.splitlines()[-1500:], lines)
        self.assertEqual(self.w.mini_console.toPlainText().splitlines()[-1500:], lines)
        self.w._refilter_consoles()  # a filter click while lines wait shows none of them twice
        self.assertEqual(self._console().count("far chunk"), 1500)

    def test_app_close_waits_until_the_world_is_saved(self):
        import subprocess
        import sys
        from server_thread import MinecraftServerThread
        srv = os.path.join(self.servers, "Alpha")
        script = os.path.join(srv, "fake.py")
        with open(script, "w", encoding="utf-8") as f:  # saves for 2.5 s after "stop", like a big modded world
            f.write("import time\nwhile input() != 'stop': pass\ntime.sleep(2.5)\nopen('saved', 'w').close()\n")
        real = subprocess.Popen
        th = MinecraftServerThread(srv, 1)
        with mock.patch("server_thread.subprocess.Popen", lambda cmd, **kw: real([sys.executable, script], **kw)), \
             mock.patch.object(th, "_resolve_java_executable", return_value="java"):
            self.w.server_thread = th
            th.start()
            deadline = time.monotonic() + 10
            while th.process is None and time.monotonic() < deadline:  # a stop before this never starts the server
                time.sleep(0.02)
            self.w.cleanup()
        self.assertTrue(os.path.exists(os.path.join(srv, "saved")))
        self.assertFalse(th.isRunning())

    def test_restore_during_an_upload_does_not_allow_a_second_backup(self):
        self.w._backup_progress = mock.Mock()  # the first backup is still uploading
        self.w.btn_take_backup.setEnabled(False)
        self.w._set_restore_lock(True)
        self.w._set_restore_lock(False)
        self.assertFalse(self.w.btn_take_backup.isEnabled())
        self.assertTrue(self.w.btn_start.isEnabled())
        self.w.on_backup_finished(False, "x")
        self.assertTrue(self.w.btn_take_backup.isEnabled())
        self.w._set_restore_lock(True)
        self.assertFalse(self.w.btn_take_backup.isEnabled())
        self.w._set_restore_lock(False)
        self.assertTrue(self.w.btn_take_backup.isEnabled())

    def test_start_without_playit_drops_the_old_internet_address(self):
        import server_lifecycle
        for name, text in (("server.jar", ""), ("eula.txt", "eula=true")):
            with open(os.path.join(self.w.server_dir, name), "w", encoding="utf-8") as f:
                f.write(text)
        self.w._on_playit_address("old.ply.gg")
        self.assertEqual(self.w.lbl_card_address.text(), "old.ply.gg")
        with mock.patch.object(server_lifecycle.MinecraftServerThread, "start"), \
                mock.patch.object(server_lifecycle.playit_agent, "ask_consent", return_value=False):
            self.w.start_server()
        self.assertIsNotNone(self.w.server_thread)
        self.assertNotIn("ply.gg", self.w.lbl_card_address.text())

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

    def test_empty_list_hints_follow_rows_and_language(self):
        import i18n
        from PySide6.QtWidgets import QListWidgetItem
        hint = self.w._mod_empty_hint
        self.w.mod_result_list.clear()
        self.assertFalse(hint.label.isHidden())
        self.w.mod_result_list.addItem(QListWidgetItem("x"))
        self.assertTrue(hint.label.isHidden())
        self.w.mod_result_list.clear()
        self.assertFalse(hint.label.isHidden())
        try:
            i18n.set_language("en")
            self.w.set_language("en")
            self.assertTrue(hint.label.text().startswith("Search Modrinth"))
        finally:
            i18n.set_language("tr")
            self.w.set_language("tr")
        self.assertTrue(hint.label.text().startswith("Bu sunucu"))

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

    def test_server_list_look(self):
        from PySide6.QtGui import QColor, QImage
        self.w.refresh_server_list(preferred_name="Alpha")
        icon = os.path.join(self.servers, "Alpha", "server-icon.png")
        look = lambda: self.w.lbl_list_icon.pixmap().toImage()
        empty = look()
        self.assertFalse(self.w.btn_remove_icon.isEnabled())
        pick = lambda p: mock.patch("server_content.QFileDialog.getOpenFileName", return_value=(p, ""))
        picture = os.path.join(self.tmp.name, "wide.png")
        image = QImage(300, 100, QImage.Format_RGB32)
        image.fill(QColor("red"))
        image.save(picture)
        with pick(picture):
            self.w.choose_server_icon()
        saved = QImage(icon)
        self.assertEqual((saved.width(), saved.height(), saved.pixelColor(32, 32).name()), (64, 64, "#ff0000"))
        self.assertNotEqual(look(), empty)
        with open(picture, "w") as f:
            f.write("not a picture")
        with pick(picture), mock.patch("server_content.QMessageBox.warning") as warn:
            self.w.choose_server_icon()
        warn.assert_called_once()
        self.assertEqual(QImage(icon), saved)  # the old icon survives a bad file

        self.w.line_motd.setText("\u00a7aHoş <geldin>")
        self.w.line_motd2.setText("2. satır")
        self.assertIn("&lt;geldin&gt;", self.w.lbl_list_motd.text())
        self.assertIn("#55FF55", self.w.lbl_list_motd.text())
        self.w.save_server_properties()
        self.w.refresh_server_list(preferred_name="Beta")
        self.assertEqual((self.w.line_motd2.text(), look()), ("", empty))
        self.w.refresh_server_list(preferred_name="Alpha")
        self.assertEqual((self.w.line_motd.text(), self.w.line_motd2.text()), ("\u00a7aHoş <geldin>", "2. satır"))
        from backup_manager import BackupManager
        self.assertIn("server-icon.png", [a for _, a in BackupManager.collect_server_backup_files(self.w.server_dir)])
        self.w.remove_server_icon()
        self.assertFalse(os.path.exists(icon))
        self.assertEqual(look(), empty)

    def test_motd_palette_formats_the_selection(self):
        from PySide6.QtWidgets import QMenu, QPushButton
        line = self.w.line_motd
        line.setText("Vega SMP")
        line.setSelection(0, 4)
        self.w._motd_palette_actions[0].trigger()
        menu = self.w.findChildren(QMenu)[-1]
        pick = {b.toolTip(): b for b in menu.findChildren(QPushButton)}
        self.assertEqual(len(pick), 21)
        pick["Altın"].click()
        pick["Kalın"].click()  # still applies to the same word
        self.assertEqual(line.text(), "\u00a76\u00a7lVega\u00a7r SMP")
        self.assertEqual(line.selectedText(), "Vega")
        self.assertIn("#FFAA00", self.w.lbl_list_motd.text())
        line.undo()
        self.assertEqual(line.text(), "\u00a76Vega\u00a7r SMP")
        menu.close()

    def test_selecting_a_server_keeps_a_large_ram_value(self):
        from server_instance import ServerInstance
        alpha = ServerInstance(os.path.join(self.servers, "Alpha"))
        alpha.write_ram_gb(24)
        self.w.refresh_server_list(preferred_name="Alpha")
        self.assertEqual((self.w.ram_spinbox.value(), alpha.read_ram_gb()), (24, 24))

    def test_ram_is_remembered_per_server(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.ram_spinbox.setValue(9)
        self.w.refresh_server_list(preferred_name="Beta")
        self.assertEqual(self.w.ram_spinbox.value(), 4)
        self.assertFalse(os.path.exists(os.path.join(self.servers, "Beta", "vega_server.json")))
        from server_widget import ServerWidget
        again = ServerWidget()  # the launcher was restarted
        again.refresh_server_list(preferred_name="Alpha")
        self.assertEqual((again.ram_spinbox.value(), again.lbl_ram_alloc.text()), (9, "9 GB"))
        again.cleanup()
        again.deleteLater()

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

    def test_a_crash_is_reported_although_the_server_prints_that_it_stops(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.log("[x] [Server thread/ERROR]: Encountered an unexpected exception")
        self.w.log("java.lang.IllegalStateException: Ticking entity")
        self.w.log("[x] [Server thread/INFO]: Stopping server")
        self.w.on_server_stopped()
        self.assertIn("beklenmedik şekilde çöktü", self._console())

    def test_a_player_cannot_fake_a_crash(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.log("[x] [Server thread/INFO]: <Bob> Encountered an unexpected exception")
        self.w.log("[x] [Server thread/INFO]: Stopping server")
        self.w.on_server_stopped()
        self.assertNotIn("çöktü", self._console())

    def test_a_new_server_does_not_inherit_the_deleted_ones_permissions(self):
        import playit_agent
        self.w.refresh_server_list(preferred_name="Beta")
        folder, beta = self.w._playit_folder(), self.w.server_dir
        for name in ("Alpha", "Beta"):
            playit_agent.write_consent(folder, os.path.join(self.servers, name), True)
        self.w._open_door_ok_for = beta
        with mock.patch("server_widget.QMessageBox.warning", return_value=QMessageBox.Yes):
            self.w.delete_server()
        self.assertFalse(os.path.exists(beta))
        self.assertIsNone(playit_agent.read_consent(folder, beta))
        self.assertTrue(playit_agent.read_consent(folder, os.path.join(self.servers, "Alpha")))
        self.assertIsNone(self.w._open_door_ok_for)

    def test_a_profile_becomes_a_server_with_its_mods_version_and_loader(self):
        import json
        import server_content
        from PySide6.QtWidgets import QDialog
        root = os.path.dirname(self.servers)
        profile = os.path.join(root, "profiles", "Paket")
        for folder in ("mods", "config", "saves/W"):
            os.makedirs(os.path.join(profile, folder))
        with zipfile.ZipFile(os.path.join(profile, "mods", "real.jar"), "w") as z:
            z.writestr("fabric.mod.json", json.dumps({"schemaVersion": 1, "id": "real", "version": "1", "environment": "*"}))
        for name in ("config/a.toml", "saves/W/level.dat"):
            open(os.path.join(profile, name), "w").close()
        with open(os.path.join(root, "launcher_config.json"), "w", encoding="utf-8") as f:
            json.dump({"profiles": {"p": {"name": "Paket", "version": "1.20.1", "loader": "fabric", "path": profile}}}, f)
        with mock.patch.object(server_content, "ProfileSelectDialog") as pick, \
                mock.patch.object(server_content, "ServerSoftwareDialog") as software, \
                mock.patch.object(server_content.QInputDialog, "getText", return_value=("Yeni", True)):
            pick.return_value.get_selected.return_value = "Paket"
            software.return_value.exec.return_value = QDialog.Accepted
            self.w.import_client_profile()
        new = os.path.join(self.servers, "Yeni")
        self.assertEqual(os.listdir(os.path.join(new, "mods")), ["real.jar"])
        self.assertTrue(os.path.isfile(os.path.join(new, "config", "a.toml")))
        self.assertFalse(os.path.exists(os.path.join(new, "saves")))
        self.assertEqual(self.w.server_dir, new)
        asked = software.call_args.kwargs
        self.assertEqual((asked["auto_software"], asked["auto_version"]), ("Fabric (Mod)", "1.20.1"))

    def test_console_events_update_status(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.log('[Server/INFO]: Done (4.1s)! For help, type "help"')
        self.assertIn("Açık", self.w.lbl_server_status.text())
        self.w.log("[Server/INFO]: Stopping the server")
        self.assertIn("Kapatılıyor", self.w.lbl_server_status.text())
        self.assertTrue(self.w._user_stopped)
        self.w._stop_watchdog_timer.stop()

    def test_backup_flush_does_not_start_the_kill_timer(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        saved = "[Server/INFO]: ThreadedAnvilChunkStorage: All dimensions are saved"
        self.w.log(saved)  # "save-all flush" of a backup prints this too
        timer = getattr(self.w, "_stop_watchdog_timer", None)
        self.assertFalse(timer and timer.isActive())
        self.w.log("[Server/INFO]: Stopping the server")
        self.w.log("[Server/INFO]: <Bob> All dimensions are saved")
        self.assertFalse(self.w._world_saved_since_stop)
        for line in (saved, "[Server/INFO]: Closing Server"):
            self.w._stop_watchdog_timer.start(300)  # a long save: the running wait is nearly over
            self.w.log(line)
            self.assertTrue(self.w._world_saved_since_stop)
            self.assertGreater(self.w._stop_watchdog_timer.remainingTime(), 8000)  # mods still write after this line
        self.w._stop_watchdog_timer.stop()

    def test_playit_starts_with_the_default_port_when_the_port_is_not_a_number(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        for written, used in (("abc", 25565), ("25570", 25570)):
            with open(os.path.join(self.w.server_dir, "server.properties"), "w", encoding="utf-8") as f:
                f.write(f"server-port={written}\n")
            with mock.patch("server_lifecycle.playit_agent.PlayitAgentThread") as agent, mock.patch("server_lifecycle._keep_thread"):
                self.w._start_playit_agent()
            self.assertEqual(agent.call_args.args[1], used)
        self.w._playit_thread = None

    def test_server_files_are_left_alone_while_a_backup_is_zipped(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        with mock.patch("server_content.BackupThread"), mock.patch("server_content.QProgressDialog"):
            self.w.take_backup()
        with mock.patch("server_content.QMessageBox.information") as info, \
             mock.patch.object(self.w, "_do_start_server") as start, mock.patch("server_widget.QMessageBox.warning") as ask:
            self.w.start_server()
            self.w.delete_server()
            self.w.restore_backup()
            self.assertEqual(info.call_count, 3)
            start.assert_not_called()
            ask.assert_not_called()
            self.w._on_archive_done()  # an upload may still be running
            self.w.start_server()
            start.assert_called_once()

    def test_many_file_changes_refresh_the_lists_once(self):
        from PySide6.QtTest import QTest
        self.w.refresh_server_list(preferred_name="Alpha")
        QTest.qWait(400)  # changes from creating the server
        mods = os.path.join(self.w.server_dir, "mods")
        os.makedirs(mods)
        for i in range(50):
            open(os.path.join(mods, f"m{i}.jar"), "w").close()
        with mock.patch.object(self.w, "refresh_backup_list") as refresh:
            for _ in range(50):
                self.w._on_fs_changed(mods)
            refresh.assert_not_called()
            QTest.qWait(300)
            refresh.assert_called_once()
        self.assertEqual(self.w.installed_mod_list.count(), 50)

    def test_restore_warns_when_the_server_software_changed_since_the_backup(self):
        import zipfile
        self.w.refresh_server_list(preferred_name="Beta")

        def engine(mc):
            with zipfile.ZipFile(os.path.join(self.w.server_dir, "server.jar"), "w") as z:
                z.writestr("install.properties", f"game-version={mc}\nfabric-loader-version=0.16.10\n")

        from backup_manager import BackupManager
        engine("1.20.1")
        archive = BackupManager.create_server_archive(self.w.server_dir, timestamp="t")
        self.w.backup_list.clear()
        self.w.backup_list.addItem(os.path.basename(archive))
        self.w.backup_list.setCurrentRow(0)
        for mc, warned in (("1.20.1", False), ("1.21.1", True)):
            engine(mc)
            with mock.patch("server_content.QMessageBox.question", return_value=QMessageBox.No) as ask, \
                    mock.patch("server_content.RestoreThread") as thread:
                self.w.restore_backup()
            self.assertEqual("Fabric 1.20.1" in ask.call_args[0][2], warned, mc)
            thread.assert_not_called()

    def test_server_starts_only_after_the_eula_is_accepted(self):
        from server_instance import ServerInstance
        self.w.refresh_server_list(preferred_name="Alpha")
        inst = ServerInstance(self.w.server_dir)
        for name, text in (("run.bat", "x"), ("eula.txt", "eula=false")):
            with open(os.path.join(self.w.server_dir, name), "w") as f:
                f.write(text)
        with mock.patch("server_lifecycle.MinecraftServerThread") as thread, \
             mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.No) as playit, \
             mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            self.w._do_start_server()
            thread.assert_not_called()
            playit.assert_not_called()
            self.assertFalse(inst.eula_accepted())
            ask.return_value = QMessageBox.Yes
            thread.side_effect = RuntimeError("far enough")
            for _ in range(2):  # the second start does not ask again
                with self.assertRaises(RuntimeError):
                    self.w._do_start_server()
            self.assertEqual(ask.call_count, 2)
            playit.assert_called_once()  # refused: remembered, nothing downloaded or started
            self.assertEqual(playit.call_args.args[4], QMessageBox.No)
        self.assertTrue(inst.eula_accepted())
        self.assertEqual(os.listdir(self.w._playit_folder()), ["allowed_servers.json"])
        self.assertIn("izin verilmedi", self._console())

    def test_whitelist_window_saves_ids_that_can_join(self):
        from PySide6.QtWidgets import QCheckBox, QDialog, QLineEdit, QListWidget, QPushButton
        from server_instance import ServerInstance
        self.w.refresh_server_list(preferred_name="Beta")  # online-mode=false
        inst = ServerInstance(self.w.server_dir)

        def use(dialog):
            button = {b.text(): b for b in dialog.findChildren(QPushButton)}
            field, names = dialog.findChild(QLineEdit), dialog.findChild(QListWidget)
            dialog.findChild(QCheckBox).setChecked(True)
            for name in ("Notch", "x\nop evil", "Ali"):
                field.setText(name)
                button["Ekle"].click()
            self.assertEqual([names.item(i).text() for i in range(names.count())], ["Ali", "Notch"])
            names.setCurrentRow(0)
            button["Çıkar"].click()
        with mock.patch.object(QDialog, "exec", use), mock.patch.object(self.w, "_send_server_command", return_value=False):
            self.w.btn_whitelist.click()
        self.assertEqual(inst.read_whitelist(), [{"uuid": "b50ad385-829d-3141-a216-7e7d7539ba7f", "name": "Notch"}])
        self.assertTrue(inst.is_whitelist_on())
        self.assertEqual(inst.read_properties().max_players, 7)  # the other settings stay

        path = os.path.join(self.w.server_dir, "whitelist.json")
        with open(path, "w") as f:
            f.write("[broken")
        with self.assertRaises(ValueError):
            inst.change_whitelist(add="Ali")
        with open(path) as f:
            self.assertEqual(f.read(), "[broken")

    def test_unwritable_server_file_is_explained(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        with open(os.path.join(self.w.server_dir, "run.bat"), "w") as f:
            f.write("x")
        with mock.patch("server_lifecycle.MinecraftServerThread") as thread, mock.patch.object(self.w, "log") as log, \
             mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
             mock.patch("server_instance.ServerInstance.accept_eula", side_effect=PermissionError("eula.txt")):
            self.w._do_start_server()
        thread.assert_not_called()
        self.assertIn("eula.txt", log.call_args.args[0])

    def test_a_pack_that_moved_to_a_newer_minecraft_is_asked_about_before_its_mods_are_copied(self):
        from PySide6.QtWidgets import QDialog
        from runtime_provisioner import RuntimeSpec
        profile = {"path": self.tmp.name, "version": "fabric-loader-0.20.1-26.4.1", "loader": "fabric"}
        store = mock.Mock()
        store.find_client_profile_for_server.return_value = ("id1", profile)
        store._launchable_version.return_value = profile["version"]
        self.w.refresh_server_list(preferred_name="Alpha")

        def start(server_version, answer=None, installed=QDialog.Accepted):
            """(server started, mods copied, question asked, software installed)"""
            self.w._pending_sync_client_path = None
            with mock.patch.object(self.w, "_get_profile_store", return_value=store), \
                    mock.patch.object(self.w, "_do_start_server") as run, \
                    mock.patch("runtime_provisioner.RuntimeProvisioner.active_server_engine",
                               return_value=RuntimeSpec(mc_version=server_version, loader="fabric", is_server=True)), \
                    mock.patch("server_lifecycle.QMessageBox.question", return_value=answer) as ask, \
                    mock.patch("server_lifecycle.ServerSoftwareDialog") as install:
                install.return_value.exec.return_value = installed
                self.w.start_server()
            return run.called, bool(self.w._pending_sync_client_path), ask.called, install.called

        self.assertEqual(start("26.4.1"), (True, True, False, False))
        self.assertEqual(start("26.5"), (True, True, False, False))  # the user's own choice; never offer a downgrade
        self.assertEqual(start("26.3", QMessageBox.Yes), (True, True, True, True))
        self.assertEqual(start("26.3", QMessageBox.No), (True, False, True, False))
        self.assertEqual(start("26.3", QMessageBox.Cancel), (False, False, True, False))
        self.assertEqual(start("26.3", QMessageBox.Yes, QDialog.Rejected), (False, False, True, True))

    def test_first_start_ties_the_server_to_its_profile(self):
        from server_instance import ServerInstance
        self.w.refresh_server_list(preferred_name="Alpha")
        store = mock.Mock()
        store.find_client_profile_for_server.return_value = ("id1", {"path": self.tmp.name})
        with mock.patch.object(self.w, "_get_profile_store", return_value=store), mock.patch.object(self.w, "_do_start_server"):
            self.w.start_server()
            self.assertEqual(ServerInstance(self.w.server_dir).read_profile_id(), "id1")
            store.find_client_profile_for_server.return_value = ("", None)  # that profile was deleted
            self.w.start_server()
        store.find_client_profile_for_server.assert_called_with("Alpha", "id1")
        self.assertIsNone(self.w._pending_sync_client_path)
        self.assertIn("vega_server.json", self._console())

    def test_delete_is_all_or_nothing(self):
        beta = os.path.join(self.servers, "Beta")
        os.makedirs(os.path.join(beta, "mods"))
        self.w.refresh_server_list(preferred_name="Beta")
        with mock.patch("server_widget.QMessageBox.warning", return_value=QMessageBox.Yes), \
             mock.patch("server_widget.QMessageBox.critical") as failed:
            with open(os.path.join(beta, "backups", "b1.zip"), "rb"):  # being uploaded
                self.w.delete_server()
            failed.assert_called_once()
            self.assertTrue(os.path.exists(os.path.join(beta, "server.properties")))
            self.assertIn("Beta", [self.w.server_selector.itemText(i) for i in range(self.w.server_selector.count())])
            self.w.delete_server()
            failed.assert_called_once()
        self.assertEqual(os.listdir(self.servers), ["Alpha"])

    @unittest.skipUnless(os.name == "nt", "run.bat")
    def test_run_bat_starts_in_a_folder_with_an_ampersand(self):
        from server_thread import MinecraftServerThread
        srv = os.path.join(self.servers, "Tom & Jerry")
        os.makedirs(srv)
        with open(os.path.join(srv, "run.bat"), "w", encoding="utf-8") as f:
            f.write("@echo started %1\n")
        t = MinecraftServerThread(srv)
        logs = []
        t.log_ready.connect(logs.append)
        with mock.patch.object(t, "_resolve_java_executable", return_value="java"):
            t.run()
        self.assertIn("started nogui", logs)

    def test_server_restarts_itself_after_setting_a_client_mod_aside(self):
        for before, starts in (("", 2), ("[Server thread/INFO]: Done (1s)! For help", 2), ("[Server thread/INFO]: Bob joined the game", 1)):
            with self.subTest(before=before):
                self._crash_and_repair(before, starts)

    def _crash_and_repair(self, before, expected_starts):
        import subprocess
        import sys
        import zipfile
        from server_thread import MinecraftServerThread
        srv = os.path.join(self.servers, "Alpha")
        jar = os.path.join(srv, "mods", "hold.jar")
        os.makedirs(os.path.dirname(jar), exist_ok=True)
        with zipfile.ZipFile(jar, "w") as z:
            z.writestr("fabric.mod.json", '{"id": "hold"}')
        script = os.path.join(srv, "fake.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(f"import os\nif os.path.exists('mods/hold.jar'):\n    print({before!r}, flush=True)\n    os.makedirs('crash-reports', exist_ok=True)\n"
                    "    open('crash-reports/crash.txt', 'w').write('\\tMod File: /C:/x/mods/hold.jar\\n\\tFailure message: Hold (hold)"
                    " has failed to load correctly\\n\\t\\tjava.lang.NoClassDefFoundError: net/minecraft/client/A\\nStacktrace:\\n')\n"
                    "else:\n    print('Done (1s)! For help', flush=True)\n")
        real, starts, logs, stopped = subprocess.Popen, [], [], []
        th = MinecraftServerThread(srv, 1)
        th.log_ready.connect(logs.append)
        th.server_stopped.connect(lambda: stopped.append(1))
        restarts = []
        th.restarting.connect(lambda: restarts.append(1))
        with mock.patch("server_thread.subprocess.Popen", lambda cmd, **kw: starts.append(1) or real([sys.executable, script], **kw)), \
             mock.patch.object(th, "_resolve_java_executable", return_value="java"):
            th.run()
        self.assertEqual((len(starts), len(stopped), len(restarts)), (expected_starts, 1, expected_starts - 1), logs)
        self.assertEqual(any("hold.jar" in line for line in logs), expected_starts == 2)
        self.assertEqual(os.path.exists(jar), expected_starts == 1)

    def _starts_with(self, fail_times, error, hang=False):
        """How often the server is started when its first `fail_times` starts end with this error."""
        import subprocess
        import sys
        from server_thread import MinecraftServerThread
        srv = tempfile.mkdtemp(dir=self.servers)
        script = os.path.join(srv, "fake.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(f"import os\nn = len(os.listdir('tries')) if os.path.isdir('tries') else 0\nos.makedirs(f'tries/{{n}}')\n"
                    f"if n < {fail_times}:\n    print({error!r}.replace('{{n}}', str(n)), flush=True)\n    import time; time.sleep({60 if hang else 0})\n    raise SystemExit(1)\nprint('Done (1s)! For help', flush=True)\n")
        real = subprocess.Popen
        th = MinecraftServerThread(srv, 1)
        with mock.patch("server_thread.subprocess.Popen", lambda cmd, **kw: real(cmd if cmd[0] == "taskkill" else [sys.executable, script], **kw)), \
             mock.patch.object(th, "_resolve_java_executable", return_value="java"):
            th.run()
        return len(os.listdir(os.path.join(srv, "tries")))

    def test_a_file_locked_for_a_moment_is_tried_again_a_limited_number_of_times(self):
        locked = "Caused by: java.nio.file.FileSystemException: a.toml: used by another process"
        fatal = "Encountered an unexpected exception\n"
        self.assertEqual(self._starts_with(1, fatal + locked), 2)
        self.assertEqual(self._starts_with(9, fatal + locked), 2)  # the same file again: it stays locked
        self.assertEqual(self._starts_with(3, fatal + locked.replace("a.toml", "C:/x/{n}.toml")), 4)  # another file each time
        self.assertEqual(self._starts_with(99, fatal + locked.replace("a.toml", "{n}.toml")), 7)
        self.assertEqual(self._starts_with(9, locked + "\n" + fatal + "java.lang.IllegalStateException"), 1)  # lock was harmless

    def test_old_forge_failing_by_chance_while_loading_is_tried_again_twice(self):
        # texts of a real RLCraft start that failed; the next one opened
        error = ("[main/ERROR] [LaunchWrapper]: Unable to launch\njava.lang.reflect.InvocationTargetException: null\n"
                 "Caused by: java.lang.NoSuchFieldError: field_186802_b")
        self.assertEqual(self._starts_with(1, error), 2)
        self.assertEqual(self._starts_with(9, error), 3)
        self.assertEqual(self._starts_with(9, error.replace("NoSuchFieldError: field_186802_b", "NullPointerException")), 1)

    def test_a_crash_that_leaves_java_hanging_is_closed_and_tried_again(self):
        import threading
        import time
        real, began = threading.Timer, time.monotonic()
        with mock.patch("threading.Timer", lambda _seconds, fn: real(0.3, fn)):
            self.assertEqual(self._starts_with(1, "Encountered an unexpected exception\njava.nio.file.FileSystemException: a: used\n"
                             "[Server thread/ERROR]: This crash report has been saved to: a.txt", hang=True), 2)
        self.assertLess(time.monotonic() - began, 40)  # closed by the launcher, not by the fake server's own 60 s

    def test_stop_pressed_during_a_repair_does_not_announce_a_restart(self):
        from server_thread import MinecraftServerThread
        t = MinecraftServerThread(os.path.join(self.servers, "Alpha"))
        restarts, logs = [], []
        t.restarting.connect(lambda: restarts.append(1))
        t.log_ready.connect(logs.append)

        def stop_meanwhile(*_a):
            t.stop_server()
            return ["hold.jar"], []
        with mock.patch("server_instance.ServerInstance.set_aside_client_mods", side_effect=stop_meanwhile):
            self.assertFalse(t._set_aside_client_mods(time.time()))
        self.assertEqual(restarts, [])
        self.assertTrue(any("hold.jar" in line for line in logs))  # what was moved is still told

    def test_stop_watchdog_spares_a_server_that_starts_again_after_a_repair(self):
        from server_process_coordinator import ServerState
        thread = self.w.server_thread = mock.Mock(is_running=True)
        thread.process.poll.return_value = 1  # crashed; the thread is still looking for the culprit
        for line in ("Stopping server", "ThreadedAnvilChunkStorage: All dimensions are saved"):
            self.w.log("[12:00:00] [Server thread/INFO]: " + line)
        self.assertTrue(self.w._stop_watchdog_timer.isActive())
        with mock.patch.object(self.w, "force_kill_server") as kill:
            self.w._on_stop_watchdog_timeout()
            kill.assert_not_called()
            self.w.on_server_restarting()
            self.assertFalse(self.w._stop_watchdog_timer.isActive())
            self.assertFalse(self.w._user_stopped)
            self.assertEqual(self.w.process_coordinator.state, ServerState.STARTING)
            thread.process.poll.return_value = None
            self.w.log("[12:00:09] [Server thread/INFO]: Stopping server")  # a real stop is still watched
            self.w.log("[12:00:09] [Server thread/INFO]: All dimensions are saved")
            self.w._on_stop_watchdog_timeout()
            kill.assert_called_once()

    def test_a_pack_folder_that_cannot_be_copied_does_not_block_the_server(self):
        from server_instance import SyncDiff
        from server_thread import MinecraftServerThread
        t = MinecraftServerThread(os.path.join(self.servers, "Alpha"), sync_client_path=self.tmp.name)
        t._resolve_java_executable = lambda: "java"
        logs = []
        t.log_ready.connect(logs.append)
        with mock.patch("server_instance.ServerInstance.sync_mods_from_client", return_value=SyncDiff(0, 0)), \
             mock.patch("server_instance.ServerInstance.add_missing_pack_dirs", side_effect=OSError("path too long")), \
             mock.patch("server_thread.subprocess.Popen", side_effect=OSError("far enough")) as popen:
            t.run()
        popen.assert_called_once()
        self.assertTrue(any("path too long" in line for line in logs))

    def test_mods_kept_for_the_world_are_named_in_the_console(self):
        from server_instance import SyncDiff
        from server_thread import MinecraftServerThread
        t = MinecraftServerThread(os.path.join(self.servers, "Alpha"), sync_client_path=self.tmp.name)
        t._resolve_java_executable = lambda: "java"
        logs = []
        t.log_ready.connect(logs.append)
        with mock.patch("server_instance.ServerInstance.sync_mods_from_client", return_value=SyncDiff(kept=("chairs.jar",))), \
             mock.patch("server_thread.subprocess.Popen", side_effect=OSError("far enough")) as popen:
            t.run()
        popen.assert_called_once()
        self.assertTrue(any("chairs.jar" in line for line in logs))

    def test_stop_during_mod_sync_never_starts_the_server(self):
        from server_thread import MinecraftServerThread
        t = MinecraftServerThread(os.path.join(self.servers, "Alpha"), sync_client_path=self.tmp.name)
        t._resolve_java_executable = lambda: "java"
        stopped = []
        t.server_stopped.connect(lambda: stopped.append(1))
        with mock.patch("server_instance.ServerInstance.sync_mods_from_client", side_effect=lambda p: t.stop_server()), \
             mock.patch("server_thread.subprocess.Popen") as popen:
            t.run()
        popen.assert_not_called()
        self.assertEqual(stopped, [1])
        self.assertFalse(t.is_running)

    def test_server_does_not_start_without_all_of_its_mods(self):
        from server_instance import SyncDiff
        from server_thread import MinecraftServerThread
        for result in ({"return_value": SyncDiff(added=1, failed=("b.jar",))}, {"side_effect": OSError("b.jar")}):
            t = MinecraftServerThread(os.path.join(self.servers, "Alpha"), sync_client_path=self.tmp.name)
            t._resolve_java_executable = lambda: "java"
            logs, stopped = [], []
            t.log_ready.connect(logs.append)
            t.server_stopped.connect(lambda: stopped.append(1))
            with mock.patch("server_instance.ServerInstance.sync_mods_from_client", **result), \
                 mock.patch("server_thread.subprocess.Popen") as popen:
                t.run()
            popen.assert_not_called()
            self.assertIn("b.jar", logs[-1])
            self.assertEqual(stopped, [1])
            self.w.server_thread, self.w._user_stopped = t, False
            self.w.on_server_stopped()
            self.assertNotIn("çöktü", self._console())

    def test_installed_list_shows_mods_and_plugins_folders(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        for sub, name in (("mods", "b.jar"), ("plugins", "a.jar")):
            os.makedirs(os.path.join(self.servers, "Alpha", sub), exist_ok=True)
            open(os.path.join(self.servers, "Alpha", sub, name), "wb").close()
        self.w.refresh_installed_mods_list()
        lst = self.w.installed_mod_list
        self.assertEqual([lst.item(i).toolTip() for i in range(lst.count())], ["a.jar", "b.jar"])
        lst.setCurrentRow(0)
        from PySide6.QtWidgets import QMessageBox
        with mock.patch("server_content.QMessageBox.question", return_value=QMessageBox.Yes):
            self.w.remove_installed_mod()
        self.assertEqual(os.listdir(os.path.join(self.servers, "Alpha", "plugins")), [])
        self.assertEqual(os.listdir(os.path.join(self.servers, "Alpha", "mods")), ["b.jar"])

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
        self.w._set_restore_lock(True)
        self.assertFalse(self.w.btn_start.isEnabled())
        with mock.patch("server_content.QMessageBox.information") as info:
            self.w.on_restore_finished(True, "ok")
        info.assert_called_once()
        self.assertTrue(self.w.btn_start.isEnabled())
        self.assertEqual(self.w.line_motd.text(), "Restored")

    def test_ban_asks_first_and_offline_player_actions_warn(self):
        from PySide6.QtWidgets import QListWidgetItem, QMessageBox
        from PySide6.QtCore import Qt
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.player_list.clear()
        item = QListWidgetItem("Steve")
        item.setData(Qt.UserRole, "Steve")
        self.w.player_list.addItem(item)
        self.w.player_list.setCurrentItem(item)
        sent = []
        with mock.patch.object(self.w, "_send_server_command", side_effect=lambda c: sent.append(c) or True), \
             mock.patch("server_console.QMessageBox.information") as info:
            self.w.server_thread = None
            self.w.execute_player_command("ban")  # offline -> warning, nothing sent
            info.assert_called_once()
            self.w.server_thread = mock.Mock(is_running=True)
            with mock.patch("server_console.QMessageBox.question", return_value=QMessageBox.No):
                self.w.execute_player_command("ban")
            self.assertEqual(sent, [])
            with mock.patch("server_console.QMessageBox.question", return_value=QMessageBox.Yes):
                self.w.execute_player_command("ban")
            self.assertEqual(sent, ["ban Steve"])
        self.w.server_thread = None

    def test_language_switch_relabels_offline_status(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.set_language("en")
        self.assertIn("Offline", self.w.lbl_server_status.text())
        self.assertEqual(self.w.tab_bar.count(), 6)
        self.assertEqual(self.w.tab_bar._buttons[0].text(), "Dashboard")
        self.assertEqual(self.w.tab_bar._buttons[1].text(), "Console")

    def test_segmented_tab_bar_switches_pages_and_has_the_accent(self):
        self.assertEqual(self.w.tab_bar.currentRow(), 0)
        self.assertEqual(self.w.stacked_widget.currentIndex(), 0)
        self.w.tab_bar.setCurrentRow(1)
        self.assertEqual(self.w.stacked_widget.currentIndex(), 1)
        self.w.btn_goto_console.click()
        self.assertEqual(self.w.tab_bar.currentRow(), 1)
        self.w.tab_bar.setCurrentRow(4)
        self.assertEqual(self.w.stacked_widget.currentIndex(), 4)
        self.w.apply_accent()
        self.assertEqual(self.w.tab_bar._accent, "#5C9DEB")

    def test_silent_tps_poll_leaves_no_line_in_the_console(self):
        from server_thread import MinecraftServerThread
        th = MinecraftServerThread(os.path.join(self.servers, "Alpha"))
        th.log_ready.connect(self.w.log)
        th.process, th.is_running = mock.Mock(), True
        th.process.stdin.closed = False
        self.w.server_thread, self.w._server_is_online, self.w._supports_tps_cmd = th, True, True
        with mock.patch.object(self.w, "is_running", return_value=True):
            self.w._poll_server_tps()
        th.process.stdin.write.assert_called_once_with("tps\n")
        self.assertNotIn("> tps", self._console())
        self.w.cmd_input.setText("list")
        self.w.send_command()
        self.assertIn("> list", self._console())
        th.is_running = False

    def test_backup_of_a_stopped_server_keeps_the_console_history(self):
        from server_content import BackupThread
        self.w.log("[x/ERROR]: crash reason")
        t = BackupThread(os.path.join(self.servers, "Alpha"), server_thread=mock.Mock(is_running=False),
                         cloud_adapter=mock.Mock(), coordinator=self.w.process_coordinator)
        t.run()
        self.assertIn("[x/ERROR]: crash reason", self.w.console_parser.history)
        self.assertEqual(self.w.process_coordinator.state.value, "STOPPED")

    def test_app_close_lets_a_running_backup_finish(self):
        from backup_manager import BackupManager, CloudUploadResult
        os.makedirs(os.path.join(self.servers, "Alpha", "world"))
        open(os.path.join(self.servers, "Alpha", "world", "level.dat"), "wb").close()
        self.w.refresh_server_list(preferred_name="Alpha")
        real = BackupManager.collect_server_backup_files

        def slow(d):
            time.sleep(1.5)  # longer than the 1 s cleanup gives other threads
            return real(d)

        for cancel in (False, True):
            folder = os.path.join(self.servers, "Alpha", "backups")
            before = len(os.listdir(folder))
            with mock.patch.object(BackupManager, "collect_server_backup_files", side_effect=slow), \
                    mock.patch("backup_manager.GoogleDriveBackupAdapter.upload_archive", return_value=CloudUploadResult(False, "")) as upload, \
                    mock.patch("server_widget.QProgressDialog.wasCanceled", return_value=cancel):
                self.w.take_backup()
                thread = self.w._api_threads[-1]
                self.w.cleanup()
                self.assertTrue(thread.wait(10000))
            upload.assert_not_called()
            self.app.processEvents()
            names = os.listdir(folder)
            self.assertEqual(len(names) - before, 0 if cancel else 1)
            self.assertFalse([n for n in names if n.endswith(".part")])

    def test_desktop_folder_is_left_alone(self):
        folder = os.path.join(self.tmp.name, "Desktop", "MinecraftServer")
        os.makedirs(folder)
        from server_widget import ServerWidget
        w = ServerWidget()
        self.assertTrue(os.path.isdir(folder))
        w.cleanup()
        w.deleteLater()

    def test_engine_decides_card_and_mod_type(self):
        d = os.path.join(self.servers, "Alpha")
        os.makedirs(os.path.join(d, "libraries", "net", "minecraftforge", "forge", "1.20.1-47.4.0"))  # previous engine
        with zipfile.ZipFile(os.path.join(d, "server.jar"), "w") as z:
            z.writestr("META-INF/versions.list", "abc\t1.21.4\t1.21.4/purpur-1.21.4.jar\n")
        self.w.refresh_server_list(preferred_name="Alpha")
        self.assertEqual((self.w.lbl_card_software.text(), self.w.mod_type_combo.currentText()), ("Purpur", "Plugin"))
        self.w.mod_type_combo.setCurrentText("Mod")
        self.w.update_dashboard_cards()
        self.assertEqual(self.w.mod_type_combo.currentText(), "Mod")  # the user's own pick stays

    def test_changing_software_starts_from_the_current_engine_and_asks(self):
        from PySide6.QtWidgets import QMessageBox
        from server_downloader import ServerSoftwareDialog
        d = os.path.join(self.servers, "Alpha")
        with open(os.path.join(d, "run.bat"), "w", encoding="utf-8") as f:
            f.write("java @libraries/net/neoforged/neoforge/21.1.9/win_args.txt")
        dlg = ServerSoftwareDialog(self.w, d)
        self.assertEqual((dlg.combo_software.currentText(), dlg.combo_version.currentText()), ("NeoForge (Mod)", "1.21.1"))
        dlg._on_versions_ready([])
        self.assertEqual(dlg.combo_version.currentText(), "1.21.1")
        with mock.patch("server_downloader.ServerDownloadThread") as dl, \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            dlg.combo_software.setCurrentIndex(0)  # another engine
            dlg.install_software()
            dlg.combo_software.setCurrentIndex(3)
            dlg.combo_version.addItem("1.20.4")  # older version
            dlg.combo_version.setCurrentText("1.20.4")
            dlg.install_software()
            self.assertEqual(ask.call_count, 2)
            dl.assert_not_called()
            dlg.combo_version.setCurrentText("1.21.1")  # reinstall of the same: nothing to ask
            dlg.install_software()
            self.assertEqual(ask.call_count, 2)
            dl.return_value.start.assert_called_once()
        dlg.dl_thread = None
        self.w._api_threads.clear()
        dlg.close()

    def test_software_dialog_reinstalls_the_profiles_own_build(self):
        from server_downloader import ServerSoftwareDialog
        d = os.path.join(self.servers, "Alpha")
        with open(os.path.join(d, "run.bat"), "w", encoding="utf-8") as f:
            f.write("java @libraries/net/minecraftforge/forge/1.20.1-47.4.32/win_args.txt")
        profile = {"version": "1.20.1-forge-47.4.10", "loader": "forge"}
        picked = []

        def run(dlg):
            with mock.patch("server_downloader.ServerDownloadThread") as dl:
                dlg.install_software()
                picked.append(dl.call_args.kwargs["loader_version"])
            dlg.dl_thread = None
            self.w._api_threads.clear()
            dlg.close()

        with mock.patch("profile_store.ProfileAndConfigStore.find_client_profile_for_server", return_value=("p", profile)), \
                mock.patch.object(ServerSoftwareDialog, "exec", run):
            self.w.server_dir = d
            self.w.open_software_dialog()
        self.assertEqual(picked, ["47.4.10"])

    def test_app_close_closes_a_port_that_was_still_opening(self):
        from server_net import UpnpMapping
        mapping = UpnpMapping("http://1.1.1.1/", "t", 25565, "TCP", "1.2.3.4", "192.168.1.2")

        def slow(*a, **k):
            time.sleep(0.3)
            return mapping

        with mock.patch("server_net.open_port_upnp", side_effect=slow), mock.patch("server_lifecycle.close_port_upnp") as close:
            self.w.toggle_upnp_port()
            self.w.cleanup()
        close.assert_called_once()
        self.assertEqual(close.call_args[0][0], mapping)

    def test_upnp_refuses_log4shell_and_asks_about_an_open_door(self):
        from PySide6.QtWidgets import QMessageBox
        self.w.refresh_server_list(preferred_name="Beta")  # online-mode=false, no whitelist
        with mock.patch("server_lifecycle.UpnpWorkerThread") as worker, \
                mock.patch("server_lifecycle.QMessageBox.warning", return_value=QMessageBox.No) as ask:
            with mock.patch("server_instance.ServerInstance.has_log4j_hole", return_value=True):
                self.w.toggle_upnp_port()
            ask.assert_not_called()
            self.assertIn("Log4Shell", self._console())
            self.w.toggle_upnp_port()
            ask.assert_called_once()
            worker.assert_not_called()
            self.assertFalse(self.w._upnp_busy)
            ask.return_value = QMessageBox.Yes
            self.w.toggle_upnp_port()
            worker.return_value.start.assert_called_once()
        self.w._api_threads.clear()

    def test_a_leftover_playit_mod_does_not_get_past_the_log4shell_check(self):
        srv = os.path.join(self.servers, "Alpha")
        os.makedirs(os.path.join(srv, "mods"), exist_ok=True)
        open(os.path.join(srv, "mods", "playit-forge.jar"), "w").close()
        open(os.path.join(srv, "server.jar"), "w").close()
        self.w.refresh_server_list(preferred_name="Alpha")
        for hole in (True, False):
            with self.subTest(hole=hole), \
                    mock.patch("server_instance.ServerInstance.eula_accepted", return_value=True), \
                    mock.patch("server_instance.ServerInstance.has_log4j_hole", return_value=hole), \
                    mock.patch("server_lifecycle.MinecraftServerThread", side_effect=RuntimeError("starts")) as thread:
                with contextlib.nullcontext() if hole else self.assertRaisesRegex(RuntimeError, "starts"):
                    self.w.start_server()
                self.assertEqual(thread.called, not hole)
        self.assertIn("Log4Shell", self._console())

    def test_a_leftover_playit_mod_asks_before_an_open_door_goes_online(self):
        srv = os.path.join(self.servers, "Beta")  # online-mode=false, no whitelist
        os.makedirs(os.path.join(srv, "mods"), exist_ok=True)
        open(os.path.join(srv, "mods", "playit-forge.jar"), "w").close()
        open(os.path.join(srv, "server.jar"), "w").close()
        self.w.refresh_server_list(preferred_name="Beta")
        with mock.patch("server_instance.ServerInstance.eula_accepted", return_value=True), \
                mock.patch("server_lifecycle.QMessageBox.warning", return_value=QMessageBox.No) as ask, \
                mock.patch("server_lifecycle.MinecraftServerThread", side_effect=RuntimeError("starts")) as thread:
            self.w.start_server()
            thread.assert_not_called()
            self.assertEqual(ask.call_args[0][1], "Playit")
            ask.return_value = QMessageBox.Yes
            for _ in range(2):  # a restart does not ask again
                with self.assertRaisesRegex(RuntimeError, "starts"):
                    self.w.start_server()
            self.assertEqual(ask.call_count, 2)

    def test_server_start_downloads_a_missing_java(self):
        from java_provisioner import DEFAULT_JAVA_PROVISIONER as java
        from runtime_provisioner import RuntimeProvisioner, RuntimeSpec
        from server_thread import MinecraftServerThread
        t = MinecraftServerThread(os.path.join(self.servers, "Alpha"))
        logs = []
        t.log_ready.connect(logs.append)
        for loader, asked in (("purpur", 0), ("forge", 0), ("fabric", 21)):  # only Fabric reads what a mod asks for
            with mock.patch.object(RuntimeProvisioner, "detect_server_runtime", return_value=RuntimeSpec("1.20.1", loader)), \
                    mock.patch("mod_metadata.mods_min_java", return_value=21), \
                    mock.patch.object(java, "resolve_java_runtime", return_value=(17, None)) as resolve, \
                    mock.patch.object(java, "download_and_install_temurin", return_value="C:/j/java.exe") as download:
                self.assertEqual(t._resolve_java_executable(), "C:/j/java.exe")
                self.assertEqual(download.call_args[0], (17,))
                self.assertEqual(resolve.call_args[1]["min_major"], asked)
                download.side_effect = OSError("no internet")
                self.assertEqual(t._resolve_java_executable(), "java")
        self.assertIn("no internet", logs[-1])

    def test_port_left_open_by_a_crash_is_closed_at_the_next_start(self):
        from server_net import UpnpError, UpnpMapping
        from server_widget import ServerWidget
        mapping = UpnpMapping("http://1.1.1.1/", "t", 25565, "TCP", "1.2.3.4", "192.168.1.2")
        self.w._on_upnp_finished("open", True, mapping, "")
        record = self.w._upnp_record()
        for error, left in ((UpnpError("no answer"), True), (None, False)):
            with mock.patch("server_net.close_port_upnp", side_effect=error) as close:
                again = ServerWidget()
                again._api_threads[-1].wait(5000)
                self.app.processEvents()
            self.assertEqual(close.call_args[0][0], mapping)
            self.assertEqual(os.path.exists(record), left)
            self.assertFalse(again._upnp_busy)
            again.cleanup()
            again.deleteLater()
        self.w._active_upnp_mapping = None

    def test_app_close_never_kills_a_saving_server_unasked(self):
        for press_force in (False, True):
            with self.subTest(press_force=press_force):
                clock = iter(range(0, 10 ** 6, 10))
                thread = mock.Mock(is_running=True)
                thread.isRunning.return_value = False
                dlg = mock.Mock()
                polls = []

                def canceled():
                    polls.append(1)
                    if len(polls) == 40:  # far past the 150 s
                        dlg.setCancelButtonText.assert_called_once()
                        if press_force:
                            return True
                        thread.is_running = False
                    return False
                dlg.wasCanceled.side_effect = canceled
                self.w.server_thread = thread
                self.w._user_stopped = False
                with mock.patch("server_widget.SavingDialog", return_value=dlg), \
                        mock.patch("server_widget.time", mock.Mock(monotonic=lambda: next(clock))), \
                        mock.patch.object(self.w, "force_kill_server") as kill:
                    self.w._save_and_stop_for_exit()
                self.assertEqual(kill.called, press_force)
        self.w.server_thread = None

    def test_saving_dialog_is_ended_only_by_its_button(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton
        from server_widget import SavingDialog
        dlg = SavingDialog("saving", None, 0, 0)
        self.addCleanup(dlg.deleteLater)
        dlg.show()
        for offered in (False, True):
            if offered:
                dlg.setCancelButtonText("Force")
                self.app.processEvents()
                QTest.keyClick(dlg.findChild(QPushButton), Qt.Key_Escape)
            QTest.keyClick(dlg, Qt.Key_Escape)
            dlg.close()  # Alt+F4
            self.app.processEvents()
            self.assertEqual((dlg.isVisible(), dlg.wasCanceled()), (True, False))
        dlg.findChild(QPushButton).click()
        self.assertTrue(dlg.wasCanceled())
        dlg.hide()

    def test_port_opened_for_another_server_is_checked_again_at_start(self):
        from PySide6.QtWidgets import QMessageBox
        from server_net import UpnpMapping
        self.w.refresh_server_list(preferred_name="Beta")  # online-mode=false, no whitelist, default port
        hole = mock.patch("server_instance.ServerInstance.has_log4j_hole", return_value=True)
        with mock.patch.object(self.w, "toggle_upnp_port") as toggle, \
                mock.patch("server_lifecycle.QMessageBox.warning", return_value=QMessageBox.No) as ask:
            self.assertTrue(self.w._allow_start_with_open_port())  # no port open
            self.w._upnp_busy = True
            self.assertFalse(self.w._allow_start_with_open_port())
            self.w._upnp_busy = False
            self.w._active_upnp_mapping = UpnpMapping("http://1.1.1.1/", "t", 25566, "TCP", "1.2.3.4", "192.168.1.2")
            self.assertTrue(self.w._allow_start_with_open_port())  # another port: this server is not reachable
            ask.assert_not_called()
            toggle.assert_not_called()

            self.w._active_upnp_mapping = UpnpMapping("http://1.1.1.1/", "t", 25565, "TCP", "1.2.3.4", "192.168.1.2")
            self.assertTrue(self.w._allow_start_with_open_port())  # "No": starts, port closed
            toggle.assert_called_once()
            with hole:
                self.assertFalse(self.w._allow_start_with_open_port())
            self.assertEqual((toggle.call_count, ask.call_count), (2, 1))

            ask.return_value = QMessageBox.Yes
            for _ in range(2):  # a restart does not ask again
                self.assertTrue(self.w._allow_start_with_open_port())
            self.assertEqual((toggle.call_count, ask.call_count), (2, 2))
        self.w._active_upnp_mapping = None
        with mock.patch.object(self.w, "_allow_start_with_open_port", return_value=False), \
                mock.patch("server_instance.ServerInstance.has_launch_artifact", return_value=True), \
                mock.patch("server_instance.ServerInstance.eula_accepted", return_value=True), \
                mock.patch("server_lifecycle.MinecraftServerThread") as thread:
            self.w._do_start_server()
        thread.assert_not_called()

    def test_purpur_tps_reply_gives_the_one_minute_value(self):
        from server_console import parse_tps_line
        self.assertEqual(parse_tps_line("[12:00:00 INFO]: TPS from last 5s, 1m, 5m, 15m: *20.0, 19.5, 19.9, 20.0"), 19.5)
        self.assertEqual(parse_tps_line("[12:00:00 INFO]: TPS from last 1m, 5m, 15m: *19.5, 19.9, 20.0"), 19.5)

    def test_mods_and_software_wait_for_a_running_backup(self):
        from i18n import tx
        from PySide6.QtWidgets import QListWidgetItem, QMessageBox
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.mod_result_list.addItem(QListWidgetItem("X (y)"))
        self.w.mod_result_list.setCurrentRow(0)
        self.w._archiving_dir = self.w.server_dir
        with mock.patch("server_content.ServerSoftwareDialog") as dlg, mock.patch("server_content.ModrinthDownloadThread") as dl, \
                mock.patch.object(QMessageBox, "information") as info:
            self.w.open_software_dialog()
            self.w.download_modrinth_project()
            self.w.remove_installed_mod()
        self.w._archiving_dir = None
        dlg.assert_not_called()
        dl.assert_not_called()
        self.assertEqual([c.args[1] for c in info.call_args_list], [tx("Backup in progress", "Yedek alınıyor")] * 3)

    def test_failed_download_shows_the_reason_in_the_tab(self):
        self.w.on_download_finished(False, "'a.jar' kullanımda")
        self.assertIn("'a.jar' kullanımda", self.w.lbl_mod_status.text())

    def test_large_settings_survive_a_save(self):
        path = os.path.join(self.servers, "Alpha", "server.properties")
        with open(path, "w", encoding="utf-8") as f:
            f.write("max-players=5000\nspawn-protection=500\n")
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.load_server_properties()
        self.w.save_server_properties()
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read().split()[:2], ["max-players=5000", "spawn-protection=500"])

    def test_search_says_when_modrinth_is_unreachable(self):
        self.w.on_search_finished(None)
        self.assertIn("ulaşılamadı", self.w.lbl_mod_status.text())
        self.w.on_search_finished([])
        self.assertIn("bulunamadı", self.w.lbl_mod_status.text())

    def test_cancelled_software_choice_offers_to_remove_the_new_server(self):
        from PySide6.QtWidgets import QMessageBox
        with mock.patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("Yeni", True)), \
                mock.patch("server_content.ServerSoftwareDialog") as dlg, \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as ask:
            dlg.return_value.exec.return_value = 0
            self.w.create_new_server()
        ask.assert_called_once()
        self.assertFalse(os.path.exists(os.path.join(self.servers, "Yeni")))
        self.assertEqual(self.w.server_selector.findText("Yeni"), -1)

    def test_a_typed_server_name_becomes_a_folder_windows_accepts(self):
        for typed, folder in (("nul", "nul_"), ("Paket 1.20", "Paket 1.20"), (" a/b? ", "a_b_"), ("..", None)):
            before = set(os.listdir(self.servers))
            with mock.patch("PySide6.QtWidgets.QInputDialog.getText", return_value=(typed, True)), \
                    mock.patch("server_content.ServerSoftwareDialog") as dlg, \
                    mock.patch("server_content.QMessageBox.question", return_value=QMessageBox.No):
                dlg.return_value.exec.return_value = 0
                self.w.create_new_server()
            self.assertEqual(set(os.listdir(self.servers)) - before, {folder} if folder else set(), typed)
            if folder:
                shutil.rmtree(os.path.join(self.servers, folder))
                self.w.refresh_server_list(preferred_name="Alpha")

    def test_plugin_for_another_game_version_warns(self):
        from mod_manager import ModrinthDownloadThread
        catalog = mock.Mock()
        catalog.transport.get_latest_version_file.side_effect = [None, {"url": "u", "filename": "p.jar"}]
        catalog.install_artifact.return_value = mock.Mock(ok=True, message="ok")
        got = []
        t = ModrinthDownloadThread("p", self.servers, "plugin", game_version="1.21.4", loader="purpur", catalog=catalog)
        t.download_finished.connect(lambda ok, msg: got.append((ok, msg)))
        t.run()
        self.assertTrue(got[0][0])
        self.assertIn("1.21.4", got[0][1])
        self.w.on_download_finished(*got[0])
        self.assertIn("çalışmayabilir", self.w.lbl_mod_status.text())

    def test_tps_silent_poll_updates_card_and_hides_from_console(self):
        open(os.path.join(self.servers, "Alpha", "paper.yml"), "w", encoding="utf-8").close()
        self.w.refresh_server_list(preferred_name="Alpha")
        self.assertTrue(self.w._detect_tps_support())

        class _Running:
            is_running = True
            sent = []
            def isRunning(self): return True
            def send_command(self, cmd, echo=True): self.sent.append(cmd)

        fake = _Running()
        self.w.server_thread = fake
        self.w._supports_tps_cmd = True
        self.w.log('[Server/INFO]: Done (2.1s)! For help, type "help"')
        self.assertTrue(self.w._tps_timer.isActive())
        self.assertEqual(self.w._tps_timer.interval(), 30000)
        self.assertIn("tps", fake.sent)

        self.w.log("[Server/INFO]: TPS from last 1m, 5m, 15m: 19.72, 19.85, 19.90")
        self.assertEqual(self.w.lbl_card_tps.text(), "19.7")
        self.assertEqual(self.w.lbl_card_tps_sub.text(), "Akıcı")
        self.assertNotIn("TPS from last 1m", self._console())

        self.w._user_stopped = True
        self.w.server_thread = None
        self.w.on_server_stopped()
        self.assertFalse(self.w._tps_timer.isActive())
        self.assertEqual(self.w.lbl_card_tps.text(), "—")

    def test_user_command_during_silent_tps_poll_is_shown_and_ansi_is_stripped(self):
        # Live Purpur 1.21.4: the reply to a mistyped command landed in the 5 s silent TPS window, was hidden,
        # and switched the TPS card off; Purpur's colored output also showed raw "[38;5;9m" codes.
        open(os.path.join(self.servers, "Alpha", "paper.yml"), "w", encoding="utf-8").close()
        self.w.refresh_server_list(preferred_name="Alpha")

        class _Running:
            is_running = True
            sent = []
            def isRunning(self): return True
            def send_command(self, cmd, echo=True): self.sent.append(cmd)

        self.w.server_thread = _Running()
        self.w._supports_tps_cmd = True
        self.w.log('[Server/INFO]: Done (2.1s)! For help, type "help"')  # starts the silent tps poll
        self.assertGreater(self.w._pending_silent_tps_until, 0)
        self.w.cmd_input.setText("notacommand")
        self.w.send_command()
        self.w.log("[13:12:49 INFO]: \x1b[38;5;9mUnknown or incomplete command, see below for error\x1b[0m")
        self.assertIn("Unknown or incomplete command", self._console())
        self.assertNotIn("\x1b", self._console())
        self.assertNotIn("[38;5;9m", self._console())
        self.assertTrue(self.w._supports_tps_cmd)
        self.w._user_stopped = True
        self.w.server_thread = None
        self.w.on_server_stopped()

    def test_tps_overload_fallback_without_tps_command(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.assertFalse(self.w._detect_tps_support())
        self.w.log('[Server/INFO]: Done (3.0s)! For help, type "help"')
        self.assertEqual(self.w.lbl_card_tps.text(), "—")
        self.assertEqual(self.w.lbl_card_tps_sub.text(), "Akıcı")

        self.w.log("[Server/WARN]: Can't keep up! Is the server overloaded? Running 2450ms behind")
        self.assertEqual(self.w.lbl_card_tps.text(), "—")
        self.assertEqual(self.w.lbl_card_tps_sub.text(), "Yavaş")
        self.assertIn("Can't keep up!", self._console())

        # Older than 5 minutes -> recovers to Akıcı
        self.w._overload_events = [(self.w._overload_events[0][0] - 400.0, 2450)]
        self.w._update_tps_card()
        self.assertEqual(self.w.lbl_card_tps_sub.text(), "Akıcı")

    def test_console_filter_pills_counts_search_and_autoscroll(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.w.log("[Server/WARN]: lag warning alpha")
        self.w.log("[Server/ERROR]: fatal crash beta")
        self.assertTrue(self.w._filter_count_timer.isActive())  # counted in batches, not per line
        self.w._filter_count_timer.timeout.emit()
        self.assertIn("WARN 1", self.w.chk_warn.text())
        self.assertIn("ERROR 1", self.w.chk_error.text())

        self.w.console_search_input.setText("beta")
        self.assertTrue(self.w._console_search_timer.isActive())  # debounced
        self.w._console_search_timer.stop()
        self.w._refilter_consoles()
        self.assertIn("fatal crash beta", self._console())
        self.assertNotIn("lag warning alpha", self._console())

        # New log line must obey active search filter
        self.w.log("[Server/INFO]: unrelated gamma")
        self.assertNotIn("unrelated gamma", self._console())
        self.w.log("[Server/INFO]: beta second line")
        self.assertIn("beta second line", self._console())

        self.w.console_search_input.clear()
        self.assertTrue(self.w._console_search_timer.isActive())  # debounced
        self.w._console_search_timer.stop()
        self.w._refilter_consoles()
        self.assertIn("lag warning alpha", self._console())

        self.w.btn_autoscroll.setChecked(False)
        self.assertFalse(self.w._autoscroll_enabled)
        self.assertIn("kapalı", self.w.btn_autoscroll.text())

    def test_online_player_row_kick_button_confirms_and_sends_command(self):
        from PySide6.QtWidgets import QMessageBox, QPushButton
        self.w.refresh_server_list(preferred_name="Alpha")

        class _Running:
            is_running = True
            sent = []
            def send_command(self, cmd, echo=True): self.sent.append(cmd)

        fake = _Running()
        self.w.server_thread = fake
        self.w.on_player_joined("Defne")

        item = self.w.player_list.item(0)
        row_widget = self.w.player_list.itemWidget(item)
        kick_btn = row_widget.findChild(QPushButton, "PlayerRowKickBtn")
        self.assertIsNotNone(kick_btn)

        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            kick_btn.click()
        self.assertEqual(fake.sent, [])

        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            kick_btn.click()
        self.assertEqual(fake.sent, ["kick Defne"])
        self.w.server_thread = None

    def test_upnp_ui_state_and_shutdown_cleanup_mocked(self):
        from server_net import UpnpMapping
        mapping = UpnpMapping(
            control_url="http://192.168.1.1:5000/ctl/IPConn",
            service_type="urn:schemas-upnp-org:service:WANIPConnection:1",
            port=25565,
            protocol="TCP",
            external_ip="203.0.113.9",
            internal_ip="192.168.1.24",
        )
        self.w._on_upnp_finished("open", True, mapping, "UPnP portu açıldı: 203.0.113.9:25565")
        self.assertEqual(self.w.lbl_external_address.text(), "203.0.113.9:25565")
        self.assertEqual(self.w.btn_upnp_toggle.text(), "Kapat")
        self.assertTrue(self.w.btn_copy_ext_addr.isVisibleTo(self.w) or not self.w.btn_copy_ext_addr.isHidden())

        with mock.patch("server_lifecycle.close_port_upnp") as mock_close:
            self.w.cleanup_upnp_mapping()
            mock_close.assert_called_once_with(mapping, timeout=1.5, lang="tr")
        self.assertIsNone(self.w._active_upnp_mapping)

        self.w._on_upnp_finished("open", False, None, "UPnP destekli yönlendirici bulunamadı")
        self.assertIn("yönlendirici", self.w.lbl_upnp_status.text())

    def test_restart_button_restarts_once_and_clears_on_force_stop(self):
        self.w.refresh_server_list(preferred_name="Alpha")
        self.assertFalse(self.w.btn_restart.isEnabled())

        fake = mock.Mock(is_running=True)
        fake.isRunning.return_value = True
        self.w.server_thread = fake
        self.w.btn_stop.setEnabled(True)
        self.w.btn_restart.setEnabled(True)

        with mock.patch.object(self.w, "stop_server", wraps=self.w.stop_server) as mock_stop, \
             mock.patch.object(self.w, "start_server") as mock_start:
            self.w.btn_restart.click()
            mock_stop.assert_called_once()
            self.assertTrue(self.w._pending_restart)
            self.assertFalse(self.w.btn_restart.isEnabled())

            self.w.server_thread = None
            self.w.on_server_stopped()
            mock_start.assert_called_once()
            self.assertFalse(self.w._pending_restart)

            # Flag is one-shot: a subsequent stop does not restart again
            self.w._user_stopped = True
            self.w.on_server_stopped()
            mock_start.assert_called_once()

            # Force stop clears the pending restart flag
            self.w.server_thread = fake
            self.w._pending_restart = True
            self.w.btn_stop.setText("Kapatmaya Zorla")
            self.w.stop_server()
            self.assertFalse(self.w._pending_restart)
            self.w.server_thread = None
            self.w.on_server_stopped()
            mock_start.assert_called_once()

        self.w.set_language("en")
        self.assertEqual(self.w.btn_restart.text(), "Restart")

    def test_stop_watchdog_waits_for_save_and_keeps_requested_restart(self):
        # Live NeoForge 1.21.1: the JVM hangs after "All dimensions are saved", the 10 s watchdog
        # kills it, and that kill used to cancel the restart the user asked for.
        self.w.refresh_server_list(preferred_name="Alpha")
        fake = mock.Mock(is_running=True)
        fake.isRunning.return_value = True
        fake.process.poll.return_value = None  # hangs, still alive
        self.w.server_thread = fake
        self.w.btn_stop.setEnabled(True)
        with mock.patch.object(self.w, "force_kill_server",
                               side_effect=lambda keep_restart=False: keep_restart or setattr(self.w, "_pending_restart", False)) as kill, \
             mock.patch.object(self.w, "start_server") as start:
            self.w.restart_server()
            self.w._stop_watchdog_timer.stop()

            # world not saved yet: the watchdog waits instead of killing mid-save
            self.w._on_stop_watchdog_timeout()
            kill.assert_not_called()
            self.assertTrue(self.w._stop_watchdog_timer.isActive())
            self.w._stop_watchdog_timer.stop()
            self.w._stop_requested_at = time.monotonic() - 121  # however long it takes
            self.w._on_stop_watchdog_timeout()
            kill.assert_not_called()
            self.assertIn("hâlâ dünyasını kaydediyor", self._console())
            self.w._stop_watchdog_timer.stop()

            self.w.log("[12:00:00] [Server thread/INFO]: ThreadedAnvilChunkStorage: All dimensions are saved")
            self.w._on_stop_watchdog_timeout()
            kill.assert_called_once()
            self.assertTrue(self.w._pending_restart)

            self.w.server_thread = None
            self.w.on_server_stopped()
            start.assert_called_once()

    def test_delete_backup_validates_confirms_deletes_and_respects_restore_lock(self):
        from PySide6.QtWidgets import QListWidgetItem, QMessageBox
        self.w.refresh_server_list(preferred_name="Beta")
        b1_path = os.path.join(self.servers, "Beta", "backups", "b1.zip")
        self.assertTrue(os.path.isfile(b1_path))

        # Restore lock disables and re-enables btn_delete_backup
        self.w._set_restore_lock(True)
        self.assertFalse(self.w.btn_delete_backup.isEnabled())
        self.w._set_restore_lock(False)
        self.assertTrue(self.w.btn_delete_backup.isEnabled())

        # No selection -> info message
        self.w.backup_list.setCurrentRow(-1)
        with mock.patch("server_content.QMessageBox.information") as info:
            self.w.delete_backup()
        info.assert_called_once()
        self.assertTrue(os.path.isfile(b1_path))

        # Path traversal outside backups/ -> warning, file untouched
        outside = os.path.join(self.servers, "Beta", "outside.zip")
        open(outside, "wb").close()
        bad_item = QListWidgetItem("../outside.zip")
        self.w.backup_list.addItem(bad_item)
        self.w.backup_list.setCurrentItem(bad_item)
        with mock.patch("server_content.QMessageBox.warning") as warn:
            self.w.delete_backup()
        warn.assert_called_once()
        self.assertTrue(os.path.isfile(outside))

        # Cancel confirmation -> kept; accept -> deleted and list refreshed
        self.w.refresh_backup_list()
        self.w.backup_list.setCurrentRow(0)
        with mock.patch("server_content.QMessageBox.question", return_value=QMessageBox.No):
            self.w.delete_backup()
        self.assertTrue(os.path.isfile(b1_path))

        with mock.patch("server_content.QMessageBox.question", return_value=QMessageBox.Yes):
            self.w.delete_backup()
        self.assertFalse(os.path.exists(b1_path))
        self.assertEqual(self.w.backup_list.count(), 0)

    def test_installed_mods_list_refresh_remove_and_open_folder(self):
        from PySide6.QtWidgets import QListWidgetItem, QMessageBox
        alpha_mods = os.path.join(self.servers, "Alpha", "mods")
        beta_plugins = os.path.join(self.servers, "Beta", "plugins")
        os.makedirs(alpha_mods)
        os.makedirs(beta_plugins)
        open(os.path.join(alpha_mods, "alpha.jar"), "wb").close()
        open(os.path.join(alpha_mods, "beta.jar.disabled"), "wb").close()
        open(os.path.join(alpha_mods, "notes.txt"), "w", encoding="utf-8").close()
        plugin_path = os.path.join(beta_plugins, "essentials.jar")
        open(plugin_path, "wb").close()

        # Server selection refreshes mods/ list and hides empty hint
        self.w.refresh_server_list(preferred_name="Alpha")
        items = [self.w.installed_mod_list.item(i).toolTip() for i in range(self.w.installed_mod_list.count())]
        self.assertEqual(items, ["alpha.jar", "beta.jar.disabled"])
        shown = [self.w.installed_mod_list.item(i).text() for i in range(self.w.installed_mod_list.count())]
        self.assertEqual(shown[0], "alpha")
        self.assertTrue(shown[1].startswith("beta  ("))
        self.assertTrue(self.w._installed_mod_empty_hint.label.isHidden())

        # Falls back to plugins/ when mods/ does not exist
        self.w.refresh_server_list(preferred_name="Beta")
        items = [self.w.installed_mod_list.item(i).toolTip() for i in range(self.w.installed_mod_list.count())]
        self.assertEqual(items, ["essentials.jar"])

        # Open folder calls safe_open_path with resolved plugins folder
        with mock.patch("ui_components.safe_open_path", return_value=True) as mock_open:
            self.w.open_installed_mods_folder()
        mock_open.assert_called_once_with(beta_plugins)

        # Blocked while server is running
        self.w.installed_mod_list.setCurrentRow(0)
        self.w.server_thread = mock.Mock(is_running=True)
        with mock.patch("server_content.QMessageBox.warning") as warn:
            self.w.remove_installed_mod()
        warn.assert_called_once()
        self.assertTrue(os.path.isfile(plugin_path))
        self.w.server_thread = None

        # Path traversal blocked
        escape = os.path.join(self.servers, "Beta", "escape.jar")
        open(escape, "wb").close()
        bad_item = QListWidgetItem("../escape.jar")
        self.w.installed_mod_list.addItem(bad_item)
        self.w.installed_mod_list.setCurrentItem(bad_item)
        with mock.patch("server_content.QMessageBox.warning") as warn:
            self.w.remove_installed_mod()
        warn.assert_called_once()
        self.assertTrue(os.path.isfile(escape))

        # Confirmed removal deletes file and shows empty hint
        self.w.refresh_installed_mods_list()
        self.w.installed_mod_list.setCurrentRow(0)
        with mock.patch("server_content.QMessageBox.question", return_value=QMessageBox.Yes):
            self.w.remove_installed_mod()
        self.assertFalse(os.path.exists(plugin_path))
        self.assertEqual(self.w.installed_mod_list.count(), 0)
        self.assertFalse(self.w._installed_mod_empty_hint.label.isHidden())

        # Mod download completion refreshes list
        open(os.path.join(beta_plugins, "new_plugin.jar"), "wb").close()
        self.w.on_download_finished(True, "ok")
        items = [self.w.installed_mod_list.item(i).toolTip() for i in range(self.w.installed_mod_list.count())]
        self.assertEqual(items, ["new_plugin.jar"])


class ServerSoftwareDialogTests(unittest.TestCase):
    def test_versions_come_from_the_shared_list_newest_first(self):
        import server_downloader as sd
        QApplication.instance() or QApplication([])
        cached = [{"version": v, "type": t} for v, t in (
            ("1.21.4", "release"), ("26.4.1", "release"), ("26.5-snapshot-1", "snapshot"), ("1.21.11", "release"), ("1.12.2", "release"))]
        with mock.patch.object(sd.DEFAULT_META_PROVIDER, "_memory_cache", cached):
            dlg = sd.ServerSoftwareDialog(None, "x")
            box = dlg.combo_version
            self.assertEqual([box.itemText(i) for i in range(box.count())], ["26.4.1", "1.21.11", "1.21.4"])
            box.setCurrentText("1.21.11")
            cached.insert(0, {"version": "26.5", "type": "release"})
            dlg._on_versions_ready([])
            self.assertEqual((box.itemText(0), box.currentText()), ("26.5", "1.21.11"))
            dlg.deleteLater()


    def test_windows_without_a_parent_speak_the_chosen_language(self):
        import i18n
        import card_widget
        import server_downloader as sd
        QApplication.instance() or QApplication([])
        self.addCleanup(i18n.set_language, i18n.current())
        i18n.set_language("en")
        dialog, card = sd.ServerSoftwareDialog(None, "x"), card_widget.CardWidget({"title": "A"})
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(card.deleteLater)
        self.assertEqual((dialog.lang, card.lang, card.installed_badge.text()), ("en", "en", "Installed"))

    def test_a_failed_automatic_install_tells_why(self):
        import server_downloader as sd
        QApplication.instance() or QApplication([])
        cached = [{"version": "1.20.1", "type": "release"}]
        with mock.patch.object(sd.DEFAULT_META_PROVIDER, "_memory_cache", cached):
            dialog = sd.ServerSoftwareDialog(None, "x")
        self.addCleanup(dialog.deleteLater)
        dialog.lbl_status.setText("[HATA] bir dosya indirilemedi")  # the dialog closes, so its own text is gone
        with mock.patch("server_downloader.QMessageBox.warning") as warning, mock.patch("sound_manager.SoundManager.get_instance"):
            dialog.on_finished(False)
        self.assertIn("bir dosya indirilemedi", warning.call_args[0][2])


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

    def test_forge_run_bat_gets_ram_and_custom_java(self):
        from server_thread import MinecraftServerThread
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "user_jvm_args.txt"), "w", encoding="utf-8") as f:
                f.write("# -Xmx4G\n-Xmx2G\n-XX:+UseG1GC\n")
            java = os.path.join(d, "jdk", "bin", "java.exe")
            os.makedirs(os.path.dirname(java))
            open(java, "w").close()
            t = MinecraftServerThread(d, ram_gb=6, java_path=java)
            t._write_forge_heap_args()
            t._write_forge_heap_args()  # a second start adds nothing twice
            with open(os.path.join(d, "user_jvm_args.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read().split(), ["#", "-Xmx4G", "-XX:+UseG1GC", "-Dfile.encoding=UTF-8",
                                                    "-Duser.language=en", "-Duser.country=US", "-Xms6G", "-Xmx6G"])
            # An old ModernFix hangs the start of a server too; the line goes when the mod does
            os.makedirs(os.path.join(d, "mods"))
            jar = os.path.join(d, "mods", "modernfix-forge-5.3.1+mc1.18.2.jar")
            with zipfile.ZipFile(jar, "w") as z:
                z.writestr("org/embeddedt/modernfix/forge/config/NightConfigFixer$MonitoringConfigTracker.class", b"protectFromSaving")

            def flags():
                with mock.patch("launch_pipeline.subprocess.run", return_value=mock.Mock(returncode=0)):
                    t._write_forge_heap_args(java)
                with open(os.path.join(d, "user_jvm_args.txt"), encoding="utf-8") as f:
                    return f.read().split()

            self.assertEqual([flags().count("-javaagent:vega-boost.jar=unlock") for _ in "12"], [1, 1])
            self.assertTrue(os.path.isfile(os.path.join(d, "vega-boost.jar")))
            os.remove(jar)
            self.assertNotIn("-javaagent:vega-boost.jar=unlock", flags())
            env = t._launch_env(["cmd.exe", "/c", "run.bat", "nogui"])
            self.assertTrue(env["PATH"].startswith(os.path.dirname(java)))
            self.assertIsNone(t._launch_env(["java", "-jar", "server.jar"]))

    def test_auto_upgrades_outdated_neoforge_before_launch(self):
        from server_thread import MinecraftServerThread
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "mods"))
            with zipfile.ZipFile(os.path.join(d, "mods", "createdeco.jar"), "w") as z:
                z.writestr("META-INF/neoforge.mods.toml",
                           '[[mods]]\nmodId="createdeco"\nversion="2.2.0"\n'
                           '[[dependencies.createdeco]]\nmodId="neoforge"\ntype="required"\nversionRange="[21.1.268,)"\n')
            run_bat = os.path.join(d, "run.bat")
            with open(run_bat, "w", encoding="utf-8") as f:
                f.write("java @user_jvm_args.txt @libraries/net/neoforged/neoforge/21.1.267/win_args.txt %*\n")

            t = MinecraftServerThread(d, lang="tr")
            logs = []
            t.log_ready.connect(logs.append)
            with mock.patch("runtime_provisioner.DEFAULT_PROVISIONER.provision_server_runtime") as prov:
                t._ensure_loader_up_to_date()
            prov.assert_called_once()
            self.assertEqual(prov.call_args.args[:2], ("NeoForge (Mod)", "1.21.1"))
            self.assertTrue(any("createdeco" in ln and "21.1.267" in ln for ln in logs))

            # Once already at 21.1.268, no upgrade is triggered
            with open(run_bat, "w", encoding="utf-8") as f:
                f.write("java @user_jvm_args.txt @libraries/net/neoforged/neoforge/21.1.268/win_args.txt %*\n")
            with mock.patch("runtime_provisioner.DEFAULT_PROVISIONER.provision_server_runtime") as prov:
                t._ensure_loader_up_to_date()
            prov.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class ServerModDependencyTests(unittest.TestCase):
    """Live Fabric server: a mod installed without Fabric API made the server crash on start."""

    def test_required_dependencies_are_installed_once_and_recursively(self):
        import mod_manager
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.makedirs(os.path.join(tmp.name, "mods"))
        with open(os.path.join(tmp.name, "mods", "fabric-language-kotlin-1.13.jar"), "wb") as f:
            f.write(b"kotlin")

        deps = {"ledger": [{"project_id": "fabric-api", "dependency_type": "required"},
                           {"project_id": "kotlin", "dependency_type": "required"},
                           {"project_id": "optional-thing", "dependency_type": "optional"}],
                "fabric-api": [], "kotlin": []}

        class Transport:
            def get_latest_version_file(self, pid, game_version=None, loader=None):
                return {"url": "u", "filename": f"{pid}.jar", "dependencies": deps.get(pid, [])}
            def get_versions_by_hashes(self, hashes, algorithm="sha1"):
                return {hashes[0]: {"project_id": "kotlin"}}  # the kotlin jar on disk is already that project

        installed = []
        class Catalog(mod_manager.ContentCatalog):
            def install_artifact(self, root, policy, project_id=None, overwrite=False, lang="tr", **_):
                installed.append(project_id)
                return mod_manager.InstallResult(True, "ok", filename=f"{project_id}.jar")

        th = mod_manager.ModrinthDownloadThread("ledger", tmp.name, "mod", game_version="1.21.1",
                                                loader="fabric", catalog=Catalog(transport=Transport()), lang="en")
        got = []
        th.download_finished.connect(lambda ok, msg: got.append((ok, msg)))
        th.run()
        self.assertEqual(installed, ["ledger", "fabric-api"])  # kotlin already present, optional skipped
        self.assertTrue(got[0][0])
        self.assertIn("fabric-api.jar", got[0][1])
