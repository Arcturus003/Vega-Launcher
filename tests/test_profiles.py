import json
import os
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtCore import QEvent, QThread, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import i18n  # noqa: E402
from profile_store import INSTALLING_MARKER, ProfileAndConfigStore, ProfileSessionManager, safe_folder_name  # noqa: E402
from prism_instance_importer import PrismInstanceImporter, PrismInstanceInfo  # noqa: E402
from prism_meta_provider import PrismMetaProvider  # noqa: E402
import playtime_tracker  # noqa: E402


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _same(s):
    return s


class _TempStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.store = ProfileAndConfigStore(
            data_dir=os.path.join(self.root, "data"),
            mc_dir=os.path.join(self.root, "mc"),
            protect_fn=_same,
            unprotect_fn=_same,
        )
        self.store.ensure_directories()

    def tearDown(self):
        self.tmp.cleanup()

    def _config(self):
        with open(self.store.config_file, encoding="utf-8") as f:
            return json.load(f)


class FolderNameTests(unittest.TestCase):
    def test_safe_folder_name(self):
        cases = {
            "My Pack": "My Pack",
            "a/b:c*?": "a_b_c__",
            "..": "Profile",
            "  name. ": "name",
            "CON": "CON_",
            "nul.txt": "nul_.txt",  # "NUL.anything" is a device name too
            "CON.1": "CON_.1",
            "": "Profile",
        }
        for raw, clean in cases.items():
            self.assertEqual(safe_folder_name(raw), clean, raw)


class ProfileStoreTests(_TempStore):
    def test_renamed_profile_is_listed_once_and_found_by_its_own_path(self):
        a, b = (os.path.join(self.store.profiles_dir, n) for n in ("Alpha", "Beta"))
        os.makedirs(a)
        os.makedirs(b)
        os.makedirs(os.path.join(self.store.profiles_dir, "Loose"))
        self.store.save({"1": {"name": "Beta", "path": a}, "2": {"name": "Gamma", "path": b}}, {}, {}, sync_standard=False)
        names, data = self.store.list_available_client_profiles()
        self.assertEqual(sorted(names), ["Beta", "Gamma", "Loose"])
        self.assertEqual(self.store.resolve_client_profile_dir("Beta", data)[0], a)
        self.assertEqual(self.store.resolve_client_profile_dir("Loose", data)[0], os.path.join(self.store.profiles_dir, "Loose"))

    def test_server_stays_tied_to_its_profile_not_to_the_name(self):
        a, b = (os.path.join(self.store.profiles_dir, n) for n in ("Alpha", "Beta"))
        os.makedirs(a)
        os.makedirs(b)
        find = self.store.find_client_profile_for_server
        self.store.save({"1": {"name": "Alpha", "path": a}}, {}, {}, sync_standard=False)
        self.assertEqual(find("Alpha_Server")[0], "1")
        # renamed, and another profile takes the old name
        self.store.save({"1": {"name": "Old", "path": a}, "2": {"name": "Alpha", "path": b}}, {}, {}, sync_standard=False)
        self.assertEqual(find("Alpha_Server", "1")[1]["path"], a)
        self.assertEqual(find("Alpha_Server", "gone"), ("", None))

    def test_new_config_has_defaults_and_no_temp_files(self):
        self.assertEqual(self._config()["settings"]["language"], "tr")
        self.store.update_setting("theme", "x")
        self.store.update_setting("theme", "y")
        self.assertEqual(self._config()["settings"]["theme"], "y")
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.store.config_file)) if f.endswith(".tmp")], [])

    def test_hand_edited_settings_of_the_wrong_kind_use_the_default(self):
        with open(self.store.config_file, "w", encoding="utf-8") as f:
            json.dump({"settings": {"default_ram": "lots", "sound_volume": None, "java_path": None,
                                    "particle_opacity": "80", "theme": "crimson"}}, f)
        settings = self.store.load()[2]
        self.assertEqual([settings[k] for k in ("default_ram", "sound_volume", "java_path", "particle_opacity", "theme")],
                         [4096, 70, "", 80, "crimson"])

    def test_update_setting_never_wipes_an_unreadable_config(self):
        broken = '{"profiles": {"p": {"name": "Keep"}}, "ms_login": {"name": "Steve"'  # cut off mid-write
        _write(self.store.config_file, broken)
        with self.assertRaises(ValueError):
            self.store.update_setting("last_server", "s")
        with open(self.store.config_file, encoding="utf-8") as f:
            self.assertEqual(f.read(), broken)
        self.assertEqual(self.store.get_setting("language"), "tr")  # readers still get defaults

    def test_unreadable_config_is_kept_when_the_window_saves(self):
        broken = '{"profiles": {"p": {"name": "Keep"}}, "ms_login": {"name": "Steve"'
        _write(self.store.config_file, broken)
        profiles, login, settings = self.store.load()
        self.assertTrue(self.store.load_failed)
        self.store.save(profiles, login, settings)
        folder = os.path.dirname(self.store.config_file)
        kept = [f for f in os.listdir(folder) if f.endswith(".bak")]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(folder, kept[0]), encoding="utf-8") as f:
            self.assertEqual(f.read(), broken)
        self.store.save(profiles, login, settings)  # only the first save needs a copy
        self.assertEqual(len([f for f in os.listdir(folder) if f.endswith(".bak")]), 1)

    def test_briefly_locked_config_still_loads(self):
        self.store.save({"p": {"name": "Keep", "version": "1.21.1"}}, {}, {})
        real, calls = open, []

        def flaky(path, *a, **k):
            if path == self.store.config_file and not calls:
                calls.append(1)
                raise PermissionError("locked")
            return real(path, *a, **k)

        with mock.patch("builtins.open", flaky), mock.patch("profile_store.time.sleep"):
            profiles, _, _ = self.store.load()
        self.assertEqual((calls, self.store.load_failed, profiles["p"]["version"]), ([1], False, "1.21.1"))

    def test_profile_path_with_trailing_separator(self):
        folder = os.path.join(self.store.profiles_dir, "Pack")
        os.makedirs(folder)
        cfg = self._config()
        cfg["profiles"] = {"p": {"name": "Pack", "ram": 4096, "path": folder + os.sep}}
        _write(self.store.config_file, json.dumps(cfg))
        profiles, _, _ = self.store.load()
        self.assertEqual(profiles["p"]["path"], folder)

    def test_unique_name_is_a_safe_folder(self):
        name, path = self.store.generate_unique_profile_name("a/b")
        self.assertEqual((name, os.path.dirname(path)), ("a_b", self.store.profiles_dir))
        os.makedirs(path)
        self.assertEqual(self.store.generate_unique_profile_name("a/b")[0], "a_b (1)")
        name, path = self.store.generate_unique_profile_name("红石")  # Java cannot open such a folder
        self.assertEqual((name, os.path.basename(path)), ("红石", "Profile"))
        self.assertEqual(self.store.generate_unique_profile_name("x", {"p": {"name": "x"}})[0], "x (1)")

    @unittest.skipUnless(os.name == "nt", "Windows paths ignore case")
    def test_safe_path_ignores_case(self):
        inside = os.path.join(self.store.profiles_dir, "Pack")
        os.makedirs(inside)
        self.assertTrue(self.store.is_safe_profile_path(inside.upper()))
        self.assertFalse(self.store.is_safe_profile_path(self.root))

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_a_profile_in_use_is_not_half_deleted(self):
        prof = os.path.join(self.store.profiles_dir, "Pack")
        _write(os.path.join(prof, "saves", "w", "level.dat"), "x")
        _write(os.path.join(prof, "logs", "latest.log"), "x")
        with open(os.path.join(prof, "logs", "latest.log")):
            self.assertEqual(self.store.delete_profile_directory(prof), (False, "locked"))
            self.assertTrue(os.path.exists(os.path.join(prof, "saves", "w", "level.dat")))
        self.assertEqual(self.store.delete_profile_directory(prof), (True, ""))
        self.assertEqual(os.listdir(self.store.profiles_dir), [])

    def test_found_folder_gets_the_version_of_its_mods(self):
        for i in range(3):
            _write(os.path.join(self.store.profiles_dir, "Old", "mods", f"m{i}-1.21.1.jar"), "x")
        self.assertEqual([p["version"] for p in self.store.load()[0].values()], ["1.21.1"])

    def test_tlauncher_file_is_only_updated_never_created(self):
        os.makedirs(self.store.mc_dir, exist_ok=True)
        path = os.path.join(self.store.mc_dir, "tlauncher_profiles.json")
        self.store.save({}, {}, {})
        self.assertFalse(os.path.exists(path))
        _write(path, "{}")
        self.store.save({"p": {"name": "P"}}, {}, {})
        with open(path, encoding="utf-8") as f:
            self.assertIn("vega_p", json.load(f)["profiles"])

    def test_delete_profile_directory_containment(self):
        inside = os.path.join(self.store.profiles_dir, "Pack")
        _write(os.path.join(inside, "mods", "a.jar"), "x")
        self.assertEqual(self.store.delete_profile_directory(inside), (True, ""))
        self.assertFalse(os.path.exists(inside))
        outside = os.path.join(self.root, "elsewhere")
        os.makedirs(outside)
        self.assertEqual(self.store.delete_profile_directory(outside), (False, "outside_containment"))
        self.assertTrue(os.path.exists(outside))

    def test_unindexed_folders_are_discovered(self):
        os.makedirs(os.path.join(self.store.profiles_dir, "Found"))
        profiles, _, _ = self.store.load()
        self.assertEqual([p["name"] for p in profiles.values()], ["Found"])
        self.assertEqual(len(self._config()["profiles"]), 1)

    def test_invariants(self):
        ok = ProfileAndConfigStore.validate_profile_invariants
        self.assertTrue(ok({"name": "a", "ram": 4096})[0])
        self.assertFalse(ok({"name": " ", "ram": 4096})[0])
        self.assertFalse(ok({"name": "a", "ram": 0})[0])
        self.assertFalse(ok({"name": "a", "ram": "lots"})[0])


class ProfileSessionTests(_TempStore):
    def setUp(self):
        super().setUp()
        self.profiles = {}
        self.session = ProfileSessionManager(self.store, self.profiles)
        self.login = {"name": "Steve", "access_token": "tok"}
        self.settings = {"language": "en"}

    def test_changes_keep_login_and_settings(self):
        self.assertTrue(self.session.create_profile("p", {"name": "A", "ram": 2048}, self.login, self.settings))
        self.assertTrue(self.session.update_profile("p", {"ram": 3072}, self.login, self.settings))
        self.assertFalse(self.session.update_profile("p", {"ram": 1}, self.login, self.settings))
        cfg = self._config()
        self.assertEqual(cfg["profiles"]["p"]["ram"], 3072)
        self.assertEqual(cfg["ms_login"], self.login)
        self.assertEqual(cfg["settings"], self.settings)

    def test_profile_changes_reach_launcher_profiles_json(self):
        self.session.create_profile("p", {"name": "A", "ram": 2048, "version": "1.21.1"}, self.login, self.settings)
        with open(os.path.join(self.store.mc_dir, "launcher_profiles.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["profiles"]["vega_p"]["lastVersionId"], "1.21.1")
        self.session.delete_profile("p", self.login, self.settings)
        with open(os.path.join(self.store.mc_dir, "launcher_profiles.json"), encoding="utf-8") as f:
            self.assertNotIn("vega_p", json.load(f)["profiles"])

    def test_other_launchers_get_the_real_last_played_time(self):
        for played, want in ((1700000000, "2023-11-14T22:13:20.000Z"), (None, "1970-01-01T00:00:00.000Z"),
                             ("x", "1970-01-01T00:00:00.000Z"), (10 ** 30, "1970-01-01T00:00:00.000Z")):
            self.store.sync_with_standard_launchers({"p": {"name": "A", "version": "1.21.1", "last_played": played}})
            with open(os.path.join(self.store.mc_dir, "launcher_profiles.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["profiles"]["vega_p"]["lastUsed"], want)

    def test_modded_profile_is_never_exported_as_vanilla(self):
        def exported():
            self.store.sync_with_standard_launchers({"p": {"name": "A", "version": "1.21.1", "loader": "neoforge"}})
            with open(os.path.join(self.store.mc_dir, "launcher_profiles.json"), encoding="utf-8") as f:
                return json.load(f)["profiles"].get("vega_p", {}).get("lastVersionId")
        self.assertIsNone(exported())  # its worlds would open without their mods
        with mock.patch("runtime_provisioner.is_version_installed", return_value=True):
            os.makedirs(os.path.join(self.store.mc_dir, "versions", "neoforge-21.1.9"))
            self.assertEqual(exported(), "neoforge-21.1.9")

    def test_playtime_reports_only_what_was_saved(self):
        self.session.create_profile("p", {"name": "A", "ram": 2048}, self.login, self.settings)
        self.assertEqual(self.session.add_playtime("p", 90, self.login, self.settings), 90)
        self.assertEqual(self.session.add_playtime("p", 30, self.login, self.settings), 120)
        self.assertEqual(self._config()["profiles"]["p"]["playtime"], 120)
        self.profiles["bad"] = {"name": "B", "ram": 0}  # legacy entry the invariants reject
        self.assertEqual(self.session.add_playtime("bad", 60, self.login, self.settings), 0)
        self.assertEqual(self.session.add_playtime("missing", 60, self.login, self.settings), 0)


class PrismImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _instance(self, name="Inst", cfg="name=My Pack\nMaxMemAlloc=6144\n", components=None):
        inst = os.path.join(self.root, "instances", name)
        _write(os.path.join(inst, "instance.cfg"), cfg)
        comps = components if components is not None else [
            {"uid": "net.minecraft", "version": "1.20.1"},
            {"uid": "net.fabricmc.fabric-loader", "version": "0.16.10"},
        ]
        _write(os.path.join(inst, "mmc-pack.json"), json.dumps({"components": comps}))
        _write(os.path.join(inst, ".minecraft", "mods", "a.jar"), "x")
        _write(os.path.join(inst, ".minecraft", "options.txt"), "x")
        _write(os.path.join(inst, ".minecraft", "logs", "latest.log"), "x")
        return inst

    def test_quilt_version_is_not_overwritten_by_hashed(self):
        inst = self._instance(components=[
            {"uid": "net.minecraft", "version": "1.20.1"},
            {"uid": "org.quiltmc.quilt-loader", "version": "0.26.0"},
            {"uid": "org.quiltmc.hashed", "version": "1.20.1"},
        ])
        self.assertEqual(PrismInstanceImporter.parse_mmc_pack(os.path.join(inst, "mmc-pack.json")),
                         ("1.20.1", "quilt", "0.26.0"))

    def test_disabled_loader_is_ignored(self):
        inst = self._instance(components=[
            {"uid": "net.minecraft", "version": "1.21.1"},
            {"uid": "net.neoforged", "version": "21.1.1", "disabled": True},
        ])
        self.assertEqual(PrismInstanceImporter.parse_mmc_pack(os.path.join(inst, "mmc-pack.json")),
                         ("1.21.1", "vanilla", ""))

    def test_discover_reads_name_ram_and_counts(self):
        self._instance()
        self._instance("Zero", cfg="name=Zero\nMaxMemAlloc=0\n")
        found = {i.id: i for i in PrismInstanceImporter.discover_instances([os.path.join(self.root, "instances")])}
        self.assertEqual((found["Inst"].name, found["Inst"].ram, found["Inst"].mod_count), ("My Pack", 6144, 1))
        self.assertEqual(found["Zero"].ram, 4096)  # 0 would make the store reject the imported profile

    def test_quoted_name_is_read_without_its_quotes(self):
        self._instance(cfg=r'''[General]
name="Kış, \"Dünyam\"; 2"
''')
        found = PrismInstanceImporter.discover_instances([os.path.join(self.root, "instances")])
        self.assertEqual(found[0].name, 'Kış, "Dünyam"; 2')

    def test_import_copies_only_game_data(self):
        inst = self._instance()
        info = PrismInstanceImporter.discover_instances([os.path.dirname(inst)])[0]
        info.name = "CON"
        target = os.path.join(self.root, "profiles")
        prof = PrismInstanceImporter.import_instance(info, target)
        self.assertEqual(os.path.basename(prof["path"]), "CON_")
        self.assertEqual(sorted(os.listdir(prof["path"])), [INSTALLING_MARKER, "mods", "options.txt"])
        self.assertEqual((prof["loader"], prof["version"], prof["ram"]), ("fabric", "1.20.1", 6144))
        again = PrismInstanceImporter.import_instance(info, target)
        self.assertEqual(os.path.basename(again["path"]), "CON_ (1)")

    def test_import_keeps_pack_scripts_and_map(self):
        inst = self._instance()
        info = PrismInstanceImporter.discover_instances([os.path.dirname(inst)])[0]
        for d in ("kubejs", "local", "journeymap", "scripts", "openloader", "screenshots", "logs"):
            os.makedirs(os.path.join(info.game_dir, d), exist_ok=True)
        prof = PrismInstanceImporter.import_instance(info, os.path.join(self.root, "profiles"))
        self.assertLessEqual({"kubejs", "local", "journeymap", "scripts", "openloader", "screenshots"}, set(os.listdir(prof["path"])))
        self.assertNotIn("logs", os.listdir(prof["path"]))

    def test_import_gets_its_own_name_and_an_ascii_folder(self):
        inst = self._instance(cfg="name=Зомби Pack\n")
        info = PrismInstanceImporter.discover_instances([os.path.dirname(inst)])[0]
        prof = PrismInstanceImporter.import_instance(info, os.path.join(self.root, "profiles"),
                                                     existing_profiles={"x": {"name": "Зомби Pack"}})
        self.assertEqual((prof["name"], os.path.basename(prof["path"])), ("Зомби Pack (1)", "Pack (1)"))
        self.assertEqual(prof["loader_version"], "0.16.10")

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_import_of_an_open_world_says_so(self):
        import msvcrt
        inst = self._instance()
        info = PrismInstanceImporter.discover_instances([os.path.dirname(inst)])[0]
        world = os.path.join(info.game_dir, "saves", "Home")
        os.makedirs(world)
        target = os.path.join(self.root, "profiles")
        with open(os.path.join(world, "session.lock"), "w+b") as f:
            f.write(b"x")
            f.flush()
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            with self.assertRaisesRegex(RuntimeError, "Home"):
                PrismInstanceImporter.import_instance(info, target)
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        self.assertFalse(os.path.exists(target))

    def test_unfinished_install_is_not_a_profile_and_is_removed(self):
        store = ProfileAndConfigStore(data_dir=self.root, mc_dir=os.path.join(self.root, "mc"))
        half, done, plain = (os.path.join(store.profiles_dir, n) for n in ("half", "done", "plain"))
        store.begin_install(half)
        store.begin_install(done)
        os.makedirs(plain)
        profiles, _, _ = store.load()
        self.assertEqual([p["name"] for p in profiles.values()], ["plain"])
        store.remove_unfinished_installs({**profiles, "d": {"name": "done", "path": done}})
        self.assertEqual(sorted(os.listdir(store.profiles_dir)), ["done", "plain"])
        self.assertEqual(os.listdir(done), [])

    def test_cancelled_import_leaves_nothing(self):
        inst = self._instance()
        info = PrismInstanceImporter.discover_instances([os.path.dirname(inst)])[0]
        target = os.path.join(self.root, "profiles")
        with self.assertRaises(RuntimeError):
            PrismInstanceImporter.import_instance(info, target, is_cancelled=lambda: True)
        self.assertEqual(os.listdir(target), [])


class MetaProviderTests(unittest.TestCase):
    def test_compatible_loaders_follow_version_rules(self):
        keys = lambda v: [k for _, k in PrismMetaProvider.get_compatible_loaders(v, lang="en")]  # noqa: E731
        self.assertEqual(keys("1.20.1"), ["fabric", "forge", "quilt", "optifine", "vanilla"])  # NeoForge starts at 1.20.2
        self.assertEqual(keys("1.20.2"), ["fabric", "neoforge", "forge", "quilt", "optifine", "vanilla"])
        self.assertEqual(keys("1.12.2"), ["forge", "optifine", "vanilla"])
        self.assertIn("forge", keys("26.1"))
        self.assertEqual(keys("b1.7.3"), ["vanilla"])

    def test_filter_versions(self):
        with tempfile.TemporaryDirectory() as d:
            p = PrismMetaProvider(cache_dir=d)
            p._memory_cache = [
                {"version": "26.1", "type": "release"},
                {"version": "26.2-snapshot-1", "type": "snapshot"},
                {"version": "b1.7.3", "type": "old_beta"},
                {"version": "1.14_combat-0", "type": "experiment"},
            ]
            self.assertEqual(p.filter_versions(local_versions=["26.2-snapshot-1"]), ["26.1"])
            self.assertEqual(p.filter_versions(show_snapshots=True, show_old=True, local_versions=["1.20.1"]),
                             ["26.1", "26.2-snapshot-1", "1.20.1", "b1.7.3"])


class _Proc:
    def __init__(self, polls):
        self.polls = list(polls)

    def poll(self):
        return self.polls.pop(0) if self.polls else 0


class PlaytimeTests(unittest.TestCase):
    def test_elapsed_ignores_wall_clock_changes(self):
        t = playtime_tracker.PlaytimeTrackerThread(_Proc([None, 7]), 42)
        got = []
        t.tracking_finished.connect(lambda pid, secs: got.append((pid, secs)))
        with mock.patch("playtime_tracker.time") as clock:
            clock.time.return_value = 2_000_000_000  # stays put, then a DST/NTP jump would not matter
            clock.monotonic.side_effect = [100.0, 1900.0]
            t.run()
        self.assertEqual(got, [("42", 1800)])
        self.assertEqual(t.exit_code, 7)

    def test_loader_error_in_fresh_log(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "latest.log")
            _write(log, "[main/ERROR]: Incompatible mods found!\n")
            t = playtime_tracker.PlaytimeTrackerThread(_Proc([None, None]), 1, log_path=log)
            errors = []
            t.loader_error.connect(errors.append)
            with mock.patch("playtime_tracker.time.sleep"):
                t.run()
        self.assertEqual(errors, ["Incompatible mods found!"])
        self.assertIsNone(playtime_tracker.find_loader_error("Done (3.2s)!"))


class LogWatchTests(unittest.TestCase):
    def test_reads_only_new_text_and_joins_a_split_marker(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "latest.log")
            _write(log, "x" * 5000 + "Incompatible mo")
            t = playtime_tracker.PlaytimeTrackerThread(None, 1, log_path=log)
            self.assertIsNone(t._check_log(0))
            with open(log, "a", encoding="utf-8") as f:
                f.write("ds found!")
            self.assertEqual(t._check_log(0), "Incompatible mods found!")
            _write(log, "Mod resolution failed")  # a new, shorter log
            self.assertEqual(t._check_log(0), "Mod resolution failed")


class _Blocking(QThread):
    progress = Signal(int, int, str)
    finished_import = Signal(bool, object, str)

    def __init__(self, release, parent=None):
        super().__init__(parent)
        self.release = release

    def run(self):
        self.release.wait(5)


class ProfileDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        i18n.set_language("tr")

    def test_version_is_picked_from_a_list_with_filters(self):
        import profile_dialogs
        versions = [{"version": "26.4-snapshot-1", "type": "snapshot"}, {"version": "1.21.1", "type": "release"},
                    {"version": "1.20.1", "type": "release"}, {"version": "b1.7.3", "type": "old_beta"}]
        with mock.patch.object(profile_dialogs.DEFAULT_META_PROVIDER, "_memory_cache", versions), \
                mock.patch.object(profile_dialogs.os, "listdir", return_value=[]):
            d = profile_dialogs.AddProfileDialog()
            combo = d.version_input
            shown = lambda: [combo.itemText(i) for i in range(combo.count())]  # noqa: E731
            self.assertFalse(combo.isEditable())
            self.assertEqual((shown(), combo.currentText()), (["1.21.1", "1.20.1"], "1.21.1"))
            versions.insert(1, {"version": "26.4", "type": "release"})
            d._on_meta_versions_ready(versions)
            self.assertEqual(combo.currentText(), "26.4")
            combo.setCurrentText("1.20.1")
            d._on_meta_versions_ready(versions)
            self.assertEqual(combo.currentText(), "1.20.1")
            d.check_snapshots.setChecked(True)
            d.check_old_versions.setChecked(True)
            self.assertEqual(shown(), [v["version"] for v in versions])
            combo.setCurrentText("1.21.1")
            d.check_old_versions.setChecked(False)
            self.assertEqual(d.get_data()["version"], "1.21.1")
        d.deleteLater()

    def test_closing_dialog_keeps_running_workers_alive(self):
        import profile_dialogs
        d = profile_dialogs.AddProfileDialog()
        release = threading.Event()
        worker = _Blocking(release, parent=d)
        worker.cancel = mock.Mock()
        worker.start()
        d._import_worker = worker
        d._cleanup_workers()
        self.assertIsNone(worker.parent())
        import ui_components
        self.assertIn(worker, ui_components._PARKED_THREADS)
        worker.cancel.assert_called_once()
        d.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)  # the old code aborted here
        release.set()
        self.assertTrue(worker.wait(5000))

    def test_escape_cancels_install_instead_of_hiding_it(self):
        from profile_dialogs import VegaInstallModal
        m = VegaInstallModal("Pack")
        canceled = []
        m.canceled.connect(lambda: canceled.append(True))
        m.show()
        m.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertEqual(canceled, [True])
        self.assertTrue(m.isVisible())
        m._is_cancelled = False
        alt_f4 = mock.Mock(spontaneous=lambda: True)
        m.closeEvent(alt_f4)
        self.assertEqual(canceled, [True, True])
        alt_f4.ignore.assert_called_once()
        m.close()
        m.deleteLater()


if __name__ == "__main__":
    unittest.main()
