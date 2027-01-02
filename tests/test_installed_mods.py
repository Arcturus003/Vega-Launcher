import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import i18n  # noqa: E402
import installed_mods as im  # noqa: E402
import theme_manager  # noqa: E402


def _ensure_app():
    return QApplication.instance() or QApplication([])


class FindConflictsTests(unittest.TestCase):
    def test_all_known_pairs_conflict_both_ways(self):
        for a, b in im.CONFLICTING_MOD_PAIRS:
            with self.subTest(pair=(a, b)):
                res = im.find_conflicts([
                    {"key": f"{a}.jar", "filename": f"{a}-1.20.1.jar", "enabled": True},
                    {"key": f"{b}.jar", "filename": f"{b}-1.20.1.jar", "enabled": True},
                ])
                self.assertIn(f"{a}.jar", res)
                self.assertIn(f"{b}.jar", res)

    def test_matches_by_mod_id_and_ignores_disabled(self):
        active = im.find_conflicts([
            {"key": "m1", "mod_id": "Iris", "filename": "111.jar", "enabled": True},
            {"key": "m2", "mod_id": "oculus", "filename": "222.jar", "enabled": True},
        ])
        self.assertEqual(active, {"m1": ["Oculus"], "m2": ["Iris"]})

        one_off = im.find_conflicts([
            {"key": "m1", "filename": "sodium-fabric-0.6.5.jar.disabled"},
            {"key": "m2", "filename": "embeddium-0.3.31.jar"},
        ])
        self.assertEqual(one_off, {})

    def test_addons_do_not_false_positive(self):
        res = im.find_conflicts([
            {"key": "extra", "filename": "sodium-extra-0.6.0.jar"},
            {"key": "reeses", "filename": "reeses-sodium-options-1.8.jar"},
            {"key": "emb", "filename": "embeddium-0.3.31+mc1.20.1.jar"},
        ])
        self.assertEqual(res, {})


class ResourcePackOptionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.options = os.path.join(self.tmp.name, "options.txt")

    def tearDown(self):
        self.tmp.cleanup()

    def test_creates_options_and_preserves_other_lines_atomically(self):
        self.assertEqual(im.read_enabled_resource_packs(self.options), set())

        im.set_resource_pack_enabled(self.options, "Faithful.zip", True)
        self.assertEqual(im.read_enabled_resource_packs(self.options), {"Faithful.zip"})

        # Add unrelated lines and verify they remain untouched across toggles
        with open(self.options, "w", encoding="utf-8") as f:
            f.write('fov:0.5\nresourcePacks:["vanilla","file/Faithful.zip"]\nlang:tr_tr\n')

        im.set_resource_pack_enabled(self.options, "My Pack", True)
        self.assertEqual(im.read_enabled_resource_packs(self.options), {"Faithful.zip", "My Pack"})

        im.set_resource_pack_enabled(self.options, "Faithful.zip", False)
        self.assertEqual(im.read_enabled_resource_packs(self.options), {"My Pack"})

        with open(self.options, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("fov:0.5\n", content)
        self.assertIn("lang:tr_tr\n", content)
        self.assertIn('resourcePacks:["vanilla","file/My Pack"]', content)
        # No stray temp files left behind
        self.assertEqual(os.listdir(self.tmp.name), ["options.txt"])


    def test_bytes_that_are_not_utf8_stay_as_they_are(self):
        with open(self.options, "wb") as f:
            f.write('resourcePacks:["Güzel.zip"]\nlastServer:ş\n'.encode("cp1254"))
        im.set_resource_pack_enabled(self.options, "New.zip", True, legacy=True)
        with open(self.options, "rb") as f:
            self.assertEqual(f.read(), 'resourcePacks:["Güzel.zip","New.zip"]\nlastServer:ş\n'.encode("cp1254"))

    def test_before_1_13_packs_have_bare_names(self):
        with open(self.options, "w", encoding="utf-8") as f:
            f.write('resourcePacks:["Faithful.zip"]\n')
        self.assertEqual(im.read_enabled_resource_packs(self.options, legacy=True), {"Faithful.zip"})
        im.set_resource_pack_enabled(self.options, "Other.zip", True, legacy=True)
        im.set_resource_pack_enabled(self.options, "Faithful.zip", False, legacy=True)
        with open(self.options, encoding="utf-8") as f:
            self.assertEqual(f.read(), 'resourcePacks:["Other.zip"]\n')
        panel = mock.Mock(pdata={"game_version": "1.12.2"})
        for version, legacy in (("1.12.2", True), ("1.13", False), ("26.1", False), ("", False)):
            panel._profile_target.return_value = ("", version)
            self.assertEqual(im.InstalledModsPanel._legacy_resource_packs(panel), legacy, version)


class ShaderConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_iris_read_write_atomic_and_preserves_other_lines(self):
        self.assertIsNone(im.read_active_shader(self.root))

        # Neither Iris nor OptiFine exists -> creates config/iris.properties
        iris_path = os.path.join(self.root, "config", "iris.properties")
        im.set_active_shader(self.root, "BSL.zip")
        self.assertTrue(os.path.isfile(iris_path))
        self.assertEqual(im.read_active_shader(self.root), "BSL.zip")

        # Add unrelated lines + comments and verify they remain untouched
        with open(iris_path, "w", encoding="utf-8") as f:
            f.write("# Iris config\nallowUpdateCheck=false\nshaderPack=BSL.zip\nenableShaders=true\n")

        im.set_active_shader(self.root, None)
        self.assertIsNone(im.read_active_shader(self.root))
        with open(iris_path, "r", encoding="utf-8") as f:
            disabled_text = f.read()
        self.assertIn("# Iris config\n", disabled_text)
        self.assertIn("allowUpdateCheck=false\n", disabled_text)
        self.assertIn("enableShaders=false\n", disabled_text)
        self.assertEqual(os.listdir(os.path.dirname(iris_path)), ["iris.properties"])

        # Iris reads and writes the file as Java .properties: plain ASCII with \\uXXXX
        im.set_active_shader(self.root, "Gölge Işık.zip")
        with open(iris_path, "rb") as f:
            self.assertIn(rb"shaderPack=G\u00F6lge I\u015F\u0131k.zip", f.read())
        self.assertEqual(im.read_active_shader(self.root), "Gölge Işık.zip")

        im.set_active_shader(self.root, "Complementary")
        self.assertEqual(im.read_active_shader(self.root), "Complementary")
        with open(iris_path, "r", encoding="utf-8") as f:
            enabled_text = f.read()
        self.assertIn("allowUpdateCheck=false\n", enabled_text)
        self.assertIn("shaderPack=Complementary\n", enabled_text)
        self.assertIn("enableShaders=true\n", enabled_text)

    def test_optifine_fallback_read_and_write(self):
        opt_path = os.path.join(self.root, "optionsshaders.txt")
        with open(opt_path, "w", encoding="utf-8") as f:
            f.write("antialiasingLevel=0\nshaderPack=Sildurs.zip\nshadowResMul=1.0\n")

        self.assertEqual(im.read_active_shader(self.root), "Sildurs.zip")

        im.set_active_shader(self.root, "SEUS.zip")
        self.assertEqual(im.read_active_shader(self.root), "SEUS.zip")
        with open(opt_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("antialiasingLevel=0\n", content)
        self.assertIn("shadowResMul=1.0\n", content)
        self.assertIn("shaderPack=SEUS.zip\n", content)

        im.set_active_shader(self.root, None)
        self.assertIsNone(im.read_active_shader(self.root))
        with open(opt_path, "r", encoding="utf-8") as f:
            off_content = f.read()
        self.assertIn("shaderPack=OFF\n", off_content)
        self.assertEqual(os.listdir(self.root), ["optionsshaders.txt"])


class InstalledModsPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mods_dir = os.path.join(self.tmp.name, "mods")
        os.makedirs(self.mods_dir, exist_ok=True)
        self.panel = im.InstalledModsPanel()

    def tearDown(self):
        self.panel.stop_background_threads()
        self.panel.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def _touch(self, name):
        path = os.path.join(self.mods_dir, name)
        with open(path, "wb") as f:
            f.write(b"PK\x05\x06" + b"\x00" * 18)
        return path

    def test_card_tabs_headers_and_no_pixel_fonts(self):
        self.assertFalse(hasattr(self.panel, "title"))
        self.assertIn("#111322", self.panel.styleSheet())
        self.assertIn("border-radius: 12px", self.panel.styleSheet())
        self.assertEqual([b.text() for b in self.panel.sub_tab_btns],
                         ["Modlar", "Kaynak Paketleri", "Shaderlar", "Dünyalar", "Ekran Görüntüleri", "Log·Çökme"])
        self.assertEqual(self.panel._hdr_mod.text(), "MOD")
        self.assertEqual(self.panel._hdr_ver.text(), "SÜRÜM")
        self.assertEqual(self.panel._hdr_status.text(), "DURUM")
        self.assertEqual(self.panel._hdr_active.text(), "AKTİF")
        self.assertEqual(self.panel._rp_hdr_name.text(), "AD")
        self.assertEqual(self.panel._rp_hdr_size.text(), "BOYUT")
        self.assertEqual(self.panel._rp_hdr_status.text(), "DURUM")
        self.assertEqual(self.panel._rp_hdr_active.text(), "AKTİF")
        self.assertEqual(self.panel._shader_hdr_name.text(), "AD")
        self.assertEqual(self.panel._shader_hdr_size.text(), "BOYUT")
        self.assertEqual(self.panel._shader_hdr_status.text(), "DURUM")
        self.assertEqual(self.panel._shader_hdr_active.text(), "AKTİF")
        self.assertEqual(self.panel.mod_search_input.height(), 36)

        all_qss = "\n".join([
            self.panel.styleSheet(),
            self.panel.sub_tab_group.styleSheet(),
            self.panel.install_engine_btn.styleSheet(),
            self.panel.mod_search_input.styleSheet(),
            self.panel.mod_list.styleSheet(),
            self.panel.rp_list.styleSheet(),
            self.panel.shader_list.styleSheet(),
            self.panel.update_all_btn.styleSheet(),
            *(c.styleSheet() for c in self.panel.filter_chips.values()),
            im.MOD_ROW_QSS,
            im.mod_list_qss(),
        ])
        self.assertNotIn("Minecraft Five", all_qss)
        self.assertNotIn("Monocraft", all_qss)

    def test_rows_columns_states_and_toggle(self):
        self._touch("sodium-fabric-0.6.5+mc1.21.1.jar")
        self._touch("lithium-fabric-0.13.1.jar.disabled")
        self._touch("123456.jar")

        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)

        self.assertEqual(self.panel.mod_list.count(), 3)
        self.assertEqual(self.panel.mod_count_lbl.text(), "3")
        self.assertEqual(self.panel.filter_chips["all"].text(), "Tümü 3")
        self.assertEqual(self.panel.filter_chips["disabled"].text(), "Kapalı 1")

        # Lazy creation: no row widget until materialized via _row_widget
        self.assertIsNone(self.panel.mod_list.itemWidget(self.panel.mod_list.item(0)))

        rows = {}
        for i in range(self.panel.mod_list.count()):
            w = self.panel._row_widget(self.panel.mod_list.item(i))
            rows[os.path.basename(w.filepath)] = w

        sodium = rows["sodium-fabric-0.6.5+mc1.21.1.jar"]
        lithium = rows["lithium-fabric-0.13.1.jar.disabled"]
        unknown = rows["123456.jar"]

        # No JAR/PAK icon badge
        self.assertFalse(hasattr(sodium, "icon_box"))

        # Known enabled mod
        self.assertEqual(sodium.ver_lbl.text(), "v0.6.5")
        self.assertFalse(sodium.sub_lbl.isVisibleTo(sodium))
        self.assertEqual(sodium.status_lbl.text(), "Güncel")
        self.assertEqual(sodium.toggle_btn.property("state"), "on")
        self.assertEqual(sodium.toggle_btn.text(), "✓")
        self.assertEqual((sodium.toggle_btn.width(), sodium.toggle_btn.height()), (18, 18))

        # Disabled mod
        self.assertEqual(lithium.status_lbl.text(), "Devre dışı")
        self.assertEqual(lithium.toggle_btn.property("state"), "off")
        self.assertEqual(lithium.toggle_btn.text(), "")
        self.assertEqual(lithium.name_lbl.property("state"), "off")

        # Unknown mod shows monospace filename underneath and dash in version
        self.assertTrue(unknown.unknown)
        self.assertEqual(unknown.sub_lbl.text(), "123456.jar")
        self.assertTrue(unknown.sub_lbl.isVisibleTo(unknown))
        self.assertEqual(unknown.ver_lbl.text(), "—")

        # Update available shows cyan chip with new version in tooltip
        self.panel._on_updates_ready(
            self.panel._mod_load_gen,
            {"sodium-fabric-0.6.5+mc1.21.1.jar": {"version": "0.6.9", "url": "https://x", "filename": "s.jar"}},
        )
        self.assertTrue(sodium.update_badge.isVisibleTo(sodium))
        self.assertEqual(sodium.update_badge.text(), "Güncelleme var")
        self.assertIn("0.6.9", sodium.update_badge.toolTip())
        self.assertFalse(sodium.status_lbl.isVisibleTo(sodium))
        self.assertEqual(self.panel.filter_chips["updates"].text(), "Güncelleme var 1")
        self.panel._set_mod_filter("updates")
        self.assertTrue(self.panel.update_all_btn.isVisibleTo(self.panel))
        self.assertIn("#22D3EE", self.panel.update_all_btn.styleSheet())
        self.assertIn("rgba(6, 182, 212, 0.45)", self.panel.update_all_btn.styleSheet())

        # Toggle active mod off updates file, status, checkbox, and counts
        self.panel._set_mod_filter("all")
        sodium.set_update_badge(None)
        sodium.toggle_mod()
        self.assertTrue(sodium.is_disabled)
        self.assertTrue(os.path.exists(os.path.join(self.mods_dir, "sodium-fabric-0.6.5+mc1.21.1.jar.disabled")))
        self.assertEqual(sodium.status_lbl.text(), "Devre dışı")
        self.assertEqual(sodium.toggle_btn.property("state"), "off")
        self.assertEqual(self.panel.filter_chips["disabled"].text(), "Kapalı 2")

    def test_update_all_warns_before_changing_a_modpacks_mods(self):
        self.panel.current_dir = self.mods_dir
        self.panel._update_files = {"a.jar": {}, "mine.jar": {}}
        for name in self.panel._update_files:
            open(os.path.join(self.mods_dir, name), "w").close()
        listing = os.path.join(os.path.dirname(self.mods_dir), ".vega_pack_files.json")
        cases = (({}, None, 0), ({"project_id": "1"}, None, 2), ({}, '["mods/a.jar"]', 1), ({}, '["mods/b.jar"]', 0))
        for pdata, pack, expected in cases:
            with self.subTest(pdata=pdata, pack=pack), \
                    mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.No) as warn, \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask, \
                    mock.patch.object(im, "ModUpdateApplyThread") as thread:
                if pack:
                    with open(listing, "w", encoding="utf-8") as f:
                        f.write(pack)
                self.panel.pdata = pdata
                self.panel._update_all_mods()
                self.assertEqual((warn.call_count, ask.call_count), (1, 0) if expected else (0, 1))
                if expected:
                    self.assertIn(f"{expected} tanesi", warn.call_args.args[2])
                    self.assertEqual(warn.call_args.args[4], QMessageBox.No)
                thread.assert_not_called()

    def test_mod_files_that_start_with_a_bom_are_read(self):
        import zipfile
        from mod_metadata import read_jar_metadata, read_mod_id, read_mod_requirements
        for name, text in (("fabric.mod.json", '{"id": "abc", "version": "1", "depends": {"java": ">=21"}}'),
                           ("META-INF/mods.toml", '[[mods]]\nmodId="abc"\nversion="1"\n')):
            jar = os.path.join(self.mods_dir, "bom.jar")
            with zipfile.ZipFile(jar, "w") as z:
                z.writestr(name, text.encode("utf-8-sig"))
            self.assertEqual((read_mod_id(jar), read_jar_metadata(jar), read_mod_requirements(jar)[0]), ("abc", ("abc", "1"), {"abc"}))

    def test_update_all_waits_for_a_running_pack_update(self):
        self.panel.current_dir = self.mods_dir
        self.panel._update_files = {"a.jar": {}}
        with mock.patch.object(self.panel, "window", return_value=mock.Mock(_download_busy=mock.Mock(return_value=True))), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as ask, \
                mock.patch.object(im, "ModUpdateApplyThread") as thread:
            self.panel._update_all_mods()
        ask.assert_not_called()
        thread.assert_not_called()

    def test_update_result_names_the_mods_kept_back(self):
        self.panel._names = {"create-1.jar": ("Create", "v1", False)}
        with mock.patch.object(im.QMessageBox, "information") as info:
            self.panel._on_updates_applied(self.mods_dir, ["a.jar"], [], {})
            info.assert_not_called()
            self.panel._on_updates_applied(self.mods_dir, ["a.jar"], [], {"create-1.jar": "addon-1.jar"})
        self.assertIn("• Create ↔ addon-1.jar", info.call_args.args[2])

    def test_conflict_badge_priority_and_toggle_clearance(self):
        self._touch("sodium-fabric-0.6.5.jar")
        self._touch("embeddium-0.3.31.jar")

        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)

        rows = {}
        for i in range(self.panel.mod_list.count()):
            w = self.panel._row_widget(self.panel.mod_list.item(i))
            rows[os.path.basename(w.filepath)] = w

        sodium = rows["sodium-fabric-0.6.5.jar"]
        embeddium = rows["embeddium-0.3.31.jar"]

        self.assertTrue(sodium.conflict_badge.isVisibleTo(sodium))
        self.assertEqual(sodium.conflict_badge.text(), "Çakışma: Embeddium")
        self.assertIn("Embeddium", sodium.conflict_badge.toolTip())
        self.assertTrue(embeddium.conflict_badge.isVisibleTo(embeddium))
        self.assertEqual(embeddium.conflict_badge.text(), "Çakışma: Sodium")

        # Conflict takes priority over update badge
        self.panel._on_updates_ready(
            self.panel._mod_load_gen,
            {"sodium-fabric-0.6.5.jar": {"version": "0.6.9", "url": "https://x", "filename": "s.jar"}},
        )
        self.assertTrue(sodium.conflict_badge.isVisibleTo(sodium))
        self.assertFalse(sodium.update_badge.isVisibleTo(sodium))

        # Disabling Embeddium clears conflict on both and exposes Sodium's update badge
        embeddium.toggle_mod()
        self.assertFalse(embeddium.conflict_badge.isVisibleTo(embeddium))
        self.assertEqual(embeddium.status_lbl.text(), "Devre dışı")
        self.assertFalse(sodium.conflict_badge.isVisibleTo(sodium))
        self.assertTrue(sodium.update_badge.isVisibleTo(sodium))

    def test_mods_folder_button_and_no_selection_warnings(self):
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)
        with mock.patch.object(im, "safe_open_path") as opened:
            self.panel.btn_mods_folder.click()
        opened.assert_called_once_with(os.path.join(self.panel._get_profile_root(), "mods"))
        for action in (self.panel.delete_selected_world, self.panel.copy_selected_screenshot,
                       self.panel.delete_selected_screenshot):
            with mock.patch.object(im.QMessageBox, "information") as info:
                action()
            info.assert_called_once()

    def test_screenshots_list_all_and_thumbnails_load_off_thread(self):
        from PySide6.QtGui import QImage
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)
        shots = os.path.join(self.tmp.name, "screenshots")
        os.makedirs(shots, exist_ok=True)
        img = QImage(64, 36, QImage.Format_RGB32)
        img.fill(0x336699)
        for i in range(65):  # the old code silently capped the list at 60
            img.save(os.path.join(shots, f"2026-12-{i:02d}.png"))
        im._SCREENSHOT_ICON_CACHE.clear()
        self.panel.refresh_screenshots()
        self.assertEqual(self.panel.shot_list.count(), 65)
        self.panel._thumb_thread.wait(10000)
        _ensure_app().processEvents()
        self.assertFalse(self.panel.shot_list.item(0).icon().isNull())

    def test_resource_packs_tab_list_toggle_delete_and_empty(self):
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)

        # Missing resourcepacks folder -> empty state + count 0
        self.panel.switch_sub_tab(1)
        self.assertEqual(self.panel.rp_count_lbl.text(), "0")
        self.assertEqual(self.panel.rp_list.count(), 1)
        self.assertIsNone(self.panel.rp_list.itemWidget(self.panel.rp_list.item(0)))

        # Create resourcepacks with a zip, a folder, and an ignored txt file
        rp_dir = os.path.join(self.tmp.name, "resourcepacks")
        os.makedirs(os.path.join(rp_dir, "CustomDir"), exist_ok=True)
        with open(os.path.join(rp_dir, "Faithful.zip"), "wb") as f:
            f.write(b"0" * 2048)
        with open(os.path.join(rp_dir, "readme.txt"), "w", encoding="utf-8") as f:
            f.write("ignore me")

        options_path = os.path.join(self.tmp.name, "options.txt")
        with open(options_path, "w", encoding="utf-8") as f:
            f.write('fov:0.5\nresourcePacks:["vanilla","file/Faithful.zip"]\n')

        self.panel.refresh_resource_packs()
        self.assertEqual(self.panel.rp_count_lbl.text(), "2")
        self.assertEqual(self.panel.rp_list.count(), 2)

        rp_rows = {}
        for i in range(self.panel.rp_list.count()):
            w = self.panel.rp_list.itemWidget(self.panel.rp_list.item(i))
            rp_rows[w.name] = w

        self.assertEqual(rp_rows["CustomDir"].size_lbl.text(), "—")
        self.assertEqual(rp_rows["CustomDir"].status_lbl.text(), "Pasif")
        self.assertEqual(rp_rows["Faithful.zip"].size_lbl.text(), "2.0 KB")
        self.assertEqual(rp_rows["Faithful.zip"].status_lbl.text(), "Etkin")
        self.assertEqual(rp_rows["Faithful.zip"].toggle_btn.property("state"), "on")

        # Toggle CustomDir ON -> writes to options.txt
        rp_rows["CustomDir"].toggle()
        self.assertEqual(rp_rows["CustomDir"].status_lbl.text(), "Etkin")
        self.assertEqual(im.read_enabled_resource_packs(options_path), {"Faithful.zip", "CustomDir"})

        # Delete Faithful.zip via confirmation dialog -> removes file & options entry
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            rp_rows["Faithful.zip"].delete()
        self.assertFalse(os.path.exists(os.path.join(rp_dir, "Faithful.zip")))
        self.assertEqual(im.read_enabled_resource_packs(options_path), {"CustomDir"})
        self.assertEqual(self.panel.rp_count_lbl.text(), "1")

    def test_shaders_tab_list_active_badge_toggle_delete_and_open_folder(self):
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)

        # Missing shaderpacks folder -> empty state + count 0
        self.panel.switch_sub_tab(2)
        self.assertEqual(self.panel.shader_count_lbl.text(), "0")
        self.assertEqual(self.panel.shader_list.count(), 1)
        self.assertIsNone(self.panel.shader_list.itemWidget(self.panel.shader_list.item(0)))

        # Create shaderpacks with a zip, a folder, and an ignored .zip.txt config
        sp_dir = os.path.join(self.tmp.name, "shaderpacks")
        os.makedirs(os.path.join(sp_dir, "Complementary"), exist_ok=True)
        with open(os.path.join(sp_dir, "BSL.zip"), "wb") as f:
            f.write(b"0" * 2048)
        with open(os.path.join(sp_dir, "BSL.zip.txt"), "w", encoding="utf-8") as f:
            f.write("BLOOM=true\n")

        iris_path = os.path.join(self.tmp.name, "config", "iris.properties")
        os.makedirs(os.path.dirname(iris_path), exist_ok=True)
        with open(iris_path, "w", encoding="utf-8") as f:
            f.write("allowUpdateCheck=false\nshaderPack=BSL.zip\nenableShaders=true\n")

        self.panel.refresh_shaders()
        self.assertEqual(self.panel.shader_count_lbl.text(), "2")
        self.assertEqual(self.panel.shader_list.count(), 2)

        rows = {}
        for i in range(self.panel.shader_list.count()):
            w = self.panel.shader_list.itemWidget(self.panel.shader_list.item(i))
            rows[w.name] = w

        self.assertEqual(rows["BSL.zip"].size_lbl.text(), "2.0 KB")
        self.assertTrue(rows["BSL.zip"].active_badge.isVisibleTo(rows["BSL.zip"]))
        self.assertEqual(rows["BSL.zip"].active_badge.text(), "Aktif")
        self.assertEqual(rows["BSL.zip"].toggle_btn.property("state"), "on")

        self.assertEqual(rows["Complementary"].size_lbl.text(), "—")
        self.assertFalse(rows["Complementary"].active_badge.isVisibleTo(rows["Complementary"]))
        self.assertEqual(rows["Complementary"].status_lbl.text(), "Pasif")
        self.assertEqual(rows["Complementary"].toggle_btn.property("state"), "off")

        # Enable Complementary -> updates iris.properties and clears BSL active badge
        rows["Complementary"].toggle()
        self.assertTrue(rows["Complementary"].active_badge.isVisibleTo(rows["Complementary"]))
        self.assertFalse(rows["BSL.zip"].active_badge.isVisibleTo(rows["BSL.zip"]))
        self.assertEqual(im.read_active_shader(self.tmp.name), "Complementary")
        with open(iris_path, "r", encoding="utf-8") as f:
            iris_content = f.read()
        self.assertIn("allowUpdateCheck=false\n", iris_content)
        self.assertIn("shaderPack=Complementary\n", iris_content)
        self.assertIn("enableShaders=true\n", iris_content)

        # Delete cancelled (default No) -> folder kept and still active
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as q_no:
            rows["Complementary"].delete()
        self.assertEqual(q_no.call_args.args[-1], QMessageBox.No)
        self.assertTrue(os.path.isdir(os.path.join(sp_dir, "Complementary")))
        self.assertEqual(im.read_active_shader(self.tmp.name), "Complementary")

        # Delete confirmed -> removes folder & disables active shader
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            rows["Complementary"].delete()
        self.assertFalse(os.path.exists(os.path.join(sp_dir, "Complementary")))
        self.assertIsNone(im.read_active_shader(self.tmp.name))
        self.assertEqual(self.panel.shader_count_lbl.text(), "1")

        # Open Folder button creates/opens shaderpacks dir
        with mock.patch.object(im, "safe_open_path") as opened:
            self.panel.btn_shader_folder.click()
        opened.assert_called_once_with(sp_dir)

    def test_leftover_of_a_deleted_world_is_not_listed(self):
        saves = os.path.join(self.tmp.name, "saves")
        os.makedirs(os.path.join(saves, "Home"))
        os.makedirs(os.path.join(saves, "Old.vega-deleted-12345678"))
        open(os.path.join(saves, "Old.vega-deleted-12345678", im.INSTALLING_MARKER), "w").close()
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir, {"version": "1.20.1", "loader": "fabric", "path": self.tmp.name})
        self.panel.refresh_worlds()
        self.assertEqual([self.panel.world_list.item(i).text().split("   ")[0] for i in range(self.panel.world_list.count())], ["Home"])

    def test_updates_found_for_another_minecraft_version_are_not_reused(self):
        self.addCleanup(im._UPDATE_CACHE.clear)
        self._touch("a.jar")
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir, {"version": "1.20.1", "game_version": "1.20.1", "loader": "fabric", "path": self.tmp.name})
        with mock.patch.object(im, "ModUpdateCheckThread") as check:
            self.panel._start_update_check(["a.jar"], self.panel._mod_load_gen)
            self.panel._on_updates_ready(self.panel._mod_load_gen, {"a.jar": {"version": "1", "url": "https://x", "filename": "a-1.20.1.jar"}})
            self.panel._start_update_check(["a.jar"], self.panel._mod_load_gen)
            self.assertEqual(check.call_count, 1)  # same version: the saved answer is used
            self.panel.pdata = {**self.panel.pdata, "version": "1.21.1", "game_version": "1.21.1"}
            self.panel._start_update_check(["a.jar"], self.panel._mod_load_gen)
            self.assertEqual(check.call_count, 2)
            self.assertEqual(self.panel._update_files, {})

    def test_a_world_in_use_is_not_backed_up(self):
        os.makedirs(os.path.join(self.tmp.name, "saves", "Home"))
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)
        self.panel.refresh_worlds()
        self.panel.world_list.setCurrentRow(0)
        with mock.patch("backup_manager.is_world_dir_locked", return_value=True) as locked, \
             mock.patch.object(im, "WorldBackupThread") as thread, mock.patch.object(QMessageBox, "warning") as warned:
            self.panel.backup_selected_world()
            warned.assert_called_once()
            thread.assert_not_called()
            locked.return_value = False
            self.panel.backup_selected_world()
            thread.assert_called_once()

    def test_app_close_lets_a_running_world_backup_finish(self):
        import time
        from backup_manager import BackupManager
        world = os.path.join(self.tmp.name, "saves", "Home")
        os.makedirs(world)
        open(os.path.join(world, "level.dat"), "wb").close()
        backups = os.path.join(self.tmp.name, "backups")
        real = BackupManager.collect_world_files

        def slow(d):
            time.sleep(1.5)  # longer than the 1 s closeEvent gives other threads
            return real(d)

        for cancel, files in ((True, None), (False, OSError("disk full")), (False, None)):
            with mock.patch.object(BackupManager, "collect_world_files", side_effect=files or slow) as collect, \
                    mock.patch("PySide6.QtWidgets.QProgressDialog.wasCanceled", return_value=cancel), \
                    mock.patch.object(QMessageBox, "warning") as warned, mock.patch.object(QMessageBox, "information") as told:
                if files:
                    collect.side_effect = lambda d: (time.sleep(0.3), (_ for _ in ()).throw(files))[1]
                thread = self.panel._world_backup_thread = im.WorldBackupThread(os.path.join(backups, "Home"), world, parent=self.panel)
                thread.backup_finished.connect(self.panel._on_world_backup_finished)
                thread.start()
                self.panel.finish_backup_for_exit()
                self.assertTrue(thread.wait(10000))
                self.app.processEvents()
            told.assert_not_called()
            self.assertEqual(warned.call_count, 1 if files else 0)
            names = os.listdir(backups) if os.path.isdir(backups) else []
            self.assertEqual(names, [] if cancel or files else ["Home.zip"])

    def test_a_world_being_backed_up_is_not_deleted(self):
        saves = os.path.join(self.tmp.name, "saves")
        for name in ("Home", "Other"):
            os.makedirs(os.path.join(saves, name))
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)
        self.panel.refresh_worlds()
        self.panel._world_backup_thread = mock.Mock(w_path=os.path.join(saves, "Home"))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
             mock.patch.object(QMessageBox, "warning") as warned:
            self.panel.world_list.setCurrentRow(0)
            self.panel.delete_selected_world()
            warned.assert_called_once()
            self.assertEqual(sorted(os.listdir(saves)), ["Home", "Other"])
            self.panel.world_list.setCurrentRow(1)  # another world can go
            self.panel.delete_selected_world()
            self.assertEqual(os.listdir(saves), ["Home"])
            self.panel._world_backup_thread.isRunning.return_value = False
            self.panel.world_list.setCurrentRow(0)
            self.panel.delete_selected_world()
        self.assertEqual(os.listdir(saves), [])

    def test_a_deleted_mod_is_not_offered_as_an_update(self):
        for name in ("a.jar", "b.jar"):
            self._touch(name)
        update = {"version": "2", "url": "u", "filename": "x.jar", "sha1": "s"}
        with mock.patch.object(im.ModMetadataThread, "start"), mock.patch.object(im.ModUpdateCheckThread, "start") as check:
            self.panel.load_mods(self.mods_dir, {"version": "1.20.1", "loader": "fabric", "path": self.tmp.name})
            self.panel._on_updates_ready(self.panel._mod_load_gen, {"a.jar": update, "b.jar": update})
            self.panel.refresh_list()
            self.assertEqual(check.call_count, 1)  # nothing changed: the saved result is used
            os.remove(os.path.join(self.mods_dir, "b.jar"))
            os.utime(self.mods_dir, (1, 1))  # the clock may not have moved since the file was made
            self.panel.refresh_list()
            self.assertEqual(self.panel._update_files, {})
            self.assertEqual(check.call_count, 2)

    def test_world_size_counts_every_file(self):
        world = os.path.join(self.tmp.name, "saves", "Big")
        os.makedirs(world)
        for i in range(2600):
            with open(os.path.join(world, str(i)), "wb") as f:
                f.write(b"x" * 1024)
        got = []
        scanner = im.WorldScannerThread(os.path.dirname(world))
        scanner.worlds_scanned.connect(got.extend)
        scanner.run()
        self.assertAlmostEqual(got[0][2], 2600 / 1024)

    def test_trash_icon_file_is_there(self):
        from PySide6.QtCore import QSize
        self.assertFalse(im.ui_icon("actions", "trash").pixmap(QSize(16, 16)).isNull())

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_a_world_in_use_is_not_half_deleted(self):
        region = os.path.join(self.tmp.name, "saves", "Home", "region")
        os.makedirs(region)
        for name in ("a.mca", "b.mca"):
            with open(os.path.join(region, name), "wb") as f:
                f.write(b"x")
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)
        self.panel.refresh_worlds()
        self.panel.world_list.setCurrentRow(0)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
             mock.patch.object(QMessageBox, "warning") as warned:
            with open(os.path.join(region, "b.mca"), "rb"):
                self.panel.delete_selected_world()
            warned.assert_called_once()
            self.assertEqual(sorted(os.listdir(region)), ["a.mca", "b.mca"])
            self.panel.world_list.setCurrentRow(0)
            self.panel.delete_selected_world()
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "saves")), [])

    def test_accent_language_and_crash_tab_index(self):
        accent = theme_manager.THEME["primary_light"]
        self.panel.apply_accent()
        self.assertIn(accent, self.panel.mod_search_input.styleSheet())
        self.assertIn(accent, self.panel.filter_chips["all"].styleSheet())
        self.assertIn(accent, im.mod_list_qss())

        self.panel.set_language("en")
        self.assertEqual([b.text() for b in self.panel.sub_tab_btns],
                         ["Mods", "Resource Packs", "Shaders", "Worlds", "Screenshots", "Logs·Crash"])
        self.assertEqual(self.panel._hdr_ver.text(), "VERSION")
        self.assertEqual(self.panel._hdr_status.text(), "STATUS")
        self.assertEqual(self.panel._hdr_active.text(), "ACTIVE")
        self.assertEqual(self.panel._rp_hdr_name.text(), "NAME")
        self.assertEqual(self.panel._rp_hdr_size.text(), "SIZE")
        self.assertEqual(self.panel._shader_hdr_name.text(), "NAME")
        self.assertEqual(self.panel._shader_hdr_size.text(), "SIZE")
        self.assertEqual(self.panel._shader_hdr_status.text(), "STATUS")
        self.assertEqual(self.panel._shader_hdr_active.text(), "ACTIVE")
        self.assertEqual(self.panel.btn_shader_folder.text(), "Open Folder")

        self.panel.show_crash_analysis(exit_code=1)
        self.assertEqual(self.panel.sub_stack.currentIndex(), 5)

    def test_logs_tab_reads_the_top_of_a_crash_report_and_hides_the_user_name(self):
        i18n.set_language("en")
        self.addCleanup(i18n.set_language, "tr")
        self.panel.set_language("en")
        with mock.patch.object(self.panel, "_start_mod_workers"):
            self.panel.load_mods(self.mods_dir)
        crash = os.path.join(self.tmp.name, "crash-reports", "crash-1.txt")
        os.makedirs(os.path.dirname(crash))
        with open(crash, "w", encoding="utf-8") as f:
            f.write("java.lang.OutOfMemoryError at C:\\Users\\SomeName\\x\n" + "\tmod\n" * 900)
        self.panel.show_crash_analysis(exit_code=1)
        self.assertIn("Out of Memory", self.panel.lbl_crash_diagnosis.text())
        with mock.patch.object(im.QMessageBox, "information"):
            self.panel.copy_log_report()
        copied = QApplication.clipboard().text()
        self.assertIn("OutOfMemoryError", copied)
        self.assertNotIn("SomeName", copied)

        os.remove(crash)
        log = os.path.join(self.tmp.name, "logs", "latest.log")
        os.makedirs(os.path.dirname(log))
        with open(log, "w", encoding="utf-8") as f:
            f.write("[INFO] This shader requires OpenGL 3.2\n")
        self.panel.refresh_logs()
        self.assertIn("healthy", self.panel.lbl_crash_diagnosis.text())


if __name__ == "__main__":
    unittest.main()
