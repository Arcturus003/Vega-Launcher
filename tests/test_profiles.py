import unittest
import os
import tempfile
from unittest.mock import patch
from PySide6.QtWidgets import QWidget
import i18n
from main import AddProfileDialog
import shutil
from installed_mods import InstalledModsPanel
from ui_components import safe_open_path
from PySide6.QtWidgets import QApplication

app = QApplication.instance()
if not app:
    app = QApplication([])


class TestProfiles(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="vega_test_v10_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_profile_deletion_containment(self):
        profiles_dir = os.path.realpath(os.path.join("C:", os.sep, "app", "profiles"))
        real_base = profiles_dir + os.sep

        # Valid subfolder
        valid_profile = os.path.realpath(os.path.join(profiles_dir, "MyModpack"))
        self.assertTrue(valid_profile.startswith(real_base))

        # Attacking root .minecraft or parent
        escaping_profile = os.path.realpath(os.path.join(profiles_dir, "..", ".minecraft"))
        self.assertFalse(escaping_profile.startswith(real_base))

        # Attacking profiles_dir itself
        self.assertFalse(profiles_dir.startswith(real_base))

    def test_world_deletion_path_containment(self):
        """Verify delete_selected_world refuses to delete directories outside saves directory."""
        from PySide6.QtWidgets import QListWidgetItem
        from PySide6.QtCore import Qt

        tmp_dir = tempfile.mkdtemp()
        try:
            saves_dir = os.path.join(tmp_dir, "saves")
            outside_dir = os.path.join(tmp_dir, "outside_world")
            os.makedirs(saves_dir, exist_ok=True)
            os.makedirs(outside_dir, exist_ok=True)

            panel = InstalledModsPanel(parent=None)
            panel.pdata = {"path": tmp_dir}

            # Insert an item pointing outside saves_dir
            item = QListWidgetItem("Malicious World")
            item.setData(Qt.UserRole, outside_dir)
            panel.world_list.addItem(item)
            panel.world_list.setCurrentItem(item)

            with patch("PySide6.QtWidgets.QMessageBox.question", return_value=16384): # QMessageBox.Yes
                panel.delete_selected_world()

            # outside_dir must still exist!
            self.assertTrue(os.path.exists(outside_dir))
            panel.close()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_screenshot_deletion_path_containment(self):
        """Verify delete_selected_screenshot refuses to delete files outside screenshots directory."""
        from PySide6.QtWidgets import QListWidgetItem
        from PySide6.QtCore import Qt

        tmp_dir = tempfile.mkdtemp()
        try:
            shots_dir = os.path.join(tmp_dir, "screenshots")
            outside_file = os.path.join(tmp_dir, "important_data.txt")
            os.makedirs(shots_dir, exist_ok=True)
            with open(outside_file, "w") as f:
                f.write("safe")

            panel = InstalledModsPanel(parent=None)
            panel.pdata = {"path": tmp_dir}

            item = QListWidgetItem("Malicious Shot")
            item.setData(Qt.UserRole, outside_file)
            panel.shot_list.addItem(item)
            panel.shot_list.setCurrentItem(item)

            with patch("PySide6.QtWidgets.QMessageBox.question", return_value=16384): # QMessageBox.Yes
                panel.delete_selected_screenshot()

            # outside_file must still exist!
            self.assertTrue(os.path.exists(outside_file))
            panel.close()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_cmd_rd_quoting_no_double_quotes(self):
        """Verify profile directory fallback deletion passes path without extra manual quotes."""
        from profile_store import ProfileAndConfigStore
        store = ProfileAndConfigStore()
        tmp = tempfile.mkdtemp(prefix="store_del_test_")
        target_dir = os.path.join(tmp, "Test Folder With Spaces")
        os.makedirs(target_dir, exist_ok=True)
        store.profiles_dir = tmp

        with patch("shutil.rmtree"), \
             patch("profile_store.os.path.exists", side_effect=[True, True, False]), \
             patch("subprocess.run") as mock_sub:
            ok, reason = store.delete_profile_directory(target_dir)
            self.assertTrue(ok)
            self.assertEqual(reason, "")
            # Verify subprocess was called without surrounding quotes in the argument
            call_args = mock_sub.call_args[0][0]
            self.assertEqual(call_args[0], "cmd.exe")
            self.assertEqual(call_args[5], os.path.realpath(target_dir))
            self.assertFalse(call_args[5].startswith('"'))
        shutil.rmtree(tmp, ignore_errors=True)

    def test_safe_open_path_subprocess_fallback(self):
        with patch("os.startfile", side_effect=OSError("No startfile")):
            with patch("subprocess.Popen") as mock_popen:
                res = safe_open_path(os.path.join(self.temp_dir, "test folder & more"), cooldown=0.0)
                self.assertTrue(res)
                mock_popen.assert_called_once()
                args, kwargs = mock_popen.call_args
                self.assertEqual(args[0][0], "explorer.exe")
                self.assertFalse(kwargs.get("shell", True))



class TestProfileDialogLocalization(unittest.TestCase):
    def tearDown(self):
        app.processEvents()

    def test_add_profile_dialog_localization(self):
        i18n.set_language("en")
        self.addCleanup(i18n.set_language, "tr")
        parent_en = QWidget()
        parent_en.settings = {"language": "en"}
        dlg_en = AddProfileDialog(parent=parent_en)
        self.assertEqual(dlg_en.windowTitle(), "Add New Profile")
        self.assertEqual(dlg_en.save_btn.text(), "Save")
        self.assertEqual(dlg_en.cancel_btn.text(), "Cancel")

        i18n.set_language("tr")
        parent_tr = QWidget()
        parent_tr.settings = {"language": "tr"}
        dlg_tr = AddProfileDialog(parent=parent_tr)
        self.assertEqual(dlg_tr.windowTitle(), "Yeni Profil Ekle")
        self.assertEqual(dlg_tr.save_btn.text(), "Kaydet")
        self.assertEqual(dlg_tr.cancel_btn.text(), "İptal")
