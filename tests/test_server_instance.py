import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from server_instance import ServerInstance, ServerProperties, find_client_only_mods, offline_player_id


def _write(path, data, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        f.write(data)


def _archive(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)


def _mod(path, tag="x"):
    _archive(path, {"META-INF/neoforge.mods.toml": f"[[mods]]\nmodId='{tag}'\n", "a/A.class": tag})


class ServerInstanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server_dir = os.path.join(self.tmp.name, "srv")
        self.inst = ServerInstance(self.server_dir)
        offline = mock.patch("mod_manager.ModrinthAPI.get_versions_by_hashes", side_effect=OSError("offline"))
        offline.start()
        self.addCleanup(offline.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def _read(self, name):
        with open(os.path.join(self.server_dir, name), encoding="utf-8") as f:
            return f.read()

    # --- client-only filter -------------------------------------------------
    def test_client_only_mod_detection(self):
        client = [
            "sodium-fabric-0.5.8.jar", "embeddium-0.3.jar", "oculus-mc1.20.1-1.7.0.jar",
            "iris-1.7.0.jar", "xaero_minimap.jar",
            "colorwheel-forge-1.1.1%2Bmc1.20.1.jar", "colorwheel_patcher-forge-1.0.3%2Bmc1.20.1.jar",
        ]
        shared = ["create-1.20.1-6.0.6.jar", "fabric-api-0.92.6.jar", "irisflower-1.0.jar", "jei-15.jar"]
        for name in client:
            self.assertTrue(ServerInstance.is_client_only_mod(name), name)
        for name in shared:
            self.assertFalse(ServerInstance.is_client_only_mod(name), name)

    # --- directory bootstrap ------------------------------------------------
    def test_initialize_directory_writes_defaults_but_accepts_no_eula(self):
        self.inst.initialize_directory()
        self.assertFalse(self.inst.eula_accepted())
        self.assertIn("server-port=25565", self._read("server.properties"))

    def test_has_launch_artifact(self):
        self.assertFalse(self.inst.has_launch_artifact())
        _write(os.path.join(self.server_dir, "run.bat"), "java -jar x")
        self.assertTrue(self.inst.has_launch_artifact())

    def test_ensure_boot_ready_keeps_a_refused_eula_and_fills_empty_props(self):
        _write(os.path.join(self.server_dir, "eula.txt"), "#by Mojang\neula=false\n")
        _write(os.path.join(self.server_dir, "server.properties"), "# only comments\n")
        self.inst.ensure_boot_ready()
        self.assertFalse(self.inst.eula_accepted())
        self.inst.accept_eula()
        self.assertTrue(self.inst.eula_accepted())
        self.assertIn("max-players=20", self._read("server.properties"))

    def test_ensure_boot_ready_keeps_existing_props(self):
        _write(os.path.join(self.server_dir, "eula.txt"), "eula=true\n")
        _write(os.path.join(self.server_dir, "server.properties"), "motd=Mine\n")
        self.inst.ensure_boot_ready()
        self.assertEqual(self._read("server.properties"), "motd=Mine\n")
        self.assertEqual(self._read("eula.txt"), "eula=true\n")

    # --- import / sync from client profile ----------------------------------
    def test_import_from_client_profile_filters_client_mods_and_copies_config(self):
        client = os.path.join(self.tmp.name, "client")
        for name in ("iris-1.7.0.jar", "colorwheel-forge-1.1.1.jar", "create-6.0.6.jar"):
            _mod(os.path.join(client, "mods", name))
        _write(os.path.join(client, "kubejs", "startup_scripts", "items.js"), "x")
        _write(os.path.join(client, "config", "create.toml"), "a=1\n")
        for name in ("scripts", "resources", "structures"):  # RLCraft Dregora's server crashed without its scripts
            _write(os.path.join(client, name, "sub", "a.txt"), "x")

        self.inst.import_from_client_profile(client)

        for name in ("scripts", "resources", "structures"):
            self.assertTrue(os.path.exists(os.path.join(self.server_dir, name, "sub", "a.txt")), name)
        mods = sorted(os.listdir(os.path.join(self.server_dir, "mods")))
        self.assertEqual(mods, ["create-6.0.6.jar"])
        self.assertTrue(os.path.exists(os.path.join(self.server_dir, "kubejs", "startup_scripts", "items.js")))
        self.assertTrue(os.path.exists(os.path.join(self.server_dir, "config", "create.toml")))
        self.assertFalse(self.inst.eula_accepted())

    def test_sync_mods_from_client(self):
        client = os.path.join(self.tmp.name, "client")
        _mod(os.path.join(client, "mods", "create-6.0.6.jar"), "new-bytes-longer")
        _mod(os.path.join(client, "mods", "sodium-0.5.jar"))
        s_mods = os.path.join(self.server_dir, "mods")
        _mod(os.path.join(s_mods, "create-6.0.6.jar"), "old")  # size differs -> recopied
        _mod(os.path.join(s_mods, "oculus-1.7.jar"))           # client-only -> removed
        _mod(os.path.join(s_mods, "playit-oculus-bridge.jar"))  # playit is kept
        _mod(os.path.join(s_mods, "server-only.jar"))          # not in client -> kept

        diff = self.inst.sync_mods_from_client(client)

        self.assertEqual((diff.added, diff.removed), (1, 1))
        self.assertEqual(
            sorted(os.listdir(s_mods)),
            ["create-6.0.6.jar", "playit-oculus-bridge.jar", "server-only.jar"],
        )
        with zipfile.ZipFile(os.path.join(s_mods, "create-6.0.6.jar")) as z:
            self.assertEqual(z.read("a/A.class"), b"new-bytes-longer")

    def test_sync_names_the_mods_it_could_not_copy(self):
        client = os.path.join(self.tmp.name, "client")
        for name in ("a.jar", "b.jar"):
            _mod(os.path.join(client, "mods", name))
        _write(os.path.join(client, "mods", "sub", "x.txt"), "x")
        real = shutil.copy2

        def full_disk(src, dst, **kw):
            if os.path.basename(src) in ("b.jar", "x.txt"):
                raise OSError("disk full")
            return real(src, dst, **kw)
        with mock.patch("server_instance.shutil.copy2", full_disk), mock.patch("shutil.copytree", side_effect=OSError("disk full")):
            diff = self.inst.sync_mods_from_client(client)
        self.assertEqual((diff.added, diff.failed), (1, ("b.jar", "sub")))
        self.assertEqual(self.inst.sync_mods_from_client(client).failed, ())  # tried again next time
        self.assertTrue(os.path.isfile(os.path.join(self.server_dir, "mods", "sub", "x.txt")))

    def test_player_statuses_read_ops_once(self):
        _write(os.path.join(self.server_dir, "ops.json"), json.dumps([{"name": "Bob"}, "junk"]))
        with mock.patch.object(self.inst, "_op_names", wraps=self.inst._op_names) as read:
            ops = {s.name: s.op for s in self.inst.get_player_statuses({"bob", "Eve"})}
        self.assertEqual(ops, {"bob": True, "Eve": False})
        read.assert_called_once()

    def test_sync_follows_client_updates_and_removals(self):
        client = os.path.join(self.tmp.name, "client", "mods")
        s_mods = os.path.join(self.server_dir, "mods")
        for name in ("create-1.0.jar", "jei.jar", "same.jar"):
            _mod(os.path.join(client, name), "a")
        _mod(os.path.join(s_mods, "server-only.jar"), "serveronly")
        self.inst.sync_mods_from_client(os.path.dirname(client))
        os.remove(os.path.join(client, "create-1.0.jar"))
        os.remove(os.path.join(client, "jei.jar"))
        _mod(os.path.join(client, "create-1.1.jar"), "create")
        _mod(os.path.join(client, "same.jar"), "b")  # same size, other content
        os.utime(os.path.join(client, "same.jar"), (1, 1))

        diff = self.inst.sync_mods_from_client(os.path.dirname(client))
        self.assertEqual((diff.added, diff.removed), (2, 2))
        self.assertEqual(sorted(os.listdir(s_mods)), ["create-1.1.jar", "same.jar", "server-only.jar"])
        with zipfile.ZipFile(os.path.join(s_mods, "same.jar")) as z:
            self.assertEqual(z.read("a/A.class"), b"b")

        # half-way through a modpack update, or an emptied folder: the server keeps its mods
        os.rename(client, client + ".old_bak")
        os.makedirs(client)
        self.inst.sync_mods_from_client(os.path.dirname(client))
        os.rename(client + ".old_bak", client + "_gone")
        self.inst.sync_mods_from_client(os.path.dirname(client))
        self.assertEqual(sorted(os.listdir(s_mods)), ["create-1.1.jar", "same.jar", "server-only.jar"])

    def test_mod_removed_or_replaced_on_the_server_stays_out(self):
        client = os.path.join(self.tmp.name, "client")
        s_mods = os.path.join(self.server_dir, "mods")
        for name in ("bad.jar", "lib-1.jar"):
            _mod(os.path.join(client, "mods", name))
        self.inst.import_from_client_profile(client)
        os.remove(os.path.join(s_mods, "bad.jar"))
        os.replace(os.path.join(s_mods, "lib-1.jar"), os.path.join(s_mods, "lib-2.jar"))
        for _ in range(2):
            self.inst.sync_mods_from_client(client)
            self.assertEqual(sorted(os.listdir(s_mods)), ["lib-2.jar"])
        shutil.rmtree(s_mods)  # the whole folder lost is not a choice
        self.inst.sync_mods_from_client(client)
        self.assertEqual(sorted(os.listdir(s_mods)), ["bad.jar", "lib-1.jar"])

    def test_sync_drops_untracked_older_versions_matching_client_mod_id(self):
        """Servers created before vega_synced_mods.json must not accumulate duplicate old+new jars."""
        client = os.path.join(self.tmp.name, "client")
        s_mods = os.path.join(self.server_dir, "mods")
        _mod(os.path.join(client, "mods", "createdeco-2.2.0.jar"), "createdeco")
        _mod(os.path.join(s_mods, "createdeco-2.1.3.jar"), "createdeco")
        _mod(os.path.join(s_mods, "server-extra.jar"), "serverextra")
        _mod(os.path.join(s_mods, "playit-neoforge.jar"), "playit_companion")

        diff = self.inst.sync_mods_from_client(client)
        self.assertEqual((diff.added, diff.removed), (1, 1))
        self.assertEqual(
            sorted(os.listdir(s_mods)),
            ["createdeco-2.2.0.jar", "playit-neoforge.jar", "server-extra.jar"],
        )

    def test_full_disk_keeps_the_old_properties(self):
        path = os.path.join(self.server_dir, "server.properties")
        _write(path, "difficulty=3\ngamemode=1\nrcon.port=5\n")
        props = self.inst.read_properties()
        self.assertEqual((props.difficulty, props.gamemode), ("hard", "creative"))
        with mock.patch("server_instance.os.replace", side_effect=OSError(28, "disk full")), self.assertRaises(OSError):
            self.inst.write_properties(props)
        with open(path, encoding="utf-8") as f:
            self.assertIn("rcon.port=5", f.read())

    # --- what really is a client mod ------------------------------------------
    def _client_mods_dir(self):
        mods = os.path.join(self.tmp.name, "client", "mods")
        _mod(os.path.join(mods, "create.jar"))
        _archive(os.path.join(mods, "385587-8884656.jar"), {"shaders/final.fsh": "x"})        # CurseForge shader pack
        _archive(os.path.join(mods, "537890-6724067.jar"), {"pack.mcmeta": "{}", "assets/a": "x"})  # resource pack
        _archive(os.path.join(mods, "zoom.jar"), {"fabric.mod.json": json.dumps({"environment": "client"})})
        _archive(os.path.join(mods, "both.jar"), {"fabric.mod.json": json.dumps({"environment": "*"})})
        _write(os.path.join(mods, "broken.jar"), b"not a zip", "wb")
        return mods

    def test_mods_needing_a_removed_client_mod_are_removed_too(self):
        d = os.path.join(self.tmp.name, "mods")
        fabric = lambda mid, deps: {"fabric.mod.json": json.dumps({"id": mid, "depends": deps}), "a/A.class": mid}
        _archive(os.path.join(d, "sodium-fabric-0.5.jar"), fabric("sodium", {}))
        _archive(os.path.join(d, "Cull Less Leaves.jar"), fabric("cull-less-leaves", {"sodium": "<0.6", "minecraft": "*"}))
        _archive(os.path.join(d, "create.jar"), fabric("create", {"fabric-api": "*", "java": ">=17"}))
        _archive(os.path.join(d, "menus.jar"), {"META-INF/mods.toml": "[[mods]]\nmodId='menus'\n[[dependencies.menus]]\n"
                  "modId='sodium'\nmandatory=true\nside='CLIENT'\n", "a/A.class": "m"})
        bad = find_client_only_mods(d, os.listdir(d))
        self.assertEqual(bad, {"sodium-fabric-0.5.jar", "Cull Less Leaves.jar"})  # menus only needs it on the client

    def test_server_java_honours_what_the_mods_need(self):
        from mod_metadata import mods_min_java
        d = os.path.join(self.tmp.name, "mods")
        _archive(os.path.join(d, "elevator.jar"), {"fabric.mod.json": json.dumps({"id": "e", "depends": {"java": ">=21"}})})
        _mod(os.path.join(d, "neo.jar"))
        self.assertEqual(mods_min_java(d), 21)
        self.assertEqual(mods_min_java(os.path.join(self.tmp.name, "none")), 0)

    def test_packs_and_client_mods_never_reach_the_server(self):
        mods = self._client_mods_dir()
        self.inst.import_from_client_profile(os.path.dirname(mods))
        self.assertEqual(sorted(os.listdir(os.path.join(self.server_dir, "mods"))), ["both.jar", "create.jar"])

    def test_modrinth_client_only_is_skipped_but_server_optional_kept(self):
        mods = self._client_mods_dir()
        _mod(os.path.join(mods, "mousetweaks.jar"), "mt")
        _mod(os.path.join(mods, "minimap2.jar"), "m2")

        class _Modrinth:
            @staticmethod
            def get_versions_by_hashes(hashes, algorithm="sha512"):
                import hashlib
                out = {}
                for name, pid in (("mousetweaks.jar", "MT"), ("minimap2.jar", "M2")):
                    with open(os.path.join(mods, name), "rb") as f:
                        out[hashlib.sha512(f.read()).hexdigest()] = {"project_id": pid}
                return out

            @staticmethod
            def get_projects(ids):
                return [{"id": "MT", "environment": ["client_only"]},
                        {"id": "M2", "environment": ["client_only_server_optional"]}]

        bad = find_client_only_mods(mods, os.listdir(mods), transport=_Modrinth)
        self.assertEqual(bad, {"385587-8884656.jar", "537890-6724067.jar", "zoom.jar", "broken.jar",
                               "mousetweaks.jar"})

    def test_memorysweep_is_client_only(self):
        self.assertTrue(ServerInstance.is_client_only_mod("memorysweep-universal-3.0.0.jar"))

    def test_sync_without_client_mods_dir_is_noop(self):
        diff = self.inst.sync_mods_from_client(os.path.join(self.tmp.name, "missing"))
        self.assertEqual((diff.added, diff.removed), (0, 0))

    # --- server.properties --------------------------------------------------
    def test_read_properties_defaults_when_missing(self):
        self.assertEqual(self.inst.read_properties(), ServerProperties())

    def test_read_properties_ignores_bad_values(self):
        _write(os.path.join(self.server_dir, "server.properties"),
               "max-players=abc\nview-distance=12\nonline-mode=false\npvp=false\ndifficulty=\nmotd=a=b\n")
        p = self.inst.read_properties()
        self.assertEqual(p.max_players, 20)
        self.assertEqual(p.view_distance, 12)
        self.assertFalse(p.online_mode)
        self.assertFalse(p.pvp)
        self.assertEqual(p.difficulty, "easy")
        self.assertEqual(p.motd, "a=b")

    def test_motd_is_plain_ascii_and_round_trips(self):
        from server_instance import escape_property, unescape_property
        for text in ("\u00a7aHoş geldin\nİkinci \\ satır 😀", " boşluk", "a=b: c!", ""):
            escaped = escape_property(text)
            self.assertTrue(escaped.isascii() and "\n" not in escaped, escaped)
            self.assertEqual(unescape_property(escaped), text)
        self.assertEqual(escape_property("§aş\n😀"), r"\u00A7a\u015F\n\uD83D\uDE00")
        self.assertEqual(unescape_property(r"Merhaba\! \u00A7a\:"), "Merhaba! §a:")  # as the server rewrites it

    def test_format_motd(self):
        from server_instance import format_motd
        f = lambda *a: format_motd(*a)[0].replace("\u00a7", "&")
        s = lambda t: t.replace("&", "\u00a7")
        self.assertEqual(f("Vega", -1, -1, "a"), "&aVega")
        self.assertEqual(f(s("&aVe&cga"), -1, -1, "b"), "&bVega")  # the whole line gets one colour
        self.assertEqual(f("Vega SMP", 0, 4, "6"), "&6Vega&r SMP")
        self.assertEqual(f(s("&aVega SMP"), 7, 10, "l"), "&aVega &lSMP")
        self.assertEqual(f(s("&aVega &lSMP"), 9, 12, "l"), "&aVega SMP")  # again = off
        self.assertEqual(f(s("&lVega"), -1, -1, "c"), "&c&lVega")  # a colour keeps the style
        self.assertEqual(f(s("&c&lVega"), -1, -1, "r"), "Vega")
        self.assertEqual([f("", -1, -1, "c"), f(s("&c"), -1, -1, "e"), f(s("&c"), -1, -1, "l")], ["&c", "&e", "&c&l"])
        text, first, last = format_motd(s("&aVega SMP"), 7, 10, "c")
        self.assertEqual(text[first:last], "SMP")

    def test_write_properties_round_trip_preserves_unknown_keys_and_comments(self):
        _write(os.path.join(self.server_dir, "server.properties"),
               "#Minecraft server properties\nenable-rcon=true\nmax-players=5")
        props = ServerProperties(max_players=42, difficulty="hard", online_mode=False,
                                 level_name="  ", level_seed=" 123 ", server_port="25570")
        self.inst.write_properties(props)

        text = self._read("server.properties")
        self.assertTrue(text.startswith("#Minecraft server properties\n"))
        self.assertIn("enable-rcon=true\n", text)
        self.assertEqual(text.count("max-players="), 1)
        back = self.inst.read_properties()
        self.assertEqual(back.max_players, 42)
        self.assertEqual(back.difficulty, "hard")
        self.assertFalse(back.online_mode)
        self.assertEqual(back.level_name, "world")  # blank name falls back
        self.assertEqual(back.level_seed, "123")
        self.assertEqual(back.server_port, "25570")

    def test_vega_settings_do_not_overwrite_each_other(self):
        os.makedirs(self.server_dir, exist_ok=True)
        self.assertEqual((self.inst.read_ram_gb(), self.inst.read_profile_id()), (4, ""))
        self.inst.write_ram_gb(8)
        self.inst.write_profile_id("p1")
        self.inst.write_ram_gb(6)
        self.assertEqual((self.inst.read_ram_gb(), self.inst.read_profile_id()), (6, "p1"))

    def test_a_short_file_lock_does_not_lose_the_settings(self):
        os.makedirs(self.server_dir, exist_ok=True)
        real, calls = os.replace, []

        def locked_once(src, dest):
            calls.append(dest)
            if len(calls) == 1:
                raise PermissionError(5, "locked by antivirus")
            real(src, dest)
        with mock.patch("profile_store.os.replace", side_effect=locked_once):
            self.inst.write_properties(ServerProperties(max_players=42))
        self.assertEqual((len(calls), self.inst.read_properties().max_players), (2, 42))

    # --- players / dashboard counts -----------------------------------------
    def test_player_statuses_online_first_and_op_case_insensitive(self):
        _write(os.path.join(self.server_dir, "usercache.json"),
               json.dumps([{"name": "zed"}, {"name": "Alice"}, {"bad": 1}, "junk"]))
        _write(os.path.join(self.server_dir, "ops.json"), json.dumps([{"name": "ALICE"}]))

        statuses = self.inst.get_player_statuses({"bob"})

        self.assertEqual([s.name for s in statuses], ["bob", "Alice", "zed"])
        self.assertEqual([s.online for s in statuses], [True, False, False])
        self.assertEqual([s.op for s in statuses], [False, True, False])

    def test_corrupt_player_files_are_tolerated(self):
        _write(os.path.join(self.server_dir, "usercache.json"), "{not json")
        _write(os.path.join(self.server_dir, "ops.json"), "{not json")
        self.assertEqual(self.inst.list_known_players(), set())
        self.assertFalse(self.inst.is_player_op("x"))

    def test_count_content_and_backups(self):
        self.assertEqual(self.inst.count_content_and_backups(), (0, 0))
        _write(os.path.join(self.server_dir, "mods", "a.jar"), b"", "wb")
        _write(os.path.join(self.server_dir, "mods", "a.jar.disabled"), b"", "wb")
        _write(os.path.join(self.server_dir, "plugins", "b.JAR"), b"", "wb")
        _write(os.path.join(self.server_dir, "backups", "x.zip"), b"", "wb")
        self.assertEqual(self.inst.count_content_and_backups(), (2, 1))

    def test_empty_server_dir_is_safe(self):
        inst = ServerInstance("")
        inst.initialize_directory()
        inst.ensure_boot_ready()
        self.assertEqual(inst.read_properties(), ServerProperties())
        self.assertEqual(inst.count_content_and_backups(), (0, 0))


class OldServerVersionTests(unittest.TestCase):
    """What the launcher writes must mean the same to servers older than the format it uses."""

    def _server(self, mc, loader="forge"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        spec = mock.Mock(mc_version=mc, loader=loader)
        patcher = mock.patch("runtime_provisioner.RuntimeProvisioner.detect_server_runtime", return_value=spec)
        patcher.start()
        self.addCleanup(patcher.stop)
        return ServerInstance(tmp.name), tmp.name

    def test_difficulty_and_gamemode_are_numbers_before_1_14(self):
        for mc, expected in (("1.12.2", ("3", "1")), ("1.13.2", ("3", "1")), ("1.14", ("hard", "creative")), ("", ("hard", "creative"))):
            inst, d = self._server(mc)
            inst.write_properties(ServerProperties(difficulty="hard", gamemode="creative"))
            inst.ensure_boot_ready()
            with open(os.path.join(d, "server.properties"), encoding="utf-8") as f:
                lines = f.read().splitlines()
            self.assertIn(f"difficulty={expected[0]}", lines, mc)
            self.assertIn(f"gamemode={expected[1]}", lines, mc)
            self.assertEqual((inst.read_properties().difficulty, inst.read_properties().gamemode), ("hard", "creative"))

    def test_ban_saved_for_the_paid_account_is_noticed(self):
        inst, d = self._server("1.12.2")
        with open(os.path.join(d, "banned-players.json"), "w") as f:
            f.write('[{"name": "Notch", "uuid": "069a79f4-44e9-4726-a5be-fca90e38aaf5"},'
                    ' {"name": "Ali", "uuid": "%s"}]' % offline_player_id("Ali"))
        for online_mode, expected in ((False, True), (True, False)):
            inst.write_properties(ServerProperties(online_mode=online_mode))
            self.assertEqual(inst.has_paid_account_id("banned-players.json", "notch"), expected)
        inst.write_properties(ServerProperties(online_mode=False))
        self.assertFalse(inst.has_paid_account_id("banned-players.json", "Ali"))
        self.assertFalse(inst.has_paid_account_id("ops.json", "Notch"))

    def test_log4j_hole(self):
        for mc, loader, log4j, expected in (
                ("1.12.2", "forge", "2.15.0", False), ("1.12.2", "forge", None, True), ("1.7.10", "forge", "2.0-beta9", True),
                ("1.20.1", "forge", None, False), ("1.16.5", "fabric", None, False), ("1.16.5", "purpur", None, False)):
            inst, d = self._server(mc, loader)
            if log4j:
                os.makedirs(os.path.join(d, "libraries", "org", "apache", "logging", "log4j", "log4j-core", log4j))
            self.assertEqual(inst.has_log4j_hole(), expected, (mc, loader, log4j))


if __name__ == "__main__":
    unittest.main()
