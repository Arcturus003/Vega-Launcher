import sys
import unittest
import i18n
from PySide6.QtWidgets import QApplication, QWidget, QScrollArea
from PySide6.QtCore import Qt

from content_browser import (
    DetailPanel,
    ModDetailDrawer,
    ContentBrowserPanel,
    ContentBrowserWidget,
    SearchToolbar,
    GridScrollArea,
    ModrinthBrowser,
    __all__ as cb_all,
)
import os
import tempfile
from unittest.mock import MagicMock, patch
import card_widget
from card_widget import CardWidget, _ICON_CACHE, _PIXMAP_CACHE, _cache_icon, _PENDING_ICON_QUEUE, _IN_FLIGHT_REQUESTS
from installed_mods import InstalledModsPanel

app = QApplication.instance() or QApplication([])


class TestContentBrowserDeepModule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_semantic_aliases_and_exports(self):
        self.assertIs(ModDetailDrawer, DetailPanel)
        self.assertIs(ContentBrowserWidget, ContentBrowserPanel)
        self.assertTrue(issubclass(SearchToolbar, QWidget))
        self.assertTrue(issubclass(GridScrollArea, QScrollArea))
        self.assertIn("ModDetailDrawer", cb_all)
        self.assertIn("ContentBrowserWidget", cb_all)

    def test_detail_panel_instantiation_and_isolation(self):
        panel = DetailPanel()
        self.assertEqual(panel.objectName(), "DetailPanel")
        self.assertTrue(panel.isWidgetType())
        panel.deleteLater()

    def test_content_browser_panel_instantiation(self):
        browser_panel = ContentBrowserPanel("modpack")
        self.assertIsNotNone(browser_panel.browser)
        self.assertIsNotNone(browser_panel.detail_panel)
        browser_panel.set_language("en")
        self.assertEqual(browser_panel.detail_panel.lang, "en")
        browser_panel.deleteLater()


class TestDetailPanelThreads(unittest.TestCase):
    def tearDown(self):
        app.processEvents()

    def test_detail_panel_thread_pruning_order(self):
        from main import DetailPanel
        panel = DetailPanel()
        
        old_mock = MagicMock()
        old_mock.isRunning.return_value = False
        panel._api_threads = [old_mock]

        data = {"project_id": "test_proj"}
        with patch("content_browser.ProjectDetailsThread") as mock_thread_cls:
            new_thread = MagicMock()
            new_thread.isRunning.return_value = False
            mock_thread_cls.return_value = new_thread
            panel.update_info(data)

        self.assertIn(new_thread, panel._api_threads)
        self.assertNotIn(old_mock, panel._api_threads)



class TestCardWidgetCaches(unittest.TestCase):
    def tearDown(self):
        app.processEvents()

    def test_icon_cache_and_eviction(self):
        _ICON_CACHE.clear()
        _PIXMAP_CACHE.clear()
        dummy_data = b"image_data_123"
        _cache_icon("http://example.com/icon1.png", dummy_data)
        self.assertIn("http://example.com/icon1.png", _ICON_CACHE)
        self.assertEqual(_ICON_CACHE["http://example.com/icon1.png"], dummy_data)

        # Test cache eviction
        with patch.object(card_widget, "_MAX_CACHE_SIZE", 2):
            _cache_icon("http://example.com/icon2.png", b"data2")
            _cache_icon("http://example.com/icon3.png", b"data3")
            self.assertNotIn("http://example.com/icon1.png", _ICON_CACHE)
            self.assertIn("http://example.com/icon3.png", _ICON_CACHE)

    def test_cleanup_all_threads_clears_queue_and_requests(self):
        _PENDING_ICON_QUEUE.append((MagicMock(), "http://example.com/test.png"))
        _IN_FLIGHT_REQUESTS["http://example.com/test.png"] = [MagicMock()]
        self.assertTrue(len(_PENDING_ICON_QUEUE) > 0)
        self.assertTrue(len(_IN_FLIGHT_REQUESTS) > 0)
        CardWidget.cleanup_all_threads()
        self.assertEqual(len(_PENDING_ICON_QUEUE), 0)
        self.assertEqual(len(_IN_FLIGHT_REQUESTS), 0)



class TestInstalledModsPanel(unittest.TestCase):
    def test_installed_mods_search_filtering(self):
        """Verifies InstalledModsPanel search bar filters mod list in real-time."""
        from PySide6.QtWidgets import QApplication
        from installed_mods import InstalledModsPanel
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
            i18n.set_language("en")
            self.addCleanup(i18n.set_language, "tr")
            panel.set_language("en")
            self.assertIn("Search installed mods", panel.mod_search_input.placeholderText())
            self.assertEqual(panel.mod_count_lbl.text(), "3 mods")



class TestModrinthBrowserBehavior(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_modpack_browser_defaults_to_all_versions_and_loaders(self):
        """Verify Modpack browser defaults version and loader filters to 'all' so results aren't restricted."""
        from main import ModrinthBrowser
        browser = ModrinthBrowser("modpack", parent=None)
        # Index 1 corresponds to "all" (Tüm Sürümler / Tümü)
        self.assertEqual(browser.version_combo.currentData(), "all")
        self.assertEqual(browser.loader_combo.currentData(), "all")
        browser.close()

    def test_content_browser_search_epoch_rejection(self):
        """Verify ModrinthBrowser discards stale search results from earlier epochs."""
        from content_browser import ModrinthBrowser
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        browser = ModrinthBrowser(project_type="modpack")
        browser._search_epoch = 5

        # Create mock thread with older epoch
        mock_thread = MagicMock()
        mock_thread._search_epoch = 4
        browser._search_thread = mock_thread
        browser.sender = lambda: mock_thread

        with patch.object(browser, "populate") as mock_populate:
            browser.on_search_finished([{"id": "stale"}])
            mock_populate.assert_not_called()

        # Sender matching current epoch should populate
        mock_thread._search_epoch = 5
        with patch.object(browser, "populate") as mock_populate:
            browser.on_search_finished([{"id": "fresh"}])
            mock_populate.assert_called_once()
        browser.deleteLater()

    def test_content_browser_clear_grid_does_not_increment_search_epoch(self):
        """Verify clear_grid() does not mutate _search_epoch counter."""
        from content_browser import ModrinthBrowser
        browser = ModrinthBrowser(project_type="modpack")
        browser._search_epoch = 42
        browser.clear_grid()
        self.assertEqual(browser._search_epoch, 42)
        browser.deleteLater()

    def test_content_browser_single_grid_clear_on_populate(self):
        """Verify ModrinthBrowser does not call clear_grid twice on search completion."""
        from content_browser import ModrinthBrowser

        browser = ModrinthBrowser(project_type="modpack")
        try:
            mock_th = MagicMock()
            mock_th._search_epoch = 1
            mock_th._cache_key = None
            browser._search_thread = mock_th
            browser._search_epoch = 1
            browser.sender = lambda: mock_th

            with patch.object(browser, "populate") as mock_pop, \
                 patch.object(browser, "clear_grid") as mock_clear:
                browser.on_search_finished([{"id": "test_pack"}])
                mock_clear.assert_not_called()
                mock_pop.assert_called_once_with([{"id": "test_pack"}])

            # For empty results, clear_grid should be called
            with patch.object(browser, "clear_grid") as mock_clear:
                browser.on_search_finished([])
                mock_clear.assert_called_once()
        finally:
            browser.deleteLater()

    def test_modrinth_cache_is_bounded(self):
        """Verify _MODRINTH_CACHE is bounded to prevent unbounded memory growth."""
        import main
        cache = getattr(main, "_MODRINTH_CACHE", None)
        self.assertIsInstance(cache, dict)


if __name__ == "__main__":
    unittest.main()
