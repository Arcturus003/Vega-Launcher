import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QObject, Signal  # noqa: E402
from PySide6.QtGui import QImage, QPixmap, QShowEvent  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import card_widget as cw  # noqa: E402
import content_browser as cb  # noqa: E402
import i18n  # noqa: E402
from curseforge_api import SearchHits  # noqa: E402


class _FakeSearchThread(QObject):
    search_finished = Signal(object)
    finished = Signal()
    created = []

    def __init__(self, query, project_type, sort_index, limit, version, loader, category, catalog=None, offset=0):
        super().__init__()
        self.args = (query, project_type, sort_index, limit, version, loader, category)
        self.catalog = catalog
        self.offset = offset
        self._running = False
        _FakeSearchThread.created.append(self)

    def isRunning(self):
        return self._running

    def start(self):
        self._running = False


class _FakeMainWindow(QWidget):
    def __init__(self, profiles, active_pid):
        super().__init__()
        self.profiles = profiles
        self.settings = {"language": "tr"}
        self.profile_list = QListWidget(self)
        for pid, pdata in profiles.items():
            item = QListWidgetItem(pdata["name"])
            item.setData(Qt.UserRole, pid)
            self.profile_list.addItem(item)
            if pid == active_pid:
                self.profile_list.setCurrentItem(item)
        self.right_stack = QStackedWidget(self)
        self.detail_stub = QWidget(self.right_stack)
        self.installed_stub = QWidget(self.right_stack)
        self.right_stack.addWidget(self.detail_stub)
        self.right_stack.addWidget(self.installed_stub)
        self.right_stack.setCurrentWidget(self.detail_stub)
        self.right_stack.hide()
        self.on_profile_selected_calls = 0
        self.active_profile_version = None
        self.active_profile_loader = None

    def get_selected_profile(self):
        item = self.profile_list.currentItem()
        if not item:
            return None, None
        pid = item.data(Qt.UserRole)
        return pid, self.profiles.get(pid)

    def on_profile_selected(self):
        self.on_profile_selected_calls += 1
        # Mimic main.py: switching profile switches right_stack to installed_mods_panel and shows it
        self.right_stack.setCurrentWidget(self.installed_stub)
        self.right_stack.show()


class ContentBrowserStyleAndBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("tr")

    def test_no_pixel_fonts_or_gradients_in_target_modules(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        for fname in ("card_widget.py", "content_browser.py"):
            with open(os.path.join(root, fname), encoding="utf-8") as f:
                src = f.read()
            for forbidden in ("Minecraft Five", "Monocraft", "qlineargradient", "qradialgradient", "QGraphicsDropShadowEffect"):
                self.assertNotIn(forbidden, src, f"{forbidden} found in {fname}")

    def test_modpack_card_obsidian_style_chips_and_consolas(self):
        data = {
            "project_id": "atm10",
            "title": "All the Mods 10",
            "author": "ATMTeam",
            "description": "400+ modluk teknoloji ve kesif paketi.",
            "downloads": 8_400_000,
            "versions": ["1.20.1", "1.21.1"],
            "categories": ["neoforge", "technology"],
            "project_type": "modpack",
        }
        card = cw.CardWidget(data)
        self.assertIn("#111322", card.styleSheet())
        self.assertIn("rgba(255, 255, 255, 0.07)", card.styleSheet())
        self.assertIn("border-radius: 12px", card.styleSheet())
        self.assertIn("Consolas", card.downloads_lbl.styleSheet())
        self.assertEqual(card.downloads_lbl.text(), "8.4M")
        self.assertEqual([p.text() for p in card.loader_pills], ["NeoForge"])
        self.assertEqual(card.version_lbl.text(), "1.21.1")

        # Selected state uses the accent border
        card.set_selected(True)
        self.assertIn("#171A2B", card.styleSheet())
        self.assertIn("#5C9DEB", card.styleSheet())
        card.deleteLater()

    def test_shader_card_has_16_9_top_preview_and_loader_chips(self):
        data = {
            "project_id": "comp",
            "title": "Complementary Reimagined",
            "author": "EminGT",
            "downloads": 42_800_000,
            "categories": ["iris", "optifine"],
            "featured_gallery": "https://cdn.example/comp-preview.png",
            "icon_url": "https://cdn.example/comp-icon.png",
            "project_type": "shader",
        }
        with mock.patch.object(cw, "_process_icon_queue"):
            card = cw.CardWidget(data)
        self.assertTrue(card._is_shader)
        self.assertEqual(card._preview_url, "https://cdn.example/comp-preview.png")
        self.assertEqual([p.text() for p in card.loader_pills], ["Iris", "OptiFine"])
        self.assertIn("Consolas", card.downloads_lbl.styleSheet())
        self.assertEqual(card.downloads_lbl.text(), "42.8M")

        # Show + resize card and verify 16:9 preview proportion + rounded cover rendering
        card.resize(300, card.height())
        card.show()
        self.app.processEvents()
        expected_h = round((300 - 20) * 9 / 16)
        self.assertAlmostEqual(card.icon_lbl.height(), expected_h, delta=2)

        img = QImage(320, 180, QImage.Format_RGB32)
        img.fill(0x223344)
        card.set_icon(QPixmap.fromImage(img))
        self.assertIsNotNone(card.icon_lbl.pixmap())
        self.assertFalse(card.icon_lbl.pixmap().isNull())
        card.hide()
        card.deleteLater()

    def test_browser_filter_bar_48px_source_switch_and_selection(self):
        browser = cb.ModrinthBrowser("modpack")
        browser.resize(1024, 700)
        self.app.processEvents()
        self.assertEqual(browser.filter_bar.height(), 48)
        self.assertIn("#111322", browser.filter_bar.styleSheet())

        selected_payloads = []
        browser.item_selected.connect(selected_payloads.append)
        browser.populate([
            {
                "project_id": "p1",
                "title": "Fabulously Optimized",
                "author": "robotkoer",
                "description": "High FPS pack",
                "downloads": 19_600_000,
                "versions": ["1.21.4"],
                "categories": ["fabric"],
                "project_type": "modpack",
            }
        ])
        self.assertEqual(len(browser.cards), 1)
        browser.on_card_clicked(browser.cards[0].data, browser.cards[0])
        self.assertEqual(len(selected_payloads), 1)
        self.assertTrue(browser.cards[0].is_selected)

        with mock.patch.object(browser, "search") as mock_search:
            browser.set_source("curseforge")
            self.assertEqual(browser.current_source, "curseforge")
            mock_search.assert_called_once()

        browser.set_language("en")
        self.assertIn("Search", browser.search_input.placeholderText())
        browser.deleteLater()

    def test_download_ignores_version_left_from_previous_project(self):
        panel = cb.DetailPanel()
        downloads = []
        panel.download_requested.connect(downloads.append)
        panel.update_info({"title": "New Pack", "project_id": "NEW", "project_type": "modpack"})
        panel.version_combo.clear()
        panel.version_combo.addItem("old", {"project_id": "OLD", "files": [{"url": "x"}]})
        panel.on_download_click()
        self.assertNotIn("selected_version_obj", downloads[-1])
        panel.version_combo.clear()
        panel.version_combo.addItem("new", {"project_id": "NEW", "files": [{"url": "y"}]})
        panel.on_download_click()
        self.assertEqual(downloads[-1]["selected_version_obj"]["project_id"], "NEW")
        panel.deleteLater()

    def test_preview_stops_loading_when_every_image_fails(self):
        import time
        panel = cb.DetailPanel()
        panel.current_project = {"project_id": "P", "slug": "p", "project_type": "modpack"}
        with mock.patch("card_widget._icon_session", side_effect=OSError("offline")):
            panel.on_details_loaded({"id": "P", "slug": "p", "gallery": ["https://x/1.png", "https://x/2.png"]})
            end = time.monotonic() + 5
            while panel.main_gallery_preview.text() != "Görsel Bulunmuyor" and time.monotonic() < end:
                QApplication.processEvents()
        self.assertEqual(panel.main_gallery_preview.text(), "Görsel Bulunmuyor")
        panel.deleteLater()

    def test_ram_default_leaves_room_for_windows(self):
        for total, want in ((8, 4096), (16, 6144), (None, 6144)):
            with mock.patch("settings_page.get_total_ram_gb", return_value=total):
                panel = cb.DetailPanel()
            self.assertEqual(panel.selected_ram, want)
            panel.deleteLater()

    def test_shader_browser_hides_loader_filter(self):
        with mock.patch.object(cb.ModrinthBrowser, "search"):
            shader = cb.ModrinthBrowser("shader")
        self.assertTrue(shader.loader_combo.isHidden())
        shader.deleteLater()

    def test_elide_lines_respects_max_lines(self):
        from PySide6.QtWidgets import QLabel
        fm = QLabel().fontMetrics()
        text = "Complementary Shaders - Reimagined Extra Words"
        width = fm.horizontalAdvance("Complementary Shad")
        self.assertEqual(cw.elide_lines(text, fm, width, max_lines=1).count("\n"), 0)
        two = cw.elide_lines(text, fm, width, max_lines=2)
        self.assertEqual(two.count("\n"), 1)
        self.assertTrue(two.endswith("…"))

    def test_curseforge_results_are_never_kept(self):
        cb._MODRINTH_CACHE.clear()
        with mock.patch.object(cb, "ModrinthSearchThread", _FakeSearchThread):
            browser = cb.ModrinthBrowser("mod")
            for source, kept in (("curseforge", 0), ("modrinth", 1)):
                browser.current_source = source
                browser.search()
                _FakeSearchThread.created[-1].search_finished.emit([{"project_id": "a", "title": "A"}])
                self.assertEqual(len(cb._MODRINTH_CACHE), kept)
        cb._MODRINTH_CACHE.clear()

    def test_page_numbers_load_that_page_and_new_query_resets(self):
        cb._MODRINTH_CACHE.clear()
        with mock.patch.object(cb.ModrinthBrowser, "search"):
            browser = cb.ModrinthBrowser("mod")

        def answer(results):
            th = _FakeSearchThread.created[-1]
            th.search_finished.emit(results)
            return th

        def bar():
            row = browser.page_bar_row
            return [row.itemAt(i).widget() for i in range(row.count())]

        def labels():
            return [w.text() for w in bar()]

        def hits(n, total):
            return SearchHits([{"project_id": f"p{i}", "title": f"Mod {i}"} for i in range(n)], total)

        with mock.patch.object(cb, "ModrinthSearchThread", _FakeSearchThread), \
             mock.patch.object(cb.ModrinthBrowser, "_get_installed_tokens", return_value=set()):
            browser.search_input.setText("sodium")
            browser.search()
            self.assertEqual(answer(hits(24, 24 * 9 + 1)).offset, 0)  # 10 pages
            self.assertEqual(labels(), ["‹", "1", "2", "3", "…", "10", "›"])
            self.assertFalse(bar()[0].isEnabled())
            bar()[5].click()
            self.assertEqual(answer(None).offset, 216)
            self.assertFalse(browser.page_bar.isHidden())  # a failed page can be retried
            bar()[-2].click()
            answer(hits(1, 217))
            self.assertEqual(labels(), ["‹", "1", "…", "8", "9", "10", "›"])
            self.assertFalse(bar()[-1].isEnabled())
            self.assertEqual([w.text() for w in bar() if getattr(w, "isChecked", bool)()], ["10"])
            asked = len(_FakeSearchThread.created)
            bar()[1].click()  # already seen: comes from the cache
            self.assertEqual((len(_FakeSearchThread.created), browser._page), (asked, 0))
            bar()[2].click()
            browser.search_input.setText("iris")
            browser.search()
            self.assertEqual(answer(hits(5, 5)).offset, 0)
            self.assertTrue(browser.page_bar.isHidden())
        browser.deleteLater()

    def test_cards_drawn_after_a_resize_do_not_cover_others(self):
        browser = cb.ModrinthBrowser("modpack")
        self.addCleanup(browser.deleteLater)
        with mock.patch.object(browser, "_grid_cols", return_value=3), mock.patch.object(cb.QTimer, "singleShot") as later:
            browser.populate([{"project_id": f"p{i}", "title": f"Pack {i}"} for i in range(12)])
        with mock.patch.object(browser, "_grid_cols", return_value=4):
            browser.reflow_grid()  # the drawer closed before the second half was drawn
            later.call_args.args[1]()
        cells = [browser.grid_layout.getItemPosition(i)[:2] for i in range(browser.grid_layout.count())]
        self.assertEqual(cells, [(i // 4, i % 4) for i in range(12)])

    def test_featured_icon_is_downloaded_once(self):
        browser = cb.ModrinthBrowser("modpack")
        self.addCleanup(browser.deleteLater)
        url = "https://example.invalid/featured.png"
        self.addCleanup(cw._ICON_CACHE.pop, url, None)
        with mock.patch.object(cb, "ImageLoaderThread") as loader:
            browser._apply_featured_pack({"project_id": "a", "title": "A", "icon_url": url})
            browser._on_featured_icon_loaded(url, b"png")
            browser._apply_featured_pack({"project_id": "a", "title": "A", "icon_url": url})  # its turn comes again
        loader.assert_called_once()

    def test_filters_follow_a_profile_chosen_on_another_page(self):
        profiles = {
            "p1": {"name": "Old", "version": "1.20.1", "loader": "fabric"},
            "p2": {"name": "New", "version": "1.21.1", "loader": "neoforge"},
        }
        win = _FakeMainWindow(profiles, active_pid="p2")
        browser = cb.ModrinthBrowser("mod", parent=win)
        with mock.patch.object(cb, "ModrinthSearchThread", _FakeSearchThread):
            cb._MODRINTH_CACHE.clear()
            browser.refresh_if_needed()
            browser.target_profile_combo.setCurrentIndex(browser.target_profile_combo.findData("p1"))
            self.assertEqual(_FakeSearchThread.created[-1].args[4:6], ("1.20.1", "fabric"))
            browser.populate([{"project_id": "m", "title": "Fabric mod"}])
            win.profile_list.setCurrentRow(1)  # chosen on the home page
            browser.refresh_if_needed()
        self.assertEqual(_FakeSearchThread.created[-1].args[4:6], ("1.21.1", "neoforge"))
        win.deleteLater()

    def test_version_filter_lists_every_release_and_keeps_the_picked_one(self):
        listed = [{"version": v, "type": t} for v, t in (("1.21.1", "release"), ("1.21-pre1", "snapshot"), ("1.17.1", "release"))]
        win = _FakeMainWindow({"p1": {"name": "Snap", "version": "24w14a", "loader": "fabric"}}, active_pid="p1")
        with mock.patch.object(cb.DEFAULT_META_PROVIDER, "_memory_cache", listed), mock.patch.object(cb, "MetaFetchWorker") as worker:
            browser = cb.ModrinthBrowser("mod", parent=win)
            box = browser.version_combo
            values = lambda: [box.itemData(i) for i in range(box.count())]
            self.assertEqual(values(), ["detect", "all", "1.21.1", "1.17.1"])
            browser._apply_profile_filters("p1")
            listed.insert(0, {"version": "27.1", "type": "release"})
            i18n.set_language("en")
            browser.set_language("en")
            with mock.patch.object(browser, "search") as search:
                browser._fill_versions([])  # the fresh list arrived
                self.assertEqual(values(), ["detect", "all", "24w14a", "27.1", "1.21.1", "1.17.1"])
                self.assertEqual((box.currentData(), box.currentText()), ("24w14a", "Version: 24w14a"))
                box.setCurrentIndex(1)
                browser._fill_versions([])
                self.assertEqual((box.currentData(), values()), ("all", ["detect", "all", "27.1", "1.21.1", "1.17.1"]))
                search.assert_called_once()  # by the change above; a new list alone searches nothing
            for _ in range(2):
                browser.showEvent(QShowEvent())
            worker.return_value.start.assert_called_once()
        win.deleteLater()

    def test_one_download_gives_every_waiting_card_its_picture(self):
        picture = QImage(8, 8, QImage.Format_RGB32)
        url = "https://cdn.example/shared.png"
        self.addCleanup(cw._PIXMAP_CACHE.pop, url, None)
        self.addCleanup(cw._ICON_CACHE.pop, url, None)
        with mock.patch.object(cw, "ImageLoaderThread") as loader, mock.patch.object(cw.CardWidget, "_active_threads", set()):
            cards = [cw.CardWidget({"title": str(i), "icon_url": url, "project_type": "mod"}) for i in range(3)]
            loader.assert_called_once_with(url)
            loader.return_value.loaded_image.connect.call_args[0][0](b"png", picture)
            loader.return_value.finished.connect.call_args[0][0]()
            self.assertFalse(cw.CardWidget._active_threads)
        self.assertFalse([c for c in cards if c.icon_lbl.pixmap().isNull()])
        self.assertFalse(cw._IN_FLIGHT_REQUESTS)
        for card in cards:
            card.deleteLater()

    def test_open_in_browser_url(self):
        self.assertEqual(cb.project_page_url({"slug": "iris", "project_type": "mod"}), "https://modrinth.com/mod/iris")
        self.assertEqual(cb.project_page_url({"project_id": "AbC", "project_type": "shader"}), "https://modrinth.com/shader/AbC")
        self.assertEqual(cb.project_page_url({"slug": "x", "website_url": "https://www.curseforge.com/minecraft/shaders/x"}),
                         "https://www.curseforge.com/minecraft/shaders/x")
        panel = cb.DetailPanel()
        panel.update_info({"title": "Iris", "slug": "iris", "project_id": "YL57", "project_type": "mod"})
        with mock.patch("PySide6.QtGui.QDesktopServices.openUrl") as opened:
            panel.web_btn.click()
        self.assertEqual(opened.call_args[0][0].toString(), "https://modrinth.com/mod/iris")
        panel.deleteLater()

    def test_detail_panel_card_cta_ram_and_signals(self):
        panel = cb.DetailPanel()
        self.assertIn("#0E101C", panel.styleSheet())
        self.assertIn("border-radius: 12px", panel.styleSheet())
        self.assertEqual(panel.download_btn.sizePolicy().horizontalPolicy(), QSizePolicy.Expanding)

        downloads = []
        closed = []
        panel.download_requested.connect(downloads.append)
        panel.drawer_closed.connect(lambda: closed.append(True))

        panel.update_info({
            "title": "All the Mods 10",
            "author": "ATMTeam",
            "description": "Tech modpack",
            "downloads": 8_400_000,
            "follows": 12_300,
            "versions": ["1.21.1"],
            "categories": ["neoforge", "technology"],
            "project_type": "modpack",
        })
        self.assertTrue(panel.download_btn.isEnabled())
        self.assertIn("Consolas", panel.downloads_lbl.styleSheet())
        panel.set_ram(8192)
        self.assertEqual(panel.selected_ram, 8192)
        panel.on_download_click()
        self.assertEqual(len(downloads), 1)
        self.assertEqual(downloads[0]["selected_ram"], 8192)

        panel.set_language("en")
        self.assertIn("Install Modpack", panel.download_btn.text())
        self.assertIn("#3A78CF", panel.download_btn.styleSheet())

        panel.close_drawer()
        self.assertEqual(closed, [True])
        self.assertIsNone(panel.current_project)
        panel.deleteLater()

    def test_featured_pack_selection_and_banner_only_on_modpack(self):
        now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
        stale_dt = (now - timedelta(days=200)).isoformat().replace("+00:00", "Z")
        recent_dt = (now - timedelta(days=2)).isoformat().replace("+00:00", "Z")
        hits = [
            {"project_id": "stale_giant", "title": "Stale Giant", "follows": 500_000, "date_modified": stale_dt},
            {"project_id": "pack_c", "title": "C", "follows": 9_000, "date_modified": recent_dt},
            {"project_id": "pack_a", "title": "A", "follows": 90_000, "date_modified": recent_dt},
            {"project_id": "pack_b", "title": "B", "follows": 40_000, "date_modified": recent_dt},
        ]
        # Same pick all week, regardless of hit order (follower counts reshuffle between fetches).
        week = [cb.select_featured_packs(hits, now=now + timedelta(days=d), count=1)[0]["project_id"] for d in range(-6, 1)]
        self.assertEqual(len(set(week)), 1)
        self.assertEqual(cb.select_featured_packs(list(reversed(hits)), now=now, count=1)[0]["project_id"], week[0])

        # Rotates week to week, visits every maintained pack, never the stale one while others qualify.
        picks = [cb.select_featured_packs(hits, now=now + timedelta(weeks=k), count=1)[0]["project_id"] for k in range(3)]
        self.assertEqual(sorted(picks), ["pack_a", "pack_b", "pack_c"])

        # Several packs a week: a window that slides one step per week.
        many = [{"project_id": f"p{i:02d}", "title": f"P{i}", "date_modified": recent_dt} for i in range(8)]
        this_week = [p["project_id"] for p in cb.select_featured_packs(many, now=now)]
        next_week = [p["project_id"] for p in cb.select_featured_packs(many, now=now + timedelta(weeks=1))]
        self.assertEqual(len(this_week), cb.FEATURED_PACK_COUNT)
        self.assertEqual(len(set(this_week)), cb.FEATURED_PACK_COUNT)
        self.assertEqual(next_week[:-1], this_week[1:])
        self.assertEqual(len(cb.select_featured_packs(many[:2], now=now)), 2)

        # Only stale packs left: still shows something.
        self.assertEqual(cb.select_featured_packs([hits[0]], now=now, count=1)[0]["project_id"], "stale_giant")
        self.assertFalse(cb.select_featured_packs([], now=now))

        # Banner exists only on modpack browser, not on mod/shader
        cb._FEATURED_PACK_CACHE["ts"] = 0.0
        cb._FEATURED_PACK_CACHE["data"] = None
        mod_b = cb.ModrinthBrowser("mod")
        shader_b = cb.ModrinthBrowser("shader")
        self.assertFalse(hasattr(mod_b, "featured_banner"))
        self.assertFalse(hasattr(shader_b, "featured_banner"))
        mod_b.deleteLater()
        shader_b.deleteLater()

        _FakeSearchThread.created.clear()
        pack_b = cb.ModrinthBrowser("modpack")
        self.assertTrue(hasattr(pack_b, "featured_banner"))
        self.assertEqual(pack_b.featured_banner.height(), 148)
        self.assertIn("#111322", pack_b.featured_banner.styleSheet())
        self.assertEqual(pack_b.featured_badge_lbl.text(), "HAFTANIN PAKETİ")

        with mock.patch.object(cb, "ModrinthSearchThread", _FakeSearchThread):
            pack_b.load_featured_pack()
            self.assertEqual(len(_FakeSearchThread.created), 1)
            th = _FakeSearchThread.created[0]
            self.assertEqual(th.args[:3], ("", "modpack", "follows"))
            # One-pack result keeps the banner check independent of today's week.
            th.search_finished.emit([{"project_id": "recent_top", "title": "Prominence II", "follows": 95_000,
                                      "date_modified": recent_dt, "description": "Dark fantasy RPG pack",
                                      "downloads": 6_800_000, "versions": ["1.20.1"], "categories": ["fabric"]}])

        self.assertEqual(pack_b.featured_title_lbl.text(), "Prominence II")
        self.assertTrue(pack_b.featured_detail_btn.isEnabled())

        # Clicking "Detay" opens DetailPanel via existing item_selected signal
        selected = []
        pack_b.item_selected.connect(selected.append)
        pack_b.featured_detail_btn.click()
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["project_id"], "recent_top")
        self.assertEqual(selected[0]["project_type"], "modpack")

        # Carousel: several packs get dots; switching updates title, Detay target and active dot.
        trio = [{"project_id": f"c{i}", "title": f"Carousel {i}"} for i in range(3)]
        pack_b._set_featured_packs(trio)
        self.assertEqual(len(pack_b._featured_dots), 3)
        self.assertEqual(pack_b.featured_title_lbl.text(), "Carousel 0")
        self.assertTrue(pack_b._featured_timer.isActive())
        pack_b._featured_dots[2].click()
        self.assertEqual(pack_b.featured_title_lbl.text(), "Carousel 2")
        self.assertIn("#5C9DEB", pack_b._featured_dots[2].styleSheet())
        self.assertNotIn("#5C9DEB", pack_b._featured_dots[0].styleSheet())
        pack_b.show_featured_pack(3)  # wraps around
        self.assertEqual(pack_b.featured_title_lbl.text(), "Carousel 0")
        pack_b._featured_timer.stop()
        pack_b._set_featured_packs([{"project_id": "recent_top", "title": "Prominence II"}])
        self.assertEqual(pack_b._featured_dots, [])

        # Daily cache avoids a second network thread
        with mock.patch.object(cb, "ModrinthSearchThread", _FakeSearchThread):
            pack_b.load_featured_pack()
            self.assertEqual(len(_FakeSearchThread.created), 1)

        pack_b.set_language("en")
        self.assertEqual(pack_b.featured_badge_lbl.text(), "PACK OF THE WEEK")
        self.assertEqual(pack_b.featured_detail_btn.text(), "Details")
        pack_b.deleteLater()

    def test_target_profile_selector_syncs_filters_window_and_installed_badges(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1_dir = os.path.join(tmp, "prof1")
            p2_dir = os.path.join(tmp, "prof2")
            os.makedirs(os.path.join(p1_dir, "mods"), exist_ok=True)
            os.makedirs(os.path.join(p1_dir, "shaderpacks"), exist_ok=True)
            os.makedirs(os.path.join(p2_dir, "mods"), exist_ok=True)
            os.makedirs(os.path.join(p2_dir, "shaderpacks"), exist_ok=True)

            # prof1 has Create (mod) and Complementary Reimagined (shader); prof2 has Sodium (mod) and BSL (shader)
            with open(os.path.join(p1_dir, "mods", "create-1.20.1-0.5.1.jar"), "wb") as f:
                f.write(b"x")
            with open(os.path.join(p1_dir, "shaderpacks", "ComplementaryReimagined_r5.2.2.zip"), "wb") as f:
                f.write(b"x")
            with open(os.path.join(p2_dir, "mods", "sodium-fabric-0.6.0.jar"), "wb") as f:
                f.write(b"x")
            with open(os.path.join(p2_dir, "mods", "sodium-extra-0.5.0.jar"), "wb") as f:
                f.write(b"x")
            with open(os.path.join(p2_dir, "shaderpacks", "BSL_v8.2.09p2.zip"), "wb") as f:
                f.write(b"x")

            profiles = {
                "p1": {"name": "Create AB", "version": "1.20.1-forge-47.2.0", "loader": "forge", "path": p1_dir},
                "p2": {"name": "Fabulously Opt", "version": "fabric-loader-0.16-1.21.1", "loader": "fabric", "path": p2_dir},
            }
            win = _FakeMainWindow(profiles, active_pid="p1")
            lay = QVBoxLayout(win)
            mod_b = cb.ModrinthBrowser("mod", parent=win)
            shader_b = cb.ModrinthBrowser("shader", parent=win)
            lay.addWidget(mod_b)
            lay.addWidget(shader_b)

            # Default target profile matches active selected profile p1
            self.assertEqual(mod_b.get_target_profile_id(), "p1")
            self.assertEqual(shader_b.get_target_profile_id(), "p1")

            mod_b.populate([
                {"project_id": "m1", "slug": "create", "title": "Create", "project_type": "mod"},
                {"project_id": "m2", "slug": "sodium", "title": "Sodium", "project_type": "mod"},
                {"project_id": "m3", "slug": "mekanism", "title": "Mekanism", "project_type": "mod"},
            ])
            self.assertTrue(mod_b.cards[0].is_installed)
            self.assertFalse(mod_b.cards[1].is_installed)
            self.assertFalse(mod_b.cards[2].is_installed)
            self.assertIn("#10B981", mod_b.cards[0].installed_badge.styleSheet())
            self.assertEqual(mod_b.cards[0].installed_badge.text(), "Yüklü")

            # Switching target profile to p2 updates MC version & loader, syncs window profile without popping right_stack, and updates badges
            with mock.patch.object(mod_b, "search") as mock_search:
                p2_idx = mod_b.target_profile_combo.findData("p2")
                mod_b.target_profile_combo.setCurrentIndex(p2_idx)
                mock_search.assert_called_once()

            self.assertEqual(mod_b.version_combo.currentData(), "1.21.1")
            self.assertEqual(mod_b.loader_combo.currentData(), "fabric")
            self.assertEqual(win.get_selected_profile()[0], "p2")
            self.assertFalse(win.right_stack.isVisible())
            self.assertFalse(mod_b.cards[0].is_installed)
            self.assertTrue(mod_b.cards[1].is_installed)
            self.assertFalse(mod_b.cards[2].is_installed)

            # Shader browser detects shaderpacks in target profile and keeps loader on auto ("detect") so shader search works
            shader_b.refresh_target_profiles()
            shader_b.populate([
                {"project_id": "s1", "slug": "complementary-reimagined", "title": "Complementary Reimagined", "project_type": "shader"},
                {"project_id": "s2", "slug": "bsl-shaders", "title": "BSL Shaders", "project_type": "shader"},
            ])
            self.assertFalse(shader_b.cards[0].is_installed)
            self.assertTrue(shader_b.cards[1].is_installed)

            with mock.patch.object(shader_b, "search"):
                p1_idx = shader_b.target_profile_combo.findData("p1")
                shader_b.target_profile_combo.setCurrentIndex(p1_idx)
            self.assertEqual(shader_b.version_combo.currentData(), "1.20.1")
            self.assertEqual(shader_b.loader_combo.currentData(), "detect")
            self.assertIsNone(shader_b.get_active_loader())
            self.assertTrue(shader_b.cards[0].is_installed)
            self.assertFalse(shader_b.cards[1].is_installed)

            # Clicking a card attaches target_profile_id; DetailPanel syncs it before emitting download_requested
            selected = []
            shader_b.item_selected.connect(selected.append)
            shader_b.on_card_clicked(shader_b.cards[1].data, shader_b.cards[1])
            self.assertEqual(selected[0]["target_profile_id"], "p1")

            # Verify no false positive between sodium-extra and sodium
            only_extra_dir = os.path.join(tmp, "only_extra")
            os.makedirs(os.path.join(only_extra_dir, "mods"), exist_ok=True)
            with open(os.path.join(only_extra_dir, "mods", "sodium-extra-0.5.0.jar"), "wb") as f:
                f.write(b"x")
            with open(os.path.join(only_extra_dir, "mods", "iris-1.7.jar.disabled"), "wb") as f:
                f.write(b"x")
            extra_tokens = cb.scan_installed_entries(only_extra_dir, "mod")
            self.assertFalse(cb.is_project_installed({"slug": "sodium", "title": "Sodium"}, extra_tokens, "mod"))
            self.assertTrue(cb.is_project_installed({"slug": "sodium-extra", "title": "Sodium Extra"}, extra_tokens, "mod"))
            self.assertTrue(cb.is_project_installed({"slug": "iris"}, extra_tokens, "mod"))

            win.deleteLater()


if __name__ == "__main__":
    unittest.main()
