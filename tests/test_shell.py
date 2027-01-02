import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QProgressDialog  # noqa: E402

import i18n  # noqa: E402
import ui_components  # noqa: E402
from mod_manager import InstallResult  # noqa: E402


class _Blocking(QThread):
    def __init__(self, release):
        super().__init__()
        self.release = release

    def run(self):
        self.release.wait(5)


class ExitTests(unittest.TestCase):
    def test_process_ends_while_qt_opens_the_sound_devices(self):
        code = ("from PySide6.QtCore import QCoreApplication\nfrom PySide6.QtMultimedia import QMediaDevices\n"
                "from ui_components import exit_now\napp = QCoreApplication([])\nQMediaDevices.audioOutputs()\nexit_now(3)")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        done = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, timeout=30)  # a stuck one raises
        self.assertEqual(done.returncode, 3, done.stderr)


class ShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("tr")

    def test_play_button_texts_fit_and_pixel_font_has_their_letters(self):
        from PySide6.QtGui import QFontDatabase, QRawFont
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, "assets", "fonts", "VegaPixel.ttf")
        QFontDatabase.addApplicationFont(path)
        glyphs = QRawFont(path, 20.0)
        bar = ui_components.ActionBar()
        with open(os.path.join(root, "style.qss"), encoding="utf-8") as f:
            bar.setStyleSheet(f.read())
        button = bar.play_btn
        for text in ("OYNA", "PLAY", "OYUNDA", "IN GAME", "MOD HATASI", "MOD ERROR", "Modlar denetleniyor...", "Giriş doğrulanıyor...",
                     "Validating login...", "OYNA"):
            button.setText(text)
            button.ensurePolished()
            self.assertEqual(bool(button.property("busy")), text.endswith("..."))
            if not button.property("busy"):  # the busy texts use Segoe UI, which the offscreen test platform does not have
                self.assertLess(button.fontMetrics().horizontalAdvance(text), button.width(), text)
        for c in "ABCÇDEFGĞHIİJKLMNOÖPQRSŞTUÜVWXYZabcçdefgğhıijklmnoöpqrsştuüvwxyz0123456789&,.-!?":
            self.assertTrue(glyphs.supportsCharacter(ord(c)), c)
        bar.deleteLater()

    def test_play_button_states_follow_language(self):
        bar = ui_components.ActionBar()
        for en_txt, tr_txt in (("Validating login...", "Giriş doğrulanıyor..."), ("MOD ERROR", "MOD HATASI"),
                               ("Checking mods...", "Modlar denetleniyor..."), ("Updating...", "Güncelleniyor..."),
                               ("PLAY", "OYNA")):
            bar.play_btn.setText(en_txt)
            bar.set_language("tr")
            self.assertEqual(bar.play_btn.text(), tr_txt)
            bar.set_language("en")
            self.assertEqual(bar.play_btn.text(), en_txt)
        bar.deleteLater()

    def test_icon_threads_survive_shutdown_cleanup(self):
        from card_widget import CardWidget
        release = threading.Event()
        th = _Blocking(release)
        th.start()
        CardWidget._active_threads.add(th)
        with mock.patch.object(th, "wait", return_value=False):  # still blocked on HTTP after 500 ms
            CardWidget.cleanup_all_threads()
        self.assertEqual(len(CardWidget._active_threads), 0)
        self.assertIn(th, ui_components._PARKED_THREADS)  # still referenced, so not destroyed running
        release.set()
        self.assertTrue(th.wait(5000))


class UserCardTests(unittest.TestCase):
    def test_face_is_shown_and_saved(self):
        with open("assets/check.png", "rb") as f:
            png = f.read()
        image = lambda c: c.avatar_lbl.pixmap().toImage()
        with tempfile.TemporaryDirectory() as tmp, mock.patch("ui_components.SkinPreviewThread.start") as start:
            card = ui_components.UserCard()
            card.faces_dir = os.path.join(tmp, "faces")
            unknown = image(card)
            self.assertFalse(unknown.isNull())  # the black face with the question mark
            card.update_user("Steve", True, "offline")
            card._on_face_loaded("Alex", png)  # late answer for another account
            card._on_face_loaded("Steve", b"not an image")
            self.assertEqual(image(card), unknown)
            self.assertFalse(os.path.exists(card.faces_dir))
            card._on_face_loaded("Steve", png)
            card.set_language("en")
            card.update_user("Steve", True, "offline")
            face = image(card)
            self.assertNotEqual(face, unknown)
            self.assertEqual(start.call_count, 1)
            card.update_user(None, False)
            self.assertEqual(image(card), unknown)

            again = ui_components.UserCard()  # next start, no internet
            again.faces_dir = card.faces_dir
            again.update_user("Steve", True, "offline")
            self.assertEqual(image(again), face)
            again.update_user("../Steve", True, "offline")
            self.assertEqual((image(again), again._face_file()), (unknown, ""))
            card.deleteLater()
            again.deleteLater()


class WindowTests(unittest.TestCase):
    """The real window on a temp data dir; the user's launcher_config.json is never touched."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        # .minecraft and servers/ come from APPDATA, not data_dir: keep them off the real profile
        cls.env = mock.patch.dict(os.environ, {"APPDATA": cls.tmp.name, "USERPROFILE": cls.tmp.name})
        cls.env.start()
        import main
        cls.main = main
        with mock.patch.object(main.QTimer, "singleShot"):  # no background update/prewarm timers
            cls.w = main.VegaLauncher(data_dir=cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.w._is_closing = True
        cls.w.deleteLater()
        QApplication.processEvents()
        cls.env.stop()
        cls.tmp.cleanup()

    def _config(self):
        with open(self.w._get_profile_store().config_file, encoding="utf-8") as f:
            return json.load(f)

    def test_isolated_window_never_uses_the_real_minecraft_dir(self):
        # saves rewrite <mc_dir>/launcher_profiles.json; the real one lost its [Vega] profiles to test runs
        self.assertTrue(os.path.normcase(self.w.mc_dir).startswith(os.path.normcase(self.tmp.name)))
        self.assertEqual(self.w._get_profile_store().mc_dir, self.w.mc_dir)

    def test_signing_out_while_the_mods_are_checked_stops_the_launch(self):
        w = self.w
        self._two_profiles()
        pdata = w.profiles["IŞIK"]
        self.addCleanup(setattr, w, "ms_login", w.ms_login)
        self.addCleanup(w._reset_play_button)
        with mock.patch.object(w, "_do_launch") as launch, \
                mock.patch.object(w.launch_pipeline, "is_engine_installed", return_value=True), \
                mock.patch("java_provisioner.DEFAULT_JAVA_PROVISIONER.resolve_java_runtime", return_value=(21, "java")):
            for login, starts in (({}, False), ({"type": "offline", "name": "Steve", "id": "x"}, True)):
                w.ms_login, w._is_launching = login, True
                w._launch_after_scan("IŞIK", pdata, "1.21.1", "", False, [], None, 0, "")
                self.assertEqual((launch.called, w._is_launching), (starts, starts))

    def test_mods_are_not_updated_while_the_game_starts_or_runs(self):
        import installed_mods
        w, panel = self.w, self.w.installed_mods_panel
        self._two_profiles()
        w.profile_list.setCurrentItem(w._get_profile_item("IŞIK"))
        w.on_profile_selected(force=True)
        panel._update_files = {"a.jar": {"version": "2"}}
        self.addCleanup(setattr, panel, "_update_files", {})
        self.addCleanup(setattr, panel, "_apply_thread", None)
        box = self.main.QMessageBox
        with mock.patch.object(installed_mods.ModUpdateApplyThread, "start") as start, \
                mock.patch.object(box, "information") as told, mock.patch.object(box, "question", return_value=box.Yes):
            for flag in ("_is_launching", "_is_game_running"):
                with mock.patch.object(w, flag, True):
                    panel._update_all_mods()
            self.assertEqual((start.called, told.call_count), (False, 2))
            panel._update_all_mods()
        start.assert_called_once()

    def test_profile_changes_are_saved(self):
        w = self.w
        w._get_profile_store().create_profile(w.profiles, "p1", {"name": "Pack", "ram": 2048, "version": "1.21.1",
                                                "path": os.path.join(self.tmp.name, "profiles", "Pack")},
                                         w.ms_login, w.settings)
        w.update_profile_runtime("p1", "fabric-loader-0.16.10-1.21.1", "Fabric")
        saved = self._config()["profiles"]["p1"]
        self.assertEqual((saved["version"], saved["loader"]), ("fabric-loader-0.16.10-1.21.1", "fabric"))
        w.settings["theme"] = "x"
        w.save_config()
        self.assertEqual(self._config()["settings"]["theme"], "x")

    def test_banner_in_a_folder_with_an_apostrophe_is_drawn(self):
        from profile_dialogs import EditProfileDialog
        folder = os.path.join(self.tmp.name, "Arda'nın Resimleri")
        os.makedirs(folder)
        banner = os.path.join(folder, "banner.png")
        image = QImage(64, 64, QImage.Format_RGB32)
        image.fill(QColor("#00ff00"))
        self.assertTrue(image.save(banner))
        self.w._update_hero_card_banner({"banner": banner})
        self.addCleanup(self.w._update_hero_card_banner)
        dialog = EditProfileDialog("Pack", 2048, "", banner, self.w)
        self.addCleanup(dialog.deleteLater)
        for card in (self.w.hero_card, dialog.banner_preview):
            card.resize(300, 120)
            shot = card.grab().toImage()
            colors = {shot.pixelColor(x, y).name() for x in range(0, shot.width(), 4) for y in range(0, shot.height(), 4)}
            self.assertIn("#00ff00", colors)

    def test_store_tabs_remember_their_source(self):
        w = self.w
        with mock.patch.object(self.main.ModrinthBrowser, "search"):
            w.mod_browser.btn_source_curseforge.click()
            w.save_config()
            with mock.patch.object(self.main.QTimer, "singleShot"):
                again = self.main.VegaLauncher(data_dir=self.tmp.name)
            self.assertEqual([b.current_source for b in (again.pack_browser, again.mod_browser, again.shader_browser)],
                             ["modrinth", "curseforge", "modrinth"])
            self.assertEqual(again.mod_browser.btn_source_curseforge.styleSheet(), w.mod_browser.btn_source_curseforge.styleSheet())
            again._is_closing = True
            again.deleteLater()
            w.mod_browser.btn_source_modrinth.click()
            w.save_config()
        self.assertEqual(self._config()["settings"]["mod_source"], "modrinth")

    def _two_profiles(self):
        for n in ("İstanbul", "IŞIK"):
            path = os.path.join(self.w.profiles_dir, n)
            os.makedirs(os.path.join(path, "mods"), exist_ok=True)
            self.w._get_profile_store().create_profile(self.w.profiles, n, {"name": n, "ram": 2048, "version": "1.21.1", "path": path},
                                                  self.w.ms_login, self.w.settings)
        self.w.refresh_profile_list()

    def test_profile_search_ignores_turkish_case(self):
        self._two_profiles()
        for text, pid in (("istanbul", "İstanbul"), ("ışık", "IŞIK")):
            self.w.filter_profiles(text)
            self.assertFalse(self.w._get_profile_item(pid).isHidden(), text)
        self.assertTrue(self.w._get_profile_item("İstanbul").isHidden())
        self.w.filter_profiles("")

    def test_particles_rest_while_the_window_is_minimized(self):
        w, app = self.w, QApplication.instance()
        self.addCleanup(w.hide)
        w.particle_overlay.set_enabled(True)
        for step, runs in ((w.show, True), (w.showMinimized, False), (w.showNormal, True), (w.hide, False)):
            step()
            app.processEvents()
            self.assertEqual(w.particle_overlay.timer.isActive(), runs, step.__name__)

    def test_crash_selects_the_profile_that_crashed(self):
        w = self.w
        self._two_profiles()
        w.profile_list.setCurrentItem(w._get_profile_item("İstanbul"))
        w.on_profile_selected()
        w.tracker_thread = mock.Mock(exit_code=1)
        with mock.patch("crash_analyzer.VegaCrashDetectiveModal"), mock.patch.object(w, "isVisible", return_value=True), \
             mock.patch.object(w, "show"), mock.patch.object(w, "showNormal"):
            w.on_game_closed("IŞIK", 5)
        w.tracker_thread = None
        self.assertEqual((w.get_selected_profile()[0], w.installed_mods_panel.pid, w.hero_title.text()), ("IŞIK",) * 3)

    def test_a_mod_that_hangs_while_the_game_closes_is_no_crash(self):
        w = self.w
        self._two_profiles()
        reports = os.path.join(w.profiles["IŞIK"]["path"], "crash-reports")
        os.makedirs(reports)
        w.tracker_thread = mock.Mock(exit_code=4294967288)
        for description, crashed in (("Client shutdown from post-main", False), ("Ticking entity", True)):
            with open(os.path.join(reports, "crash-1-client.txt"), "w") as f:
                f.write(f"---- Minecraft Crash Report ----\n\nDescription: {description}\n\njava.lang.Error: Watchdog\n")
            with mock.patch("crash_analyzer.VegaCrashDetectiveModal") as modal, mock.patch.object(w, "isVisible", return_value=True), \
                 mock.patch.object(w, "show"), mock.patch.object(w, "showNormal"):
                w.on_game_closed("IŞIK", 5)
            self.assertEqual(modal.called, crashed, description)
        w.tracker_thread = None

    def test_both_delete_questions_name_the_worlds_and_backups(self):
        from profile_dialogs import EditProfileDialog
        w = self.w
        self._two_profiles()
        w.profile_list.setCurrentItem(w._get_profile_item("IŞIK"))
        dialog = EditProfileDialog("Pack", 2048, "", "", w)
        self.addCleanup(dialog.deleteLater)
        dialog.name_input.setText("Typed")
        self.addCleanup(i18n.set_language, i18n.current())
        for lang, words in (("en", ("worlds", "backups")), ("tr", ("dünyaları", "yedekleri"))):
            i18n.set_language(lang)
            with mock.patch.object(self.main.QMessageBox, "question", return_value=self.main.QMessageBox.No) as asked:
                w.delete_profile()
                dialog._on_delete_clicked()
            self.assertEqual(asked.call_count, 2)
            for call in asked.call_args_list:
                for word in words:
                    self.assertIn(word, call[0][2].lower())
            self.assertIn("'Pack'", asked.call_args[0][2])  # the saved name, not the one being typed
        self.assertIn("IŞIK", w.profiles)
        self.assertFalse(dialog.delete_requested)

    def test_profile_is_not_deleted_while_the_game_runs(self):
        w = self.w
        self._two_profiles()
        w.profile_list.setCurrentItem(w._get_profile_item("IŞIK"))
        with mock.patch.object(w, "_is_game_running", True, create=True), mock.patch.object(self.main.QMessageBox, "warning") as warned:
            w.delete_profile(confirmed=True)
        warned.assert_called_once()
        self.assertIn("IŞIK", w.profiles)
        self.assertTrue(os.path.isdir(w.profiles["IŞIK"]["path"]))

    def test_shortcut_goes_to_the_real_desktop(self):
        self._two_profiles()
        self.w.profile_list.setCurrentItem(self.w._get_profile_item("IŞIK"))
        desk = os.path.join(self.tmp.name, "OneDrive", "Desktop")
        os.makedirs(desk, exist_ok=True)
        with mock.patch.object(self.main.QStandardPaths, "writableLocation", return_value=desk), \
             mock.patch.object(self.main.QMessageBox, "information"), mock.patch.object(self.main.QMessageBox, "warning"), \
             mock.patch.object(self.main.QMessageBox, "critical") as failed:
            self.w.create_profile_shortcut()
            # letters outside the Windows code page: no Windows language covers both names
            for name in ("日本", "Bob's ’; exit; ’"):  # PowerShell takes ' and ’ for the end of a text
                with mock.patch.dict(self.w.profiles["IŞIK"], {"name": name}):
                    self.w.create_profile_shortcut()
        failed.assert_not_called()
        self.assertEqual(sorted(os.listdir(desk)), sorted(["IŞIK.lnk", "日本.lnk", "Bob's ’; exit; ’.lnk"]))

    def test_profile_refresh_does_not_open_the_mods_drawer_on_other_pages(self):
        w = self.w
        w._get_profile_store().create_profile(w.profiles, "p2", {"name": "Drawer", "ram": 2048, "version": "1.21.1",
                                                "path": os.path.join(self.tmp.name, "profiles", "Drawer")},
                                         w.ms_login, w.settings)
        w.refresh_profile_list()
        w.profile_list.setCurrentRow(0)
        w.switch_tab("server")
        w.on_profile_selected(force=True)  # what a game start/exit refresh does
        self.assertTrue(w.right_stack.isHidden())
        w.switch_tab("home")
        self.assertFalse(w.right_stack.isHidden())
        w.switch_tab("server")

    def test_server_page_is_built_on_first_use_but_an_open_router_port_is_closed_at_once(self):
        data = os.path.join(self.tmp.name, ".vega_launcher")
        os.makedirs(data, exist_ok=True)
        record = os.path.join(data, "upnp_open_port.json")
        from server_net import UpnpMapping
        mapping = {f.name: "x" for f in dataclasses.fields(UpnpMapping)}

        def window():
            with mock.patch.object(self.main.QTimer, "singleShot"), mock.patch("server_lifecycle.UpnpWorkerThread") as worker, \
                    mock.patch.object(self.main.BackupManager, "recover_interrupted_restores") as recover:
                w = self.main.VegaLauncher(data_dir=self.tmp.name)
            self.addCleanup(w.deleteLater)
            w._is_closing = True
            return w, worker, recover
        w, worker, recover = window()
        self.assertIsNone(w.server_page)
        recover.assert_called_once_with(os.path.join(data, "servers"))
        w.switch_tab("settings")
        w.switch_tab("server")
        self.assertIs(w.stack.currentWidget(), w.server_page)
        self.assertEqual((w.stack.count(), w.stack.indexOf(w.settings_page)), (6, 5))
        with open(record, "w") as f:
            json.dump(mapping, f)
        self.addCleanup(lambda: os.path.exists(record) and os.remove(record))
        w, worker, _ = window()
        self.assertIsNotNone(w.server_page)
        worker.return_value.start.assert_called_once_with()

    def test_store_tabs_open_with_the_drawer_closed(self):
        w = self.w
        browsers = {"packs": w.pack_browser, "mods": w.mod_browser, "shaders": w.shader_browser}
        for key, browser in browsers.items():
            w.right_stack.show()
            with mock.patch.object(browser, "refresh_if_needed") as refresh, mock.patch.object(browser, "set_columns") as columns:
                w.switch_tab(key)
            refresh.assert_called_once()
            columns.assert_called_once_with(4)
            self.assertTrue(w.right_stack.isHidden())
            self.assertIs(w.stack.currentWidget(), browser)
        w.switch_tab("server")

    def test_cancelled_modpack_install_leaves_no_profile_folder(self):
        w = self.w
        folder = os.path.join(self.tmp.name, "profiles", "Cancelled")
        os.makedirs(os.path.join(folder, "mods"))
        w.dl_thread = mock.Mock(_cancelled=True, resolved_version_id=None)
        self.addCleanup(delattr, w, "dl_thread")
        w.pending_modpack = ("Cancelled", folder, None, None, None, 4096)
        w.on_modpack_finished(False, "Modpack kurulumu iptal edildi.", "")
        self.assertFalse(os.path.exists(folder))

        kept = os.path.join(self.tmp.name, "profiles", "Existing")
        os.makedirs(kept)
        w.pending_modpack = ("Existing", kept, "p", "v", "pid", None)  # an update never deletes the profile
        w.on_modpack_finished(False, "iptal", "")
        self.assertTrue(os.path.exists(kept))

        w.dl_thread = mock.Mock(_cancelled=False, resolved_version_id=None, last_result=None)
        with mock.patch.object(self.main.QMessageBox, "critical") as err:  # a failed file's name is not a cancel
            w.on_modpack_finished(False, "CancelBlockUpdate-1.0.jar", "")
        err.assert_called_once()

    def test_pack_update_names_the_players_mods_and_forgets_the_old_game_version(self):
        w = self.w
        prof = os.path.join(self.tmp.name, "profiles", "Upd")
        os.makedirs(os.path.join(prof, "mods"))
        for name in ("pack.jar", "mine.jar"):
            open(os.path.join(prof, "mods", name), "wb").close()
        with open(os.path.join(prof, ".vega_pack_files.json"), "w") as f:
            f.write('["mods/pack.jar"]')
        pdata = {"name": "Upd", "path": prof, "version": "fabric-loader-0.16.9-1.20.1", "game_version": "1.20.1",
                 "loader": "fabric", "ram": 4096}
        w.profiles["upd"] = pdata
        self.addCleanup(w.profiles.pop, "upd", None)
        with mock.patch.object(self.main.QMessageBox, "question", return_value=self.main.QMessageBox.No) as ask:
            w.update_modpack("upd", "PACK", "v2")
        self.assertIn("mine.jar", ask.call_args[0][2])
        self.assertNotIn("pack.jar", ask.call_args[0][2])
        from mod_manager import InstallResult
        for own in ("Real Name", ""):  # a pack that says nothing keeps the name it had
            w.pending_modpack = ("Upd", prof, "PACK", "v2", "upd", None)
            w.dl_thread = mock.Mock(resolved_version_id=None, last_result=InstallResult(True, "ok", pack_name=own))
            with mock.patch.object(self.main.QMessageBox, "information"):
                w.on_modpack_finished(True, "ok", "fabric-loader-0.16.9-1.21.1")
            self.assertEqual((pdata["name"], pdata["pack_name"]), ("Upd", "Real Name"))
        self.assertEqual(self.main.CompatibilityPolicy.for_profile(pdata, "mod").game_version, "1.21.1")

    def test_imported_profile_remembers_its_engine_build(self):
        from runtime_provisioner import RuntimeProvisioner
        w = self.w
        for loader, mc, build in (("fabric", "1.20.1", "0.16.10"), ("quilt", "1.20.1", "0.26.0"),
                                  ("forge", "1.20.1", "47.2.0"), ("neoforge", "1.21.1", "21.1.100")):
            data = {"name": f"Imp {loader}", "version": mc, "loader": loader, "loader_version": build, "ram": 4096,
                    "imported_path": os.path.join(self.tmp.name, "profiles", f"Imp {loader}")}
            os.makedirs(data["imported_path"])
            dialog = mock.Mock(**{"exec.return_value": self.main.QDialog.Accepted, "get_data.return_value": data})
            with mock.patch.object(self.main, "AddProfileDialog", return_value=dialog), \
                    mock.patch.object(w, "install_engine_for_profile") as install:  # its download fails
                w.add_profile()
            pid = install.call_args[0][0]
            self.addCleanup(w.profiles.pop, pid, None)
            self.assertEqual(install.call_args[0][1:], (mc, loader, build))
            version = w.profiles[pid]["version"]
            self.assertTrue(w.launch_pipeline.is_loader_version(version))
            self.assertEqual(RuntimeProvisioner.loader_build(loader, mc, version), build)

    def test_pack_update_follows_the_packs_new_loader(self):
        w = self.w
        prof = os.path.join(self.tmp.name, "profiles", "Ldr")
        os.makedirs(prof)
        self.addCleanup(w.profiles.pop, "ldr", None)
        for old, version, want in (("forge", "neoforge-21.1.1", "neoforge"), ("quilt", "fabric-loader-0.16.10-1.21.1", "fabric"),
                                   ("forge", "Forge 10.13.4.1614-1.7.10", "forge")):
            w.profiles["ldr"] = {"name": "Ldr", "path": prof, "version": f"{old}-1.20.1", "loader": old, "ram": 4096}
            w.pending_modpack = ("Ldr", prof, "PACK", "v2", "ldr", None)
            with mock.patch.object(self.main.QMessageBox, "information"):
                w.on_modpack_finished(True, "ok", version)
            self.assertEqual(w.profiles["ldr"]["loader"], want)

    def test_download_button_text_follows_the_open_project(self):
        panel = self.w.detail_panel
        self.addCleanup(setattr, panel, "current_project", panel.current_project)
        texts = []
        for ptype in ("modpack", "mod"):
            panel.current_project = {"project_type": ptype}
            panel.reset_download_text()
            texts.append(panel.download_btn.text())
        self.assertNotEqual(*texts)
        panel.current_project = {"project_type": "modpack"}
        self.w.dl_thread = mock.Mock(last_result=mock.Mock(already_exists=True, conflicting_file="a.jar", filename="a.jar"))
        self.addCleanup(delattr, self.w, "dl_thread")
        with mock.patch.object(self.main.QMessageBox, "information"):
            self.w.on_download_finished(True, "ok")  # a mod download ends while a pack is open
        self.assertEqual(panel.download_btn.text(), texts[0])

    def test_update_button_finds_the_profile_that_is_behind(self):
        w = self.w
        old = w.profiles
        w.profiles = {pid: {"name": pid, "version": "1.21.1", "path": os.path.join(self.tmp.name, pid), "project_id": "PACK"}
                      for pid in ("uptodate", "behind")}
        hit = {"project_id": "PACK", "slug": "pack", "title": "Pack", "project_type": "modpack"}
        try:
            w.on_update_available("behind", "v2")
            w.pack_browser.populate([hit, dict(hit, project_id="OTHER")])  # a new search keeps the button
            self.assertEqual([c.update_btn.isHidden() for c in w.pack_browser.cards], [False, True])
            with mock.patch.object(w, "update_modpack") as update:
                w.on_browser_update_requested(hit)
            update.assert_called_once_with("behind", "PACK", "v2")
        finally:
            w.profiles, w.available_updates = old, {}

    def test_pack_update_is_refused_while_the_game_runs(self):
        w = self.w
        with mock.patch.dict(w.profiles, {"p": {"name": "P", "path": self.tmp.name}}), \
                mock.patch.object(w, "_is_game_running", True), \
                mock.patch.object(self.main, "DownloadModpackThread") as thread, \
                mock.patch.object(self.main.QMessageBox, "information") as info:
            w.update_modpack("p", "PACK", "v2")
        info.assert_called_once()
        thread.assert_not_called()

    def test_pack_update_is_refused_while_its_mods_update(self):
        w = self.w
        with mock.patch.dict(w.profiles, {"p": {"name": "P", "path": self.tmp.name}}), \
                mock.patch.object(w.installed_mods_panel, "is_updating_mods", return_value=True), \
                mock.patch.object(self.main, "DownloadModpackThread") as thread, \
                mock.patch.object(self.main.QMessageBox, "information") as info:
            w.update_modpack("p", "PACK", "v2")
        info.assert_called_once()
        thread.assert_not_called()

    def test_second_download_is_refused_while_one_runs(self):
        w = self.w
        w.dl_thread = running = mock.Mock()
        self.addCleanup(delattr, w, "dl_thread")
        with mock.patch.dict(w.profiles, {"p": {"name": "P", "path": self.tmp.name}}), \
                mock.patch.object(self.main, "DownloadModpackThread") as pack, \
                mock.patch.object(self.main, "DownloadModThread") as mod, \
                mock.patch("PySide6.QtWidgets.QFileDialog.getOpenFileName") as pick, \
                mock.patch.object(self.main.QMessageBox, "information") as info:
            w.download_project({"project_type": "modpack", "project_id": "P", "title": "Pack"})
            w.download_project({"project_type": "mod", "project_id": "M", "title": "Mod"})
            w.install_from_file()
            w.update_modpack("p", "PACK", "v2")
        self.assertEqual(info.call_count, 4)
        for never in (pack, mod, pick):
            never.assert_not_called()
        self.assertIs(w.dl_thread, running)

    def test_pack_keeps_its_name_in_a_folder_java_can_open(self):
        w = self.w
        with mock.patch.object(self.main, "DownloadModpackThread"), mock.patch.object(self.main, "VegaInstallModal"):
            w.download_project({"project_type": "modpack", "project_id": "P", "title": "Çılgın Şehir: 红石"})
        name, path = w.pending_modpack[:2]
        self.addCleanup(shutil.rmtree, path)
        del w.dl_thread
        self.assertEqual(name, "Çılgın Şehir_ 红石")
        self.assertTrue(os.path.basename(path).isascii())

    def test_finished_modpack_install_drops_the_marker(self):
        w = self.w
        folder = os.path.join(self.tmp.name, "profiles", "Fresh")
        w.profile_store.begin_install(folder)
        w.pending_modpack = ("Fresh", folder, None, None, None, 4096)
        with mock.patch.object(self.main.QMessageBox, "information"):
            w.on_modpack_finished(True, "ok", "fabric-loader-0.16.10-1.21.1")
        self.assertIn("Fresh", [p["name"] for p in self._config()["profiles"].values()])
        self.assertEqual(os.listdir(folder), [])

    def test_curseforge_page_is_offered_only_when_the_author_allows_nothing_else(self):
        w, box = self.w, self.main.QMessageBox
        other = {"source": "curseforge", "website_url": "https://www.curseforge.com/other"}
        self._two_profiles()
        w.profile_list.setCurrentItem(w._get_profile_item("IŞIK"))
        with mock.patch.object(w, "_start_mod_download"):
            w.download_project({"project_type": "mod", "project_id": "1", "title": "Xyzzy", "source": "curseforge",
                                "website_url": "https://www.curseforge.com/x"})
        self.addCleanup(lambda: w.__dict__.pop("dl_thread", None))
        self.addCleanup(lambda: w.__dict__.pop("_download_page", None))
        for website_only in (False, True):
            w.dl_thread = mock.Mock(last_result=InstallResult(ok=False, message="m", website_only=website_only))
            with mock.patch.object(w.detail_panel, "current_project", other), \
                    mock.patch("PySide6.QtGui.QDesktopServices.openUrl") as opened, \
                    mock.patch.object(box, "question", return_value=box.Yes) as offer, mock.patch.object(box, "critical") as error:
                w.on_download_finished(False, "m")
            self.assertEqual((offer.called, error.called), (website_only, not website_only))
        self.assertEqual(opened.call_args.args[0].toString(), "https://www.curseforge.com/x")  # not the card clicked meanwhile

    def test_another_version_of_an_installed_mod_can_be_replaced(self):
        w = self.w
        res = mock.Mock(already_exists=True, conflicting_file="sodium-fabric-0.6.5.jar", filename="sodium-fabric-0.6.13.jar")
        w.dl_thread = first = mock.Mock(last_result=res, project_id="S")
        self.addCleanup(delattr, w, "dl_thread")
        self.addCleanup(w.detail_panel.download_btn.setEnabled, True)
        box = self.main.QMessageBox
        with mock.patch.object(box, "question", return_value=box.No) as ask, \
                mock.patch.object(self.main, "DownloadModThread") as thread:
            w.on_download_finished(False, "already installed")
            thread.assert_not_called()
            ask.return_value = box.Yes
            w.on_download_finished(False, "already installed")
        self.assertIn("sodium-fabric-0.6.5.jar", ask.call_args[0][2])
        self.assertEqual(thread.call_args[1]["project_id"], "S")
        self.assertIs(thread.call_args[1]["target_root"], first.target_root)
        self.assertTrue(thread.call_args[1]["overwrite"])

    def test_enter_never_confirms_a_question_without_a_chosen_default(self):
        """Qt makes Yes the default when none is given, so Enter would delete a world or a server."""
        import ast
        import glob
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        missing = []
        for path in glob.glob(os.path.join(root, "*.py")):
            with open(path, encoding="utf-8-sig") as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("question", "warning") \
                        and len(node.args) == 4 and "Yes" in ast.unparse(node.args[3]) and not node.keywords:
                    missing.append(f"{os.path.basename(path)}:{node.lineno}")
        self.assertEqual(missing, [])

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_replacing_a_mod_the_game_holds_keeps_one_version_and_says_so(self):
        w = self.w
        mods = os.path.join(self.tmp.name, "lockmods")
        os.makedirs(mods)
        old, new = os.path.join(mods, "a-1.jar"), os.path.join(mods, "a-2.jar")
        for path in (old, new):
            open(path, "wb").close()
        w._replaced_mod_file = old
        w.dl_thread = mock.Mock(last_result=mock.Mock(already_exists=False, conflicting_file="", filename="a-2.jar"))
        self.addCleanup(delattr, w, "dl_thread")
        with open(old, "rb"), mock.patch.object(self.main.QMessageBox, "critical") as err:
            w.on_download_finished(True, "ok")
        self.assertIn("a-1.jar", err.call_args[0][2])
        self.assertEqual(os.listdir(mods), ["a-1.jar"])

    def test_engine_install_dialog_stays_until_install_ends(self):
        shown = []
        with mock.patch.object(self.main, "RuntimeInstallThread"), \
             mock.patch.object(self.w, "_find_installed_engine_version", return_value=None), \
             mock.patch.object(QProgressDialog, "exec", lambda dlg: shown.append(dlg)):
            self.w.install_engine_for_profile("p1", "1.21.1", "fabric")
        self.assertEqual(len(shown), 1)
        self.assertFalse(shown[0].autoClose())
        self.assertFalse(shown[0].autoReset())
        shown[0].deleteLater()


if __name__ == "__main__":
    unittest.main()
