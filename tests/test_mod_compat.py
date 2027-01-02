import hashlib
import json
import os
import tempfile
import unittest
import zipfile

import mod_compat as mc
import mod_manager as mm


def _toml(path, mod_id, version, deps=(), bundled=()):
    text = f'[[mods]]\nmodId="{mod_id}"\nversion="{version}"\n'
    for dep, kind, spec in deps:
        text += f'[[dependencies.{mod_id}]]\nmodId="{dep}"\ntype="{kind}"\nversionRange="{spec}"\n'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/neoforge.mods.toml", text)
        for inner in bundled:
            z.write(inner, "META-INF/jarjar/" + os.path.basename(inner))


class VersionTests(unittest.TestCase):
    def test_maven_ranges(self):
        for version, spec, want in (
                ("6.0.8", "[6.0.7,6.1.0)", True), ("6.1.0", "[6.0.7,6.1.0)", False), ("6.0.10", "[6.0.9,)", True),
                ("1.21.1", "[1.21.1]", True), ("1.21.1", "[1.21,1.21.1)", False), ("1.21.1", "[1.21.1,]", True),
                ("1.0", "(,1.0],[1.2,)", True), ("1.1", "(,1.0],[1.2,)", False), ("1.0", "*", True), ("1.0", "2.0", True),
                ("21.0.0-beta", "[21.0.0,)", False), ("21.1.228", "[21-beta,)", True), ("1.21-1.3", "[1.21-1.4,)", False),
                ("1.0.0", "[1,1]", True), ("", "[1,)", True)):
            self.assertEqual(mc.version_matches(version, spec), want, (version, spec))

    def test_fabric_predicates(self):
        for version, spec, want in (
                ("0.6.13+mc1.21.1", ["0.6.x"], True), ("0.7.0", ["0.6.x"], False), ("0.7.0", ["0.6.x", ">=0.7"], True),
                ("0.6.10", [">=0.6.9- <0.6.10-"], False), ("0.6.10-beta.1", ["<0.6.10-"], False), ("0.6.9", ["<0.6.10-"], True),
                ("1.9", ["^1.2.3"], True), ("2.0", ["^1.2.3"], False), ("1.21.4", ["~1.21.1"], True), ("1.22", ["~1.21.1"], False),
                ("1.0", ["*"], True), ("1.0", ["1.0.0"], True), ("1.1", ["=1.0"], False)):
            self.assertEqual(mc.version_matches(version, spec), want, (version, spec))


class ApplyTests(unittest.TestCase):
    platform = {"neoforge": "21.1.200"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mods, self.web = os.path.join(tmp.name, "mods"), os.path.join(tmp.name, "web")
        os.makedirs(self.mods)
        os.makedirs(self.web)

    def _update(self, *mod_ids):
        """Update every named mod from <id>-1.jar in the folder to <id>-2.jar on the "web"."""
        updates = {}
        for m in mod_ids:
            with open(os.path.join(self.web, f"{m}-2.jar"), "rb") as f:
                sha1 = hashlib.sha1(f.read()).hexdigest()
            updates[f"{m}-1.jar"] = {"url": f"{m}-2.jar", "filename": f"{m}-2.jar", "sha1": sha1}

        def download(url, dest):
            with open(os.path.join(self.web, url), "rb") as src, open(dest, "wb") as out:
                out.write(src.read())
            return True
        return mm.apply_mod_updates(self.mods, updates, download=download, loader="neoforge", platform=self.platform)

    def _old(self, mod_id, *a, **k):
        _toml(os.path.join(self.mods, f"{mod_id}-1.jar"), mod_id, "1.0", *a, **k)

    def _new(self, mod_id, *a, **k):
        _toml(os.path.join(self.web, f"{mod_id}-2.jar"), mod_id, "2.0", *a, **k)

    def test_library_stays_when_a_mod_without_update_needs_the_old_one(self):
        self._old("create")
        self._new("create")
        self._old("addon", [("create", "required", "[1.0,2.0)")])
        self._old("free")
        self._new("free")
        self.assertEqual(self._update("create", "free"), (["free-1.jar"], [], {"create-1.jar": "addon-1.jar"}))
        self.assertEqual(sorted(os.listdir(self.mods)), ["addon-1.jar", "create-1.jar", "free-2.jar"])

    def test_mods_that_need_each_others_new_version_move_together(self):
        self._old("create")
        self._new("create")
        self._old("addon", [("create", "required", "[1.0,2.0)")])
        self._new("addon", [("create", "required", "[2.0,)")])
        self.assertEqual(self._update("addon", "create"), (["addon-1.jar", "create-1.jar"], [], {}))

    def test_update_that_moved_its_code_waits_for_the_add_on_that_calls_it(self):
        def classes(path, **code):
            with zipfile.ZipFile(path, "a") as z:
                for name, body in code.items():
                    z.writestr(name.replace("__", "/") + ".class", body)

        def start():
            for folder in (self.mods, self.web):
                for name in os.listdir(folder):
                    os.remove(os.path.join(folder, name))
            self._old("stuff")
            classes(os.path.join(self.mods, "stuff-1.jar"), net__old__stuff__Main="", net__old__stuff__item__Pack="", lib__shaded__x__A="")
            self._new("stuff")
            classes(os.path.join(self.web, "stuff-2.jar"), net__renamed__stuff__Main="")
            self._old("compat")  # says nothing about needing "stuff"
            classes(os.path.join(self.mods, "compat-1.jar"), me__compat__Mixin="..net/old/stuff/item/Pack..")
            with open(os.path.join(self.mods, "broken.jar"), "wb") as f:
                f.write(b"no zip")

        start()
        self.assertEqual(self._update("stuff"), ([], [], {"stuff-1.jar": "compat-1.jar"}))
        start()
        self._new("compat")
        classes(os.path.join(self.web, "compat-2.jar"), me__compat__Mixin="..net/renamed/stuff/Main..")
        self.assertEqual(self._update("stuff", "compat"), (["stuff-1.jar", "compat-1.jar"], [], {}))
        # the new add-on cannot be installed, so its old one still needs the old code
        start()
        self._new("compat", [("neoforge", "required", "[99,)")])
        self.assertEqual(self._update("stuff", "compat"), ([], [], {"compat-1.jar": "neoforge", "stuff-1.jar": "compat-1.jar"}))
        # nobody uses the moved code: the other mod brings its own copy
        start()
        classes(os.path.join(self.mods, "compat-1.jar"), net__old__stuff__Own="")
        self.assertEqual(self._update("stuff"), (["stuff-1.jar"], [], {}))

    def test_a_damaged_mod_does_not_stop_the_other_updates(self):
        self._old("stuff")
        self._new("stuff")
        for path, name in ((os.path.join(self.mods, "stuff-1.jar"), "net/old/stuff/Main.class"),
                           (os.path.join(self.web, "stuff-2.jar"), "net/renamed/stuff/Main.class")):
            with zipfile.ZipFile(path, "a") as z:
                z.writestr(name, "")
        self._old("hurt")
        hurt = os.path.join(self.mods, "hurt-1.jar")
        with zipfile.ZipFile(hurt, "a") as z:
            z.writestr("me/hurt/Main.class", "GOOD BYTES")
        with open(hurt, "rb") as f:
            data = f.read()
        with open(hurt, "wb") as f:
            f.write(data.replace(b"GOOD BYTES", b"EVIL BYTES"))  # the checksum no longer fits
        self.assertEqual(self._update("stuff"), (["stuff-1.jar"], [], {}))

    def test_held_library_holds_the_updates_that_need_it(self):
        self._old("create")
        self._new("create")
        self._old("stuck", [("create", "required", "[1.0,2.0)")])
        self._old("addon")
        self._new("addon", [("create", "required", "[2.0,)")])
        done, _failed, held = self._update("addon", "create")
        self.assertEqual((done, set(held)), ([], {"addon-1.jar", "create-1.jar"}))

    def test_missing_dependency_newer_loader_and_declared_incompatibility(self):
        for m, dep in (("a", ("newlib", "required", "")), ("b", ("neoforge", "required", "[21.1.228,)")),
                       ("c", ("other", "incompatible", "[1.0,)")), ("d", ("other", "optional", "[5,)")),
                       ("e", ("absent", "optional", "[5,)"))):
            self._old(m)
            self._new(m, [dep])
        self._old("other")
        done, _failed, held = self._update("a", "b", "c", "d", "e")
        self.assertEqual(done, ["e-1.jar"])
        self.assertEqual(held, {"a-1.jar": "newlib", "b-1.jar": "neoforge", "c-1.jar": "other", "d-1.jar": "other"})

    def test_bundled_library_and_existing_problem_do_not_hold_updates(self):
        lib = os.path.join(self.web, "lib.jar")
        _toml(lib, "lib", "3.0")
        self._old("a", [("gone", "required", "")])  # already broken before the update
        self._new("a", [("gone", "required", ""), ("minecraft", "required", "[1.21,1.21.1)"), ("lib", "required", "[3,)")], bundled=[lib])
        self.assertEqual(self._update("a"), (["a-1.jar"], [], {}))

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_one_locked_jar_undoes_the_whole_update(self):
        for m in ("a", "b"):
            self._old(m)
            self._new(m)
        with open(os.path.join(self.mods, "b-1.jar"), "rb"):
            self.assertEqual(self._update("a", "b"), ([], ["a-1.jar", "b-1.jar"], {}))
        self.assertEqual(sorted(os.listdir(self.mods)), ["a-1.jar", "b-1.jar"])

    def test_platform_versions(self):
        self.assertEqual(mc.platform_versions("neoforge", "neoforge-21.1.228"), {"neoforge": "21.1.228"})
        self.assertEqual(mc.platform_versions("forge", "1.20.1-forge-47.4.0")["forge"], "47.4.0")
        self.assertEqual(mc.platform_versions("fabric", "fabric-loader-0.16.9-1.21.1")["fabricloader"], "0.16.9")
        self.assertEqual(mc.platform_versions("fabric", None)["fabricloader"], "")

    def test_fabric_jar(self):
        path = os.path.join(self.mods, "iris.jar")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("fabric.mod.json", json.dumps({"id": "iris", "version": "1.8", "depends": {"sodium": "0.6.x", "java": ">=21"},
                                                      "breaks": {"optifine": "*"}}))
        self.assertEqual(mc.read_mod_info(path, "fabric").deps,
                         [("sodium", "required", ["0.6.x"]), ("optifine", "incompatible", ["*"])])

    def test_old_forge_does_not_read_mods_toml(self):
        with tempfile.TemporaryDirectory() as mods:
            with zipfile.ZipFile(os.path.join(mods, "shields-1.12.2.jar"), "w") as z:
                z.writestr("META-INF/mods.toml", '[[mods]]\nmodId="shields"\n[[dependencies.shields]]\nmodId="forge"\nmandatory=true\nversionRange="[26,)"')
            self.assertIsNone(mc.loader_upgrade_needed(mods, "forge", "14.23.5.2855"))
            self.assertIsNotNone(mc.loader_upgrade_needed(mods, "forge", "25.0.10"))

    def test_loader_upgrade_needed(self):
        _toml(os.path.join(self.mods, "createdeco.jar"), "createdeco", "2.2.0", [("neoforge", "required", "[21.1.268,)")])
        self.assertEqual(mc.loader_upgrade_needed(self.mods, "neoforge", "21.1.267", side="SERVER"), ("createdeco", "[21.1.268,)"))
        self.assertIsNone(mc.loader_upgrade_needed(self.mods, "neoforge", "21.1.268", side="SERVER"))

        # Upper-bound-only cap cannot be fixed by upgrading
        cap_dir = os.path.join(self.web, "cap")
        os.makedirs(cap_dir)
        _toml(os.path.join(cap_dir, "old.jar"), "oldmod", "1.0", [("neoforge", "required", "(,21.1.200)")])
        self.assertIsNone(mc.loader_upgrade_needed(cap_dir, "neoforge", "21.1.267", side="SERVER"))

        # Side filtering: CLIENT-only requirement does not trigger a server upgrade
        side_dir = os.path.join(self.web, "side")
        os.makedirs(side_dir)
        with zipfile.ZipFile(os.path.join(side_dir, "hud.jar"), "w") as z:
            z.writestr("META-INF/neoforge.mods.toml",
                       '[[mods]]\nmodId="hud"\nversion="1"\n'
                       '[[dependencies.hud]]\nmodId="neoforge"\ntype="required"\nversionRange="[21.1.268,)"\nside="CLIENT"\n')
        self.assertIsNone(mc.loader_upgrade_needed(side_dir, "neoforge", "21.1.267", side="SERVER"))
        self.assertEqual(mc.loader_upgrade_needed(side_dir, "neoforge", "21.1.267", side="CLIENT"), ("hud", "[21.1.268,)"))

        # Fabric loader check
        fab_dir = os.path.join(self.web, "fab")
        os.makedirs(fab_dir)
        with zipfile.ZipFile(os.path.join(fab_dir, "iris.jar"), "w") as z:
            z.writestr("fabric.mod.json", json.dumps({"id": "iris", "version": "1.8", "depends": {"fabricloader": ">=0.16.0"}}))
        self.assertEqual(mc.loader_upgrade_needed(fab_dir, "fabric", "0.15.11"), ("iris", ">=0.16.0"))
        self.assertIsNone(mc.loader_upgrade_needed(fab_dir, "fabric", "0.16.10"))


if __name__ == "__main__":
    unittest.main()
