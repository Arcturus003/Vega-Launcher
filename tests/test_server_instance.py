import gzip
import hashlib
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from profile_store import long_path
from server_instance import ServerInstance, ServerProperties, SyncDiff, find_client_only_mods, offline_player_id


def _write(path, data, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        f.write(data)


def _archive(path, entries, compression=zipfile.ZIP_STORED):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", compression) as z:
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
            "emberlens-mc1.20.1-1.8.14.jar", "stop_rendering-forge-1.0.3.jar", "holdmyitems-1.20.1-Forge-1.0.6.jar",
            "super_early-1.2.0-1.20.1-forge.jar",
        ]
        shared = ["create-1.20.1-6.0.6.jar", "fabric-api-0.92.6.jar", "irisflower-1.0.jar", "jei-15.jar"]
        for name in client:
            self.assertTrue(ServerInstance.is_client_only_mod(name), name)
        for name in shared:
            self.assertFalse(ServerInstance.is_client_only_mod(name), name)

    def test_researched_names_match_whole_mod_names_only(self):
        from client_mod_names import is_listed_client_mod as listed
        for name in ("MouseTweaks-2.10-mc1.12.2.jar", "Toast Control-1.12.2-1.8.1.jar", "Toast%20Control-1.12.2.jar", "[1.12.2]betterfps-1.4.jar",
                     "Controlling-forge-1.20.1-12.0.2.jar", "extremeSoundMuffler-3.18_1.16.5.jar", "zoomify.jar", "3dskinlayers-forge-1.6.jar"):
            self.assertTrue(listed(name), name)
        # a server side, blocks other mods need, or only the start of another mod's name
        for name in ("appleskin-forge-mc1.20.1-2.5.1.jar", "CTM-MC1.12.2-1.0.2.31.jar", "Ping-Wheel-1.13.1-forge-1.20.1.jar", "lazydfu-0.1.2.jar",
                     "ftb-backups-2.1.2.2.jar", "sound-physics-remastered-forge-1.20.1.jar", "guideme-21.1.22.jar", "blurry-blocks-1.0.jar",
                     "controlling_machines-1.0.jar", "create-1.20.1-6.0.6.jar", "jei-1.20.1.jar", "VanillaFix-1.0.10.jar"):
            self.assertFalse(listed(name), name)

    def test_a_listed_name_is_only_a_candidate(self):
        mods = self._client_mods_dir()
        toml = lambda mod, needs="": f'[[mods]]\nmodId="{mod}"\n' + (f'[[dependencies.{mod}]]\nmodId="{needs}"\nmandatory=true\n' if needs else "")
        jars = {"mousetweaks-1.0.jar": {"META-INF/mods.toml": toml("mousetweaks")},
                "toastcontrol-1.0.jar": {"META-INF/mods.toml": toml("toastcontrol"), "data/toastcontrol/recipes/a.json": "{}"},
                "controlling-1.0.jar": {"META-INF/mods.toml": toml("controlling")},
                "blocks-1.0.jar": {"META-INF/mods.toml": toml("blocks", "controlling"), "data/blocks/recipes/a.json": "{}"},
                "zoomify-1.0.jar": {"META-INF/mods.toml": toml("zoomify")},
                # AtomicStryker's: the server places invisible light blocks. Others with this name only draw light.
                "dynamiclights-1.21.1.2NF.jar": {"META-INF/mods.toml": toml("dynamiclights"), "assets/dynamiclights/blockstates/lit_air.json": "{}"},
                "betterf3-1.0.jar": {"META-INF/mods.toml": toml("betterf3"), "a/N.class": b"net/minecraftforge/fml/network/NetworkRegistry"}}
        for name, files in jars.items():
            _archive(os.path.join(mods, name), files)
        with open(os.path.join(mods, "zoomify-1.0.jar"), "rb") as f:
            zoomify = hashlib.sha512(f.read()).hexdigest()
        modrinth = mock.Mock()
        modrinth.get_versions_by_hashes.return_value = {zoomify: {"project_id": "z", "environment": "client_and_server"}}
        modrinth.get_projects.return_value = []
        self.assertEqual(find_client_only_mods(mods, list(jars), modrinth), {"mousetweaks-1.0.jar"})
        modrinth.get_versions_by_hashes.side_effect = OSError("offline")
        self.assertIn("mousetweaks-1.0.jar", find_client_only_mods(mods, list(jars), modrinth))

    def test_a_client_mod_only_the_server_has_is_set_aside_not_deleted(self):
        client = os.path.dirname(self._client_mods_dir())
        for folder in (os.path.join(client, "mods"), os.path.join(self.server_dir, "mods")):
            _archive(os.path.join(folder, "mousetweaks-1.0.jar"), {"a/A.class": b"x"})
        _archive(os.path.join(self.server_dir, "mods", "zoomify-1.0.jar"), {"a/A.class": b"x"})
        with mock.patch("mod_manager.ModrinthAPI.get_versions_by_hashes", return_value={}), \
             mock.patch("mod_manager.ModrinthAPI.get_projects", return_value=[]):
            self.inst.sync_mods_from_client(client)
        self.assertFalse([n for n in os.listdir(os.path.join(self.server_dir, "mods")) if n.startswith(("mouse", "zoom"))])
        self.assertEqual(os.listdir(os.path.join(self.server_dir, "mods_sadece_istemci")), ["zoomify-1.0.jar"])

    def test_a_file_that_says_client_side_only_stays_out(self):
        mods = self._client_mods_dir()
        mod, only = b"Lnet/minecraftforge/fml/common/Mod;", b"clientSideOnly"
        jars = {"eyes.jar": {"mcmod.info": "[]", "a/Eyes.class": mod + only},
                "tweaker.jar": {"mcmod.info": "[]", "a/Main.class": mod, "a/Gui.class": mod + only},  # one jar, two mods
                "ctmlike.jar": {"mcmod.info": "[]", "a/Ctm.class": mod + only, "a/api/IFacade.class": b"x"},
                "new.jar": {"META-INF/mods.toml": 'clientSideOnly=true\n[[mods]]\nmodId="new"'},
                "normal.jar": {"META-INF/mods.toml": '#clientSideOnly=true\n[[mods]]\nmodId="normal"'}}
        for name, files in jars.items():
            _archive(os.path.join(mods, name), files)
        modrinth = mock.Mock()
        modrinth.get_versions_by_hashes.return_value, modrinth.get_projects.return_value = {}, []
        self.assertEqual(find_client_only_mods(mods, list(jars), modrinth), {"eyes.jar", "new.jar"})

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
        for name in ("scripts", "resources", "structures", "customnpcs", "tacz", "some_new_mod"):  # RLCraft Dregora's server crashed without its scripts
            _write(os.path.join(client, name, "sub", "a.txt"), "x")

        private = ("saves", "logs", "resourcepacks", ".cache", "world_backup", "mods_yedek", "XaeroWaypoints_BACKUP1")
        for name in private:
            _write(os.path.join(client, name, "a.txt"), "x")

        self.inst.import_from_client_profile(client)

        for name in ("scripts", "resources", "structures", "customnpcs", "tacz", "some_new_mod"):
            self.assertTrue(os.path.exists(os.path.join(self.server_dir, name, "sub", "a.txt")), name)
        for name in private:
            self.assertFalse(os.path.exists(os.path.join(self.server_dir, name)), name)
        mods = sorted(os.listdir(os.path.join(self.server_dir, "mods")))
        self.assertEqual(mods, ["create-6.0.6.jar"])
        self.assertTrue(os.path.exists(os.path.join(self.server_dir, "kubejs", "startup_scripts", "items.js")))
        self.assertTrue(os.path.exists(os.path.join(self.server_dir, "config", "create.toml")))
        self.assertFalse(self.inst.eula_accepted())

    def test_every_folder_copy_allows_paths_windows_calls_too_long(self):
        client = os.path.join(self.tmp.name, "client")
        deep = os.path.join(*["a_long_folder_name_of_a_big_pack"] * 8, "x.json")  # needs the prefix unless Windows is set to allow it
        for folder in ("config", "mods_sadece_sunucu/kubejs"):
            _write(long_path(os.path.join(client, folder, deep)), "x")
        _mod(os.path.join(client, "mods", "iris-1.7.0.jar"))
        with mock.patch("server_instance.shutil.copytree", wraps=shutil.copytree) as copy:
            self.inst.import_from_client_profile(client)
            _write(long_path(os.path.join(client, "tacz", deep)), "x")
            self.assertEqual(self.inst.add_missing_pack_dirs(client), ["tacz"])
        for call in copy.call_args_list:
            self.assertEqual([p for p in map(os.fspath, call.args[:2]) if p != long_path(p)], [])
        for folder in ("config", "kubejs", "tacz"):
            self.assertTrue(os.path.isfile(long_path(os.path.join(self.server_dir, folder, deep))), folder)
        self.assertEqual(os.listdir(os.path.join(self.server_dir, "mods")), [])  # client mods are still left out
        for folder in (client, self.server_dir):
            shutil.rmtree(long_path(folder))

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

    def test_the_packs_server_only_files_reach_the_server_and_stay(self):
        client = os.path.join(self.tmp.name, "client")
        only = os.path.join(client, "mods_sadece_sunucu")
        _mod(os.path.join(client, "mods", "create.jar"))
        _mod(os.path.join(only, "mods", "krypton.jar"))
        _write(os.path.join(only, "server.properties"), "level-type=skyblock\n")
        _write(os.path.join(only, "eula.txt"), "eula=true\n")
        s_mods = os.path.join(self.server_dir, "mods")

        self.inst.import_from_client_profile(client)
        self.assertEqual(sorted(os.listdir(s_mods)), ["create.jar", "krypton.jar"])
        self.assertIn("level-type=skyblock", self._read("server.properties"))
        self.assertFalse(self.inst.eula_accepted())  # a pack cannot accept it for the user
        self.assertFalse(os.path.exists(os.path.join(self.server_dir, "mods_sadece_sunucu")))
        self.assertEqual(self.inst.sync_mods_from_client(client), SyncDiff())

        os.remove(os.path.join(only, "mods", "krypton.jar"))  # the pack's next version dropped it
        self.inst.sync_mods_from_client(client)
        self.assertEqual(os.listdir(s_mods), ["create.jar"])

    def test_an_import_cut_short_is_completed_by_the_next_start(self):
        client = os.path.join(self.tmp.name, "client")
        for name in ("a.jar", "b.jar"):
            _mod(os.path.join(client, "mods", name), name)
        for name in ("config", "kubejs"):
            _write(os.path.join(client, name, "x.toml"), "pack")
        real = shutil.copytree

        def closed(src, dst, **kwargs):
            if os.path.basename(src) == "config":
                raise KeyboardInterrupt
            return real(src, dst, **kwargs)

        with mock.patch("server_instance.shutil.copytree", side_effect=closed), self.assertRaises(KeyboardInterrupt):
            self.inst.import_from_client_profile(client, "p1")
        self.assertEqual(self.inst.read_profile_id(), "p1")
        self.assertEqual(self.inst.sync_mods_from_client(client).failed, ())
        self.assertEqual(self.inst.add_missing_pack_dirs(client), ["config", "kubejs"])
        self.assertEqual(self._read("config/x.toml"), "pack")
        self.assertEqual(self.inst.add_missing_pack_dirs(client), [])

    def test_a_fabric_client_mod_that_a_block_mod_requires_stays(self):
        mods = os.path.join(self.tmp.name, "mods")
        for name in ("ctm", "zoom"):
            _archive(os.path.join(mods, name + ".jar"), {"fabric.mod.json": json.dumps({"id": name, "environment": "client"})})
        _archive(os.path.join(mods, "chipped.jar"), {"fabric.mod.json": json.dumps({"id": "chipped", "depends": {"ctm": "*"}}),
                                                     "assets/chipped/blockstates/a.json": "{}"})
        self.assertEqual(find_client_only_mods(mods, os.listdir(mods)), {"zoom.jar"})

    def test_a_mods_folder_named_like_a_world_goes_to_the_server(self):
        from server_instance import pack_dirs
        for name in ("world", "world_nether", "world-old", "world 2", "worldshape"):
            os.makedirs(os.path.join(self.tmp.name, "p", name))
        self.assertEqual(pack_dirs(os.path.join(self.tmp.name, "p")), ["worldshape"])

    def test_a_modpack_server_gets_enough_memory_and_allows_flying(self):
        client = os.path.join(self.tmp.name, "client")
        for i in range(100):
            _write(os.path.join(client, "mods", f"m{i}.jar"), "x")
        with mock.patch("server_instance.find_client_only_mods", return_value=set()), \
                mock.patch("psutil.virtual_memory", return_value=mock.Mock(total=16 << 30)):
            self.inst.import_from_client_profile(client)
        self.assertEqual(self.inst.read_ram_gb(), 6)
        self.assertIn("allow-flight=true", self._read("server.properties"))

        os.makedirs(os.path.join(self.tmp.name, "vanilla"))
        plain = ServerInstance(os.path.join(self.tmp.name, "plain"))
        plain.import_from_client_profile(os.path.join(self.tmp.name, "vanilla"))
        self.assertEqual(plain.read_ram_gb(), 4)
        self.assertIn("allow-flight=false", open(os.path.join(plain.server_dir, "server.properties"), encoding="utf-8").read())

    def test_a_client_mod_does_not_come_back_without_internet(self):
        client = os.path.join(self.tmp.name, "client")
        for name in ("create.jar", "culling.jar"):
            _mod(os.path.join(client, "mods", name), name)
        with open(os.path.join(client, "mods", "culling.jar"), "rb") as f:
            answer = {hashlib.sha512(f.read()).hexdigest(): {"project_id": "p", "environment": "client_only"}}
        with mock.patch("mod_manager.ModrinthAPI.get_versions_by_hashes", return_value=answer), \
                mock.patch("mod_manager.ModrinthAPI.get_projects", return_value=[]):
            self.inst.import_from_client_profile(client)
        for _ in range(2):  # setUp: offline
            self.inst.sync_mods_from_client(client)
            self.assertEqual(os.listdir(os.path.join(self.server_dir, "mods")), ["create.jar"])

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

    def test_a_mod_switched_off_in_the_profile_stays_while_the_world_uses_it(self):
        client = os.path.join(self.tmp.name, "client")
        c_mods, s_mods = os.path.join(client, "mods"), os.path.join(self.server_dir, "mods")
        fabric = lambda name, *needs: {"fabric.mod.json": json.dumps({"id": name, "depends": {n: "*" for n in needs}})}
        chairs = {**fabric("chairs", "chairlib"), "data/chairs/recipes/chair.json": "{}"}
        for name, entries in {"chairs-1": chairs, "chairlib": fabric("chairlib"), "chat": fabric("chat"), "jei": fabric("jei")}.items():
            _archive(os.path.join(c_mods, name + ".jar"), entries)
        switch = lambda name, off: os.rename(*[os.path.join(c_mods, name + e) for e in ((".jar", ".jar.disabled") if off else (".jar.disabled", ".jar"))])
        jars = lambda: sorted(n for n in os.listdir(s_mods) if n.endswith(".jar"))
        self.inst.sync_mods_from_client(client)
        switch("chairs-1", True)
        self.inst.sync_mods_from_client(client)
        self.assertEqual(jars(), ["chairlib.jar", "chat.jar", "jei.jar"])  # nobody has played there yet
        switch("chairs-1", False)
        self.inst.sync_mods_from_client(client)

        world = os.path.join(self.server_dir, "world")
        _write(os.path.join(world, "playerdata", "a.dat"), "x")
        with gzip.open(os.path.join(world, "level.dat"), "wb") as f:
            f.write(b"chairs")
        for name in ("chairs-1", "chairlib", "chat"):
            switch(name, True)
        for _ in range(2):  # the next start decides the same
            diff = self.inst.sync_mods_from_client(client)
            self.assertEqual(diff.kept, ("chairlib.jar", "chairs-1.jar"))  # with the library it needs
            self.assertEqual(jars(), ["chairlib.jar", "chairs-1.jar", "jei.jar"])
            self.assertNotIn("chairs-1.jar.disabled", os.listdir(s_mods))
        _write(os.path.join(world, "level.dat"), "damaged")
        self.assertEqual(self.inst.sync_mods_from_client(client).kept, ("chairlib.jar", "chairs-1.jar"))

        new, off = (os.path.join(c_mods, n + ".jar.disabled") for n in ("chairs-2", "chairs-1"))
        os.rename(off, new)  # updated while it was switched off
        for _ in range(2):
            self.assertEqual(self.inst.sync_mods_from_client(client).kept, ("chairlib.jar", "chairs-1.jar"))
            self.assertEqual(jars(), ["chairlib.jar", "chairs-1.jar", "jei.jar"])
            self.assertNotIn("chairs-2.jar.disabled", os.listdir(s_mods))
        os.rename(new, off)

        _archive(os.path.join(c_mods, "chairs-2.jar"), chairs)  # the old version is only switched off
        self.inst.sync_mods_from_client(client)
        self.assertEqual(jars(), ["chairlib.jar", "chairs-2.jar", "jei.jar"])

    def test_mod_damaged_in_the_profile_stays_on_the_server(self):
        client = os.path.join(self.tmp.name, "client")
        c_mods, s_mods = os.path.join(client, "mods"), os.path.join(self.server_dir, "mods")
        bodies = {n: {"fabric.mod.json": json.dumps({"id": n, "depends": {"x": "y" * 300}})} for n in ("cut", "inside", "jei")}
        for name, entries in bodies.items():
            _archive(os.path.join(c_mods, name + ".jar"), entries, zipfile.ZIP_DEFLATED)
        everything = ["cut.jar", "inside.jar", "jei.jar"]
        contents = lambda: {n: Path(s_mods, n).read_bytes() for n in os.listdir(s_mods)}
        with mock.patch("mod_manager.ModrinthAPI.get_versions_by_hashes", side_effect=ConnectionError):
            self.inst.sync_mods_from_client(client)
            self.assertEqual(sorted(os.listdir(s_mods)), everything)
            before = contents()
            with open(os.path.join(c_mods, "cut.jar"), "r+b") as f:
                f.truncate(60)  # a download cut short
            with open(os.path.join(c_mods, "inside.jar"), "r+b") as f:
                f.seek(30 + len("fabric.mod.json"))
                f.write(b"\xff" * 20)
            for _ in range(2):
                self.inst.sync_mods_from_client(client)
                self.assertEqual(contents(), before)
            _archive(os.path.join(c_mods, "cut.jar"), bodies["cut"], zipfile.ZIP_DEFLATED)  # repaired, still offline
            self.inst.sync_mods_from_client(client)
            self.assertEqual(sorted(os.listdir(s_mods)), everything)
            os.remove(os.path.join(c_mods, "inside.jar"))  # thrown away: gone from the server as before
            self.inst.sync_mods_from_client(client)
            self.assertEqual(sorted(os.listdir(s_mods)), ["cut.jar", "jei.jar"])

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

    def test_the_files_own_label_beats_the_labels_of_the_projects_other_versions(self):
        import hashlib
        mods = os.path.join(self.tmp.name, "client", "mods")
        labels = {"tooltips.jar": "client_only_server_optional", "hud.jar": "client_only", "old.jar": "unknown",
                  "rain.jar": "client_only", "neo.jar": "client_only",  # open a network channel: no joining without them
                  "zoom.jar": "client_only"}  # its channel is optional
        by_hash = {}
        for name, env in labels.items():
            neo = "net/neoforged/neoforge/network/registration/PayloadRegistrar"
            channel = {"rain.jar": {"Net.class": "net/minecraftforge/network/NetworkRegistry"}, "neo.jar": {"Net.class": neo},
                       "zoom.jar": {"Net.class": neo + "\x00\x08optional"}}.get(name, {})
            _archive(os.path.join(mods, name), {"META-INF/mods.toml": f'[[mods]]\nmodId="{name[:-4]}"\n', **channel})
            with open(os.path.join(mods, name), "rb") as f:
                by_hash[hashlib.sha512(f.read()).hexdigest()] = {"project_id": name, "environment": env}
        modrinth = mock.Mock()
        modrinth.get_versions_by_hashes.return_value = by_hash
        modrinth.get_projects.side_effect = lambda ids: [
            {"id": i, "environment": ["client_only", "client_and_server"]} for i in ids]
        self.assertEqual(find_client_only_mods(mods, labels, transport=modrinth), {"hud.jar", "old.jar", "zoom.jar"})

    def test_a_client_labelled_library_of_a_two_sided_mod_is_kept(self):
        import hashlib
        mods = os.path.join(self.tmp.name, "client", "mods")
        by_hash = {}
        for name, env, needs in (("lanterns", "client_and_server", "gear"), ("gear", "client_only", "lib"),
                                 ("lib", "client_only", ""), ("hud", "client_only", "")):
            path = os.path.join(mods, name + ".jar")
            _archive(path, {"fabric.mod.json": json.dumps({"id": name, "depends": {needs: "*"} if needs else {}}), "A.class": name})
            with open(path, "rb") as f:
                by_hash[hashlib.sha512(f.read()).hexdigest()] = {"project_id": name, "environment": env}
        modrinth = mock.Mock()
        modrinth.get_versions_by_hashes.return_value = by_hash
        modrinth.get_projects.return_value = []
        self.assertEqual(find_client_only_mods(mods, os.listdir(mods), transport=modrinth), {"hud.jar"})

    CRASH = (
        "-- MOD oculus --\nDetails:\n\tMod File: /C:/srv/mods/emberlens.jar\n"
        "\tFailure message: Emberlens (oculus) has failed to load correctly\n"
        "\t\tjava.lang.RuntimeException: Attempted to load class net/minecraft/client/gui/screens/Screen for invalid dist DEDICATED_SERVER\n"
        "Stacktrace:\n\tat a.b\n"
        "-- MOD hold --\nDetails:\n\tMod File: /C:/srv/mods/hold.jar\n\tFailure message: Hold (hold) has failed to load correctly\n"
        "\t\tjava.lang.NoClassDefFoundError: com/mojang/blaze3d/pipeline/RenderCall\nStacktrace:\n"
        "-- MOD broken --\nDetails:\n\tMod File: /C:/srv/mods/broken.jar\n\tFailure message: Broken (broken) has failed to load correctly\n"
        "\t\tjava.lang.NullPointerException: x\nStacktrace:\n\tat y: java.lang.NoClassDefFoundError: net/minecraft/client/Z\n"
        "-- System Details --\n")

    def _crashing_mods(self):
        mods = os.path.join(self.server_dir, "mods")
        for name, needs in (("emberlens", ""), ("hold", ""), ("broken", ""), ("addon", "emberlens")):
            _archive(os.path.join(mods, name + ".jar"), {"fabric.mod.json": json.dumps(
                {"id": name + "_id", "depends": {needs + "_id": "*"} if needs else {}})})
        return mods

    def test_client_mods_that_crash_the_server_are_set_aside(self):
        mods = self._crashing_mods()
        self.assertEqual(self.inst.set_aside_client_mods(self.CRASH)[0], ["addon.jar", "emberlens.jar", "hold.jar"])
        self.assertEqual(os.listdir(mods), ["broken.jar"])  # a real bug is not a client-only mod
        self.assertTrue(os.path.exists(os.path.join(self.server_dir, "mods_sadece_istemci", "hold.jar")))
        self.assertEqual(self.inst.set_aside_client_mods(self.CRASH)[0], [])  # nothing left: no endless restarts

    def test_a_crash_without_a_report_is_traced_to_the_jar_even_inside_another_jar(self):
        import io
        import zipfile
        mods = os.path.join(self.server_dir, "mods")
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            z.writestr("net/caff/PreLaunchChecks.class", "")
        _archive(os.path.join(mods, "sodium.jar"), {"fabric.mod.json": '{"id": "sodium"}'})
        with zipfile.ZipFile(os.path.join(mods, "sodium.jar"), "a") as z:
            z.writestr("META-INF/jarjar/service.jar", inner.getvalue())
        _archive(os.path.join(mods, "create.jar"), {"fabric.mod.json": '{"id": "create"}', "com/create/Main.class": ""})
        trace = ("[main/WARN]: java.lang.NoClassDefFoundError: net/minecraft/client/Harmless\nat com.create.Main.x(Main.java:1)\n"
                 'Exception in thread "main" {}\n'
                 "at java.base/java.util.List.of(List.java:1)\n"
                 "at LAYER SERVICE/s@1+mc1.21.1/net.caff.PreLaunchChecks.check(PreLaunchChecks.java:136)\n"
                 "at com.create.Main.run(Main.java:5)\n")
        self.assertEqual(self.inst.set_aside_client_mods("", trace.format("java.lang.IllegalStateException: other"))[0], [])
        self.assertEqual(self.inst.set_aside_client_mods("", trace.format("java.lang.NoClassDefFoundError: org/lwjgl/Version"))[0],
                         ["sodium.jar"])

    def test_a_mod_broken_by_another_mods_mixin_is_not_blamed(self):
        mods = os.path.join(self.server_dir, "mods")
        _archive(os.path.join(mods, "create.jar"), {"fabric.mod.json": '{"id": "create"}'})
        _archive(os.path.join(mods, "camera.jar"), {"fabric.mod.json": '{"id": "shouldersurfing"}'})
        crash = ("-- MOD create --\nDetails:\n\tCaused by 1: x.MixinApplyError: Mixin [s.mixins.json:create.ClientMixin from mod"
                 " shouldersurfing] from phase [DEFAULT]\n\tMod File: /C:/srv/mods/create.jar\n"
                 "\tFailure message: Create (create) has failed to load correctly\n"
                 "\tException message: x.ClassMetadataNotFoundException: net.minecraft.client.Minecraft\nStacktrace:\n")
        self.assertEqual(self.inst.set_aside_client_mods(crash)[0], ["camera.jar"])
        self.assertEqual(os.listdir(mods), ["create.jar"])

    def test_old_forge_marks_the_failed_mods_in_its_table(self):
        mods = os.path.join(self.server_dir, "mods")
        rows = {"1.7.10": ("\tUC\tchisel{2.9} [Chisel] (chisel.jar) \n\tUE\tpresence{v1} [Presence] (presence.jar) \n", ),
                "1.12.2": ("\t| LC     | chisel   | 2.9 | chisel.jar   | None |\n\t| LCE    | presence | 1   | presence.jar | None |\n", )}
        crash = ("---- Minecraft Crash Report ----\ncpw.mods.fml.common.LoaderException: java.lang.NoClassDefFoundError: {}\n"
                 "\tat cpw.mods.fml.common.Loader.loadMods(Loader.java:544)\n-- System Details --\nDetails:\n")
        for version, (table,) in rows.items():
            with self.subTest(version):
                for name in ("chisel", "presence"):
                    _archive(os.path.join(mods, name + ".jar"), {name + "/Main.class": b"x"})
                self.assertEqual(self.inst.set_aside_client_mods(crash.format("some/lib/Missing") + table), ([], []))
                self.assertEqual(self.inst.set_aside_client_mods(
                    crash.format("net/minecraft/client/entity/EntityClientPlayerMP") + table), (["presence.jar"], []))
                self.assertTrue(os.path.exists(os.path.join(mods, "chisel.jar")))

    def test_older_mixin_messages_name_the_culprit_by_its_config_file(self):
        mods = os.path.join(self.server_dir, "mods")
        _archive(os.path.join(mods, "create.jar"), {"fabric.mod.json": '{"id": "create"}'})
        crash = ("-- MOD create --\n\tCaused by 1: x.MixinApplyError: Mixin [{}.mixins.json:create.ClientMixin] from phase [DEFAULT]\n"
                 "\tMod File: /C:/srv/mods/create.jar\n\tFailure message: Create (create) has failed to load correctly\n"
                 "\t\tjava.lang.NoClassDefFoundError: net/minecraft/client/Minecraft\nStacktrace:\n")
        self.assertEqual(self.inst.set_aside_client_mods(crash.format("unknown")), ([], []))  # nobody, never the victim
        _archive(os.path.join(mods, "camera.jar"), {"fabric.mod.json": '{"id": "c"}', "camera.mixins.json": "{}"})
        self.assertEqual(self.inst.set_aside_client_mods(crash.format("camera")), (["camera.jar"], []))

    def _victim_and_mixins(self, *mixin_mods):
        """victim.jar, and mods whose mixin puts client code into it (texts below are from real test servers)."""
        utf8 = lambda s: b"\x01" + len(s).to_bytes(2, "big") + s.encode()
        mods = os.path.join(self.server_dir, "mods")
        _archive(os.path.join(mods, "victim.jar"), {"fabric.mod.json": '{"id": "victim"}', "bad/victim/Main.class": b"x"})
        for name, side in mixin_mods:
            _archive(os.path.join(mods, name + ".jar"), {
                "fabric.mod.json": json.dumps({"id": name}), name + ".mixins.json": json.dumps({"package": name + ".mx", side: ["Mix"]}),
                name + "/mx/Mix.class": utf8("bad.victim.Main") + utf8("net/minecraft/client/Minecraft")})

    FORGE_MIXIN = ("-- MOD victim --\nDetails:\n\tMod File: /C:/srv/mods/victim.jar\n\tFailure message: victim has class loading errors\n"
                   "\t\torg.spongepowered.asm.mixin.transformer.throwables.MixinTransformerError: An unexpected critical error was encountered\n"
                   "\tException message: org.spongepowered.asm.mixin.throwables.ClassMetadataNotFoundException: net.minecraft.client.Minecraft\n"
                   "Stacktrace:\n\tat x.Y.z(Y.java:1)\n")

    def test_unnamed_mixin_failure_finds_the_mod_that_changed_the_victim(self):
        self._victim_and_mixins(("badmixin", "mixins"), ("addon", "client"))  # client mixins never run on a server
        self.assertEqual(self.inst.set_aside_client_mods(self.FORGE_MIXIN), (["badmixin.jar"], []))

    def test_unnamed_mixin_failure_with_several_suspects_blames_nobody(self):
        self._victim_and_mixins(("one", "mixins"), ("two", "mixins"))
        self.assertEqual(self.inst.set_aside_client_mods(self.FORGE_MIXIN), ([], []))

    def test_neoforge_attach_error_names_the_culprit(self):
        self._victim_and_mixins(("badmixin", "mixins"), ("two", "mixins"))
        crash = ("-- Mod loading issue for: victim --\n\tCaused by 1: x.MixinPreProcessorException: Attach error for badmixin.mixins.json:Mix "
                 "from mod badmixin during activity: [Transform]\n" + self.FORGE_MIXIN.split("Details:\n")[1])
        self.assertEqual(self.inst.set_aside_client_mods(crash), (["badmixin.jar"], []))

    def test_injected_code_is_blamed_on_the_mod_named_in_it(self):
        self._victim_and_mixins(("badmixin", "mixins"))
        _archive(os.path.join(self.server_dir, "mods", "lazy.jar"), {"fabric.mod.json": '{"id": "lazy"}', "bad/lazy/Main.class": b"x"})
        log = ("[main/ERROR]: Failed to start the minecraft server\njava.lang.RuntimeException: Could not execute entrypoint stage\n"
               "Suppressed: java.lang.NoClassDefFoundError: net/minecraft/class_310\nat bad.victim.Main.handler$zza000$%sboom(Main.java:502)\n"
               "at bad.victim.Main.work(Main.java)\nCaused by: java.lang.NoClassDefFoundError: net/minecraft/class_310\n"
               "at bad.lazy.Main.<clinit>(Main.java:2)\n")
        self.assertEqual(self.inst.set_aside_client_mods("", log % "badmixin$"), (["badmixin.jar"], []))
        self.assertEqual(self.inst.set_aside_client_mods("", log % ""), (["lazy.jar"], []))  # unnamed: only the next error counts

    def test_changing_only_vanilla_blocks_is_not_adding_items(self):
        mods = self._crashing_mods()
        _archive(os.path.join(mods, "hold.jar"),
                 {"fabric.mod.json": '{"id": "hold_id"}', "assets/minecraft/blockstates/grass_block.json": "{}"})
        self.assertIn("hold.jar", self.inst.set_aside_client_mods(self.CRASH)[0])

    def test_a_mod_with_items_is_never_set_aside(self):
        mods = self._crashing_mods()
        _archive(os.path.join(mods, "hold.jar"), {"fabric.mod.json": '{"id": "hold_id"}', "data/hold/recipes/a.json": "{}"})
        self.assertEqual(self.inst.set_aside_client_mods(self.CRASH), (["addon.jar", "emberlens.jar"], ["hold.jar"]))
        self.assertEqual(sorted(os.listdir(mods)), ["broken.jar", "hold.jar"])

    def test_a_mod_the_world_already_uses_is_never_set_aside(self):
        import gzip
        mods = self._crashing_mods()
        os.makedirs(os.path.join(self.server_dir, "world"))
        with gzip.open(os.path.join(self.server_dir, "world", "level.dat"), "wb") as f:
            f.write(b"ModId hold_id")
        _write(os.path.join(self.server_dir, "world", "playerdata", "a.dat"), "x")
        self.assertEqual(self.inst.set_aside_client_mods(self.CRASH), (["addon.jar", "emberlens.jar"], ["hold.jar"]))
        self.assertEqual(sorted(os.listdir(mods)), ["broken.jar", "hold.jar"])

    def test_a_world_nobody_has_played_does_not_stop_the_repair(self):
        import gzip
        self._crashing_mods()
        os.makedirs(os.path.join(self.server_dir, "world"))
        with gzip.open(os.path.join(self.server_dir, "world", "level.dat"), "wb") as f:
            f.write(b"ModId hold_id")  # the failed first start already wrote this
        self.assertIn("hold.jar", self.inst.set_aside_client_mods(self.CRASH)[0])

    def test_a_fabric_crash_is_traced_to_the_jar(self):
        mods = os.path.join(self.server_dir, "mods")
        _archive(os.path.join(mods, "zoom.jar"), {"fabric.mod.json": '{"id": "zoom"}', "bad/zoom/Main.class": ""})
        log = ("[main/ERROR]: Failed to start the minecraft server\n"
               "java.lang.RuntimeException: Could not execute entrypoint stage 'main' due to errors, provided by 'zoom'!\n"
               "at net.fabricmc.loader.impl.FabricLoaderImpl.x(FabricLoaderImpl.java:1) ~[fabric-loader.jar:?]\n"
               "Caused by: java.lang.NoClassDefFoundError: net/minecraft/class_310\n"
               "at bad.zoom.Main.onInitialize(Main.java:2) ~[zoom.jar:?]\n")
        self.assertEqual(self.inst.set_aside_client_mods("", log), (["zoom.jar"], []))

    def test_wrong_client_label_on_a_mod_with_items_is_ignored(self):
        import hashlib
        mods = os.path.join(self.tmp.name, "client", "mods")
        by_hash = {}
        for name, extra, needs in (("tools", {"data/tools/recipes/a.json": "{}"}, "lib"), ("lib", {}, "")):
            path = os.path.join(mods, name + ".jar")
            _archive(path, {"fabric.mod.json": json.dumps({"id": name, "depends": {needs: "*"} if needs else {}}), **extra})
            with open(path, "rb") as f:
                by_hash[hashlib.sha512(f.read()).hexdigest()] = {"project_id": name, "environment": "client_only"}
        modrinth = mock.Mock()
        modrinth.get_versions_by_hashes.return_value = by_hash
        self.assertEqual(find_client_only_mods(mods, os.listdir(mods), transport=modrinth), set())

    def test_older_server_gets_missing_pack_folders_once_without_losing_its_files(self):
        client = os.path.join(self.tmp.name, "client")
        _write(os.path.join(client, "customnpcs", "clones", "Rogue.json"), "pack")
        _write(os.path.join(client, "customnpcs", "a.json"), "pack")
        _write(os.path.join(client, "kubejs", "deleted_by_admin.js"), "x")
        _write(os.path.join(self.server_dir, "customnpcs", "a.json"), "mine")
        self.assertEqual(self.inst.add_missing_pack_dirs(client), ["customnpcs"])
        self.assertEqual((self._read("customnpcs/a.json"), self._read("customnpcs/clones/Rogue.json")), ("mine", "pack"))
        self.assertFalse(os.path.exists(os.path.join(self.server_dir, "kubejs", "deleted_by_admin.js")))
        self.assertEqual(self.inst.add_missing_pack_dirs(client), [])

    def test_properties_saved_in_the_turkish_windows_code_page_are_read_and_kept(self):
        from join_pack import read_server_properties
        path = os.path.join(self.server_dir, "server.properties")
        os.makedirs(self.server_dir, exist_ok=True)
        with open(path, "wb") as f:
            f.write("level-name=evim\r\nserver-port=25999\r\nresource-pack-prompt=Güneş\r\n".encode("cp1254"))
        props = self.inst.read_properties()
        self.assertEqual((props.level_name, str(props.server_port)), ("evim", "25999"))
        self.assertEqual(read_server_properties(self.server_dir)["resource-pack-prompt"], "Güneş")
        self.inst.set_whitelist_on(True)
        self.assertTrue(self.inst.is_whitelist_on())
        with open(path, encoding="utf-8") as f:
            self.assertIn("resource-pack-prompt=Güneş\n", f.read())

    def test_folders_of_the_player_do_not_go_to_the_server(self):
        from server_instance import pack_dirs
        with tempfile.TemporaryDirectory() as profile:
            for name in ("Distant_Horizons_server_data", "figura", "essential", "emotes", "mcef-libraries", "customnpcs"):
                os.makedirs(os.path.join(profile, name))
            self.assertEqual(pack_dirs(profile), ["customnpcs"])

    def test_a_locked_mod_leaves_the_others_in_place_too(self):
        import server_instance
        with tempfile.TemporaryDirectory() as server:
            mods = os.path.join(server, "mods")
            os.makedirs(mods)
            for name in ("a.jar", "b.jar"):
                with zipfile.ZipFile(os.path.join(mods, name), "w") as z:
                    z.writestr("x", "y")
            real, calls = os.replace, []

            def second_is_locked(src, dst):
                calls.append(src)
                if len(calls) == 2:
                    raise PermissionError("in use")
                real(src, dst)
            with mock.patch.object(server_instance, "client_mods_in_crash", return_value={"a.jar", "b.jar"}), \
                    mock.patch("server_instance.os.replace", second_is_locked), self.assertRaises(PermissionError):
                server_instance.ServerInstance(server).set_aside_client_mods("crash")
            self.assertEqual(sorted(os.listdir(mods)), ["a.jar", "b.jar"])

    def test_missing_or_half_updated_profile_adds_no_pack_folders(self):
        client = os.path.join(self.tmp.name, "client")
        self.assertEqual(self.inst.add_missing_pack_dirs(client), [])  # deleted profile: the server must still start
        _mod(os.path.join(client, "mods", "a.jar"))
        _mod(os.path.join(client, "mods.old_bak", "a.jar"))  # a modpack update is running
        _write(os.path.join(client, "customnpcs", "half.json"), "x")
        self.assertEqual(self.inst.add_missing_pack_dirs(client), [])
        os.rename(os.path.join(client, "mods.old_bak"), os.path.join(self.tmp.name, "gone"))
        self.assertEqual(self.inst.add_missing_pack_dirs(client), ["customnpcs"])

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
                ("1.17.1", "forge", "2.14.1", True), ("1.17.1", "forge", "2.15.0", False), ("1.18", "forge", "2.14.1", True),
                ("1.18.1", "forge", "2.17.0", False), ("1.20.1", "forge", None, False), ("1.16.5", "purpur", None, False)):
            inst, d = self._server(mc, loader)
            if log4j:
                os.makedirs(os.path.join(d, "libraries", "org", "apache", "logging", "log4j", "log4j-core", log4j))
            self.assertEqual(inst.has_log4j_hole(), expected, (mc, loader, log4j))

    def test_log4j_hole_of_old_fabric_loaders(self):
        for mc, build, expected in (("1.16.5", "0.12.5", True), ("1.16.5", "0.12.11", True), ("1.16.5", "0.12.12", False),
                                    ("1.17.1", "0.16.10", False), ("1.17.1", None, True), ("1.18.1", "0.12.5", False)):
            inst, d = self._server(mc, "fabric")
            with zipfile.ZipFile(os.path.join(d, "server.jar"), "w") as z:
                z.writestr("install.properties", f"game-version={mc}\n" + (f"fabric-loader-version={build}\n" if build else ""))
            self.assertEqual(inst.has_log4j_hole(), expected, (mc, build))

    def test_log4j_of_an_engine_used_before_does_not_count(self):
        for started, left_over, expected in (("2.11.2", "2.15.0", True), ("2.15.0", "2.11.2", False)):
            core = "libraries/org/apache/logging/log4j/log4j-core/"
            for new_forge in (False, True):
                inst, d = self._server("1.17.1" if new_forge else "1.16.5")
                for version in (started, left_over):
                    os.makedirs(os.path.join(d, core, version))
                jar = f"{core}{started}/log4j-core-{started}.jar"
                if new_forge:
                    args = "libraries/net/minecraftforge/forge/1.17.1-37.0.1/win_args.txt"
                    _write(os.path.join(d, args), f"-p a.jar;{jar};b.jar\n--launchTarget forgeserver\n")
                    _write(os.path.join(d, "run.bat"), f"java @user_jvm_args.txt @{args} %*\npause\n")
                else:
                    with zipfile.ZipFile(os.path.join(d, "server.jar"), "w") as z:  # a manifest wraps its long lines
                        z.writestr("META-INF/MANIFEST.MF", f"Class-Path: libraries/a.jar {jar[:60]}\r\n {jar[60:]} b.jar\r\n")
                self.assertEqual(inst.has_log4j_hole(), expected, (started, new_forge))


if __name__ == "__main__":
    unittest.main()
