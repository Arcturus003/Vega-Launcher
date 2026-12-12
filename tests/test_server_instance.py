import json
import os
import tempfile
import unittest

from server_instance import ServerInstance, ServerProperties


def _write(path, data, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        f.write(data)


class ServerInstanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server_dir = os.path.join(self.tmp.name, "srv")
        self.inst = ServerInstance(self.server_dir)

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
    def test_initialize_directory_writes_eula_and_defaults(self):
        self.inst.initialize_directory()
        self.assertEqual(self._read("eula.txt").strip(), "eula=true")
        self.assertIn("server-port=25565", self._read("server.properties"))

    def test_has_launch_artifact(self):
        self.assertFalse(self.inst.has_launch_artifact())
        _write(os.path.join(self.server_dir, "run.bat"), "java -jar x")
        self.assertTrue(self.inst.has_launch_artifact())

    def test_ensure_boot_ready_flips_false_eula_and_fills_empty_props(self):
        _write(os.path.join(self.server_dir, "eula.txt"), "#by Mojang\neula=false\n")
        _write(os.path.join(self.server_dir, "server.properties"), "# only comments\n")
        self.inst.ensure_boot_ready()
        eula = self._read("eula.txt")
        self.assertIn("eula=true", eula)
        self.assertNotIn("eula=false", eula)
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
            _write(os.path.join(client, "mods", name), b"x", "wb")
        _write(os.path.join(client, "config", "create.toml"), "a=1\n")

        self.inst.import_from_client_profile(client)

        mods = sorted(os.listdir(os.path.join(self.server_dir, "mods")))
        self.assertEqual(mods, ["create-6.0.6.jar"])
        self.assertTrue(os.path.exists(os.path.join(self.server_dir, "config", "create.toml")))
        self.assertTrue(os.path.exists(os.path.join(self.server_dir, "eula.txt")))

    def test_sync_mods_from_client(self):
        client = os.path.join(self.tmp.name, "client")
        _write(os.path.join(client, "mods", "create-6.0.6.jar"), b"new-bytes", "wb")
        _write(os.path.join(client, "mods", "sodium-0.5.jar"), b"x", "wb")
        s_mods = os.path.join(self.server_dir, "mods")
        _write(os.path.join(s_mods, "create-6.0.6.jar"), b"old", "wb")  # size differs -> recopied
        _write(os.path.join(s_mods, "oculus-1.7.jar"), b"x", "wb")       # client-only -> removed
        _write(os.path.join(s_mods, "playit-oculus-bridge.jar"), b"x", "wb")  # playit is kept
        _write(os.path.join(s_mods, "server-only.jar"), b"x", "wb")      # not in client -> kept

        diff = self.inst.sync_mods_from_client(client)

        self.assertEqual((diff.added, diff.removed), (1, 1))
        self.assertEqual(
            sorted(os.listdir(s_mods)),
            ["create-6.0.6.jar", "playit-oculus-bridge.jar", "server-only.jar"],
        )
        with open(os.path.join(s_mods, "create-6.0.6.jar"), "rb") as f:
            self.assertEqual(f.read(), b"new-bytes")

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

    def test_raw_properties_update(self):
        _write(os.path.join(self.server_dir, "server.properties"), "# c\nmotd=old\nhardcore=false")
        result = self.inst.update_raw_properties({"motd": "new", "white-list": "true"})
        self.assertEqual(result["motd"], "new")
        self.assertEqual(result["hardcore"], "false")
        self.assertEqual(result["white-list"], "true")
        self.assertTrue(self._read("server.properties").startswith("# c\n"))
        self.assertFalse(os.path.exists(os.path.join(self.server_dir, "server.properties.tmp")))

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
        self.assertEqual(inst.update_raw_properties({"a": 1}), {})
        self.assertEqual(inst.count_content_and_backups(), (0, 0))


if __name__ == "__main__":
    unittest.main()
