import inspect
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server_instance import ServerProperties, ServerInstance


class TestAuditFixesV7(unittest.TestCase):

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

    def test_installed_mods_search_filtering(self):
        """Verifies InstalledModsPanel search bar filters mod list in real-time."""
        from PySide6.QtWidgets import QApplication
        from ui_components import InstalledModsPanel
        app = QApplication.instance() or QApplication([])

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            f1 = os.path.join(tmp_dir, "Create-1.20.1-0.5.1.jar")
            f2 = os.path.join(tmp_dir, "DynamicFps-Fabric-3.9.5.jar")
            f3 = os.path.join(tmp_dir, "Sodium-1.20.1.jar")
            for fp in [f1, f2, f3]:
                with open(fp, "w") as f:
                    f.write("dummy")

            panel = InstalledModsPanel()
            panel.load_mods(tmp_dir)

            self.assertEqual(panel.mod_list.count(), 3)
            self.assertEqual(panel.mod_count_lbl.text(), "3 mod")

            # Search "create"
            panel.mod_search_input.setText("create")
            visible_items = [panel.mod_list.item(i) for i in range(3) if not panel.mod_list.item(i).isHidden()]
            self.assertEqual(len(visible_items), 1)
            from PySide6.QtCore import Qt
            self.assertIn("create", visible_items[0].data(Qt.UserRole))
            self.assertEqual(panel.mod_count_lbl.text(), "1 / 3 mod")

            # Search "fabric"
            panel.mod_search_input.setText("fabric")
            visible_items = [panel.mod_list.item(i) for i in range(3) if not panel.mod_list.item(i).isHidden()]
            self.assertEqual(len(visible_items), 1)
            self.assertEqual(panel.mod_count_lbl.text(), "1 / 3 mod")

            # Clear search
            panel.mod_search_input.setText("")
            visible_items = [panel.mod_list.item(i) for i in range(3) if not panel.mod_list.item(i).isHidden()]
            self.assertEqual(len(visible_items), 3)
            self.assertEqual(panel.mod_count_lbl.text(), "3 mod")

            # Language switch
            panel.set_language("en")
            self.assertIn("Search installed mods", panel.mod_search_input.placeholderText())
            self.assertEqual(panel.mod_count_lbl.text(), "3 mods")


if __name__ == "__main__":
    unittest.main()
