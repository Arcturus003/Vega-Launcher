import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import net  # noqa: E402
import mod_manager as mm  # noqa: E402
from mod_manager import CompatibilityPolicy, ContentCatalog, find_existing_mod_files  # noqa: E402


def _write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class _Response:
    def __init__(self, body=b"jar", length=None, url="https://cdn/x.jar", fail=False):
        self.body, self.url, self.fail = body, url, fail
        self.headers = {} if length is None else {"Content-Length": str(length)}

    def raise_for_status(self):
        if self.fail:
            raise OSError("HTTP 500")

    def iter_content(self, chunk_size=0):
        yield self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Transport:
    def __init__(self, filename="sodium-0.6.jar", download_ok=True):
        self.filename, self.download_ok, self.downloads = filename, download_ok, []

    def get_latest_version_file(self, project_id, game_version=None, loader=None):
        return {"url": "https://cdn/f", "filename": self.filename, "version_id": "v2"}

    def download_file(self, url, dest):
        self.downloads.append(dest)
        if self.download_ok:
            _write(dest, b"new")
        return self.download_ok


class _NoLoader:
    """Never touch the real .minecraft: a real loader install downloads and writes there."""
    def install(self, mc_version, loader_name, loader_version, mc_dir, **kw):
        return f"{loader_name}-{loader_version}"


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.mods = os.path.join(self.root, "mods")

    def tearDown(self):
        self.tmp.cleanup()


class DownloadTests(_Tmp):
    def test_short_body_is_not_saved(self):
        dest = os.path.join(self.root, "a.jar")
        _write(dest, b"old")
        with self.assertRaises(IOError):
            net.save_response(_Response(b"half", length=1000), dest)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"old")
        self.assertEqual(os.listdir(self.root), ["a.jar"])

    def test_cut_off_server_download_keeps_the_working_jar(self):
        from runtime_provisioner import RuntimeProvisioner
        jar = os.path.join(self.root, "server.jar")
        _write(jar, b"works")
        prov = RuntimeProvisioner(mc_dir=self.root)
        with mock.patch.object(net.requests, "get", return_value=_Response(b"half", length=1000), create=True):
            with self.assertRaises(IOError):
                prov.provision_server_runtime("Purpur", "1.21.1", jar)
        with open(jar, "rb") as f:
            self.assertEqual(f.read(), b"works")
        with mock.patch.object(net.requests, "get", return_value=_Response(b"newer", length=5), create=True):
            with self.assertRaises(Exception):
                prov.provision_server_runtime("Purpur", "1.21.1", jar, is_cancelled=lambda: True)
            prov.provision_server_runtime("Purpur", "1.21.1", jar)
        with open(jar, "rb") as f:
            self.assertEqual(f.read(), b"newer")
        self.assertEqual([n for n in os.listdir(self.root) if n.endswith(".part")], [])

    def test_full_body_replaces(self):
        dest = os.path.join(self.root, "a.jar")
        _write(dest, b"old")
        net.save_response(_Response(b"new!", length=4), dest)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"new!")

    def test_modrinth_download_reports_failure(self):
        with mock.patch.object(mm.ModrinthAPI, "_get", return_value=_Response(fail=True)):
            self.assertFalse(mm.ModrinthAPI.download_file("u", os.path.join(self.root, "a.jar")))
        self.assertEqual(os.listdir(self.root), [])


class InstallArtifactTests(_Tmp):
    policy = CompatibilityPolicy("mod", "1.21.1", "fabric")

    def test_server_filename_cannot_leave_the_folder(self):
        t = _Transport(filename="..\\..\\evil.jar")
        res = ContentCatalog(transport=t).install_artifact(self.root, self.policy, project_id="p")
        self.assertTrue(res.ok)
        self.assertEqual(t.downloads, [os.path.join(self.mods, "evil.jar")])
        self.assertFalse(ContentCatalog(transport=_Transport(filename="..")).install_artifact(
            self.root, self.policy, project_id="p").ok)

    def test_failed_update_keeps_the_old_mod(self):
        _write(os.path.join(self.mods, "sodium-0.5.jar"), b"old")
        res = ContentCatalog(transport=_Transport(download_ok=False)).install_artifact(
            self.root, self.policy, project_id="p", overwrite=True)
        self.assertFalse(res.ok)
        self.assertEqual(os.listdir(self.mods), ["sodium-0.5.jar"])

    def test_update_replaces_old_mod_after_download(self):
        _write(os.path.join(self.mods, "sodium-0.5.jar"), b"old")
        cat = ContentCatalog(transport=_Transport())
        self.assertTrue(cat.install_artifact(self.root, self.policy, project_id="p").already_exists)
        res = cat.install_artifact(self.root, self.policy, project_id="p", overwrite=True)
        self.assertTrue(res.ok)
        self.assertEqual(os.listdir(self.mods), ["sodium-0.6.jar"])

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_locked_old_mod_never_leaves_two_versions(self):
        old = os.path.join(self.mods, "sodium-0.5.jar")
        _write(old, b"old")
        cat = ContentCatalog(transport=_Transport())
        with open(old, "rb"):  # like the running game: no delete sharing
            res = cat.install_artifact(self.root, self.policy, project_id="p", overwrite=True)
            self.assertEqual((res.ok, res.conflicting_file), (False, "sodium-0.5.jar"))
            self.assertEqual(os.listdir(self.mods), ["sodium-0.5.jar"])

            def download(_url, dest):
                _write(dest, b"new")
                return True
            info = {"url": "u", "filename": "sodium-0.6.jar", "sha1": hashlib.sha1(b"new").hexdigest()}
            self.assertEqual(mm.apply_mod_updates(self.mods, {"sodium-0.5.jar": info}, download=download),
                             ([], ["sodium-0.5.jar"]))
            self.assertEqual(os.listdir(self.mods), ["sodium-0.5.jar"])

    def test_disabled_mod_counts_as_installed(self):
        _write(os.path.join(self.mods, "sodium-0.5.jar.disabled"), b"old")
        cat = ContentCatalog(transport=_Transport())
        self.assertTrue(cat.install_artifact(self.root, self.policy, project_id="p").already_exists)
        self.assertTrue(cat.install_artifact(self.root, self.policy, project_id="p", overwrite=True).ok)
        self.assertEqual(os.listdir(self.mods), ["sodium-0.6.jar"])

    def test_policy(self):
        self.assertEqual(CompatibilityPolicy("mod", loader="Quilt").effective_loaders, ("quilt", "fabric"))
        self.assertEqual(CompatibilityPolicy("shader", loader="fabric").effective_loaders, ())
        self.assertEqual(CompatibilityPolicy("shader").target_subdir, "shaderpacks")
        self.assertEqual(CompatibilityPolicy("plugin").target_subdir, "plugins")

    def test_find_existing_mod_files(self):
        for name in ("sodium-fabric-0.5.jar", "sodium-extra-0.5.jar", "notes.txt"):
            _write(os.path.join(self.mods, name))
        self.assertEqual(find_existing_mod_files(self.mods, "sodium-fabric-0.6.jar"), ["sodium-fabric-0.5.jar"])
        self.assertEqual(find_existing_mod_files(os.path.join(self.root, "none"), "a.jar"), [])

    def test_download_thread_always_answers(self):
        cat = mock.Mock()
        cat.install_artifact.side_effect = RuntimeError("disk full")
        t = mm.DownloadModThread(project_id="p", target_root=self.root, policy=self.policy, catalog=cat)
        got = []
        t.task_finished.connect(lambda ok, msg: got.append((ok, msg)))
        t.run()
        self.assertEqual(got, [(False, "disk full")])


class DependencyTests(_Tmp):
    """One mod brings what it needs, and what those need, into a game profile."""
    DEPS = {"main": ["lib", "off", "gone", "twin"], "lib": ["base", "main"]}

    class _Net(_Transport):
        def get_latest_version_file(self, pid, game_version=None, loader=None):
            if pid == "gone":
                return None
            deps = [{"project_id": d, "dependency_type": "required"} for d in DependencyTests.DEPS.get(pid, [])]
            return {"url": pid, "filename": f"{pid}-1.jar", "version_id": "v",
                    "dependencies": deps + [{"project_id": "extra", "dependency_type": "optional"}]}

        def get_project_details(self, pid):
            return {"title": pid.title()}

        def download_file(self, url, dest):
            with zipfile.ZipFile(dest, "w") as z:
                z.writestr("fabric.mod.json", json.dumps({"id": url}))
            return True

    def test_required_mods_come_along(self):
        mods = os.path.join(self.root, "mods")
        _write(os.path.join(mods, "off-1.jar.disabled"))
        self._Net().download_file("twin", os.path.join(mods, "[CF] other name.jar"))  # same mod, other site
        t = mm.DownloadModThread(project_id="main", target_root=self.root, catalog=ContentCatalog(transport=self._Net()),
                                 policy=CompatibilityPolicy("mod", "1.21.1", "fabric"), lang="en")
        got = []
        t.task_finished.connect(lambda ok, msg: got.append((ok, msg)))
        t.run()
        self.assertEqual(sorted(os.listdir(mods)), ["[CF] other name.jar", "base-1.jar", "lib-1.jar", "main-1.jar", "off-1.jar.disabled"])
        ok, msg = got[0]
        self.assertTrue(ok)
        self.assertIn("Also installed required: lib-1.jar, base-1.jar.", msg)
        self.assertIn("switched off: off-1.jar", msg)
        self.assertIn("Could not install required: Gone", msg)

    def test_curseforge_files_name_their_required_mods(self):
        from curseforge_api import CurseForgeAPI
        reply = mock.Mock()
        reply.json.return_value = {"data": [{"id": 5001, "fileName": "a.jar", "downloadUrl": "https://x/a.jar", "dependencies": [
            {"modId": 7, "relationType": 3}, {"modId": 8, "relationType": 2}]}]}
        with mock.patch.object(CurseForgeAPI, "_get", return_value=reply):
            deps = CurseForgeAPI.get_latest_version_file("1")["dependencies"]
        self.assertEqual([d["project_id"] for d in deps if d["dependency_type"] == "required"], ["7"])


class ModpackTests(_Tmp):
    def _pack(self, files, overrides=None):
        path = os.path.join(self.root, "pack.mrpack")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("modrinth.index.json", json.dumps(
                {"dependencies": {"minecraft": "1.21.1"}, "files": files}))
            for name, data in (overrides or {}).items():
                z.writestr("overrides/" + name, data)
            z.writestr("../escape.txt", "x")
        return path

    def _install(self, pack, is_update, get):
        prof = os.path.join(self.root, "profile")
        os.makedirs(prof, exist_ok=True)
        with mock.patch.object(mm.requests, "get", side_effect=get):
            return prof, ContentCatalog(transport=_Transport(), loader_installer=_NoLoader(), mc_dir=self.root).install_modpack(
                prof, pack, is_local=True, is_update=is_update)

    def test_offline_update_keeps_the_old_pack(self):
        prof = os.path.join(self.root, "profile")
        _write(os.path.join(prof, "mods", "old.jar"), b"old")
        pack = self._pack([{"path": "mods/a.jar", "downloads": ["https://x/a.jar"]}])
        prof, res = self._install(pack, True, lambda *a, **k: _Response(fail=True))
        self.assertFalse(res.ok)
        self.assertTrue(res.rolled_back)
        self.assertEqual(os.listdir(os.path.join(prof, "mods")), ["old.jar"])

    def test_update_missing_one_mod_keeps_the_old_pack(self):
        prof = os.path.join(self.root, "profile")
        _write(os.path.join(prof, "mods", "old.jar"), b"old")
        pack = self._pack([{"path": f"mods/{n}.jar", "downloads": [f"https://x/{n}.jar"]} for n in "ab"])
        prof, res = self._install(pack, True, lambda url, **k: _Response(fail=url.endswith("b.jar")))
        self.assertFalse(res.ok)
        self.assertIn("b.jar", res.message)
        self.assertEqual(os.listdir(os.path.join(prof, "mods")), ["old.jar"])

    def test_update_keeps_player_settings_and_undoes_replaced_files(self):
        prof = os.path.join(self.root, "profile")

        def read(name):
            with open(os.path.join(prof, name), "rb") as f:
                return f.read()

        for name in ("options.txt", "servers.dat", "kubejs/a.js"):
            _write(os.path.join(prof, name), b"mine")
        _write(os.path.join(prof, "mods", "old.jar"))
        pack = self._pack([{"path": "mods/a.jar", "downloads": ["https://x/a.jar"]}],
                          {"options.txt": "pack", "servers.dat": "pack", "kubejs/a.js": "pack", "kubejs/b.js": "pack",
                           "zz/last.txt": "pack"})
        real_copy = mm.shutil.copy2

        def full_disk(src, dst):
            if os.path.basename(dst) == "last.txt":
                raise OSError("disk full")
            return real_copy(src, dst)

        with mock.patch.object(mm.shutil, "copy2", side_effect=full_disk):
            _, res = self._install(pack, True, lambda *a, **k: _Response())
        self.assertFalse(res.ok)
        self.assertEqual(read("kubejs/a.js"), b"mine")
        self.assertFalse(os.path.exists(os.path.join(prof, "kubejs", "b.js")))
        self.assertEqual(os.listdir(os.path.join(prof, "mods")), ["old.jar"])

        _, res = self._install(pack, True, lambda *a, **k: _Response())
        self.assertTrue(res.ok, res.message)
        self.assertEqual([read(n) for n in ("options.txt", "servers.dat", "kubejs/a.js")], [b"mine", b"mine", b"pack"])

    def test_update_cut_short_by_a_crash_keeps_the_old_mods(self):
        prof = os.path.join(self.root, "profile")
        mods, bak = os.path.join(prof, "mods"), os.path.join(prof, "mods.old_bak")
        _write(os.path.join(mods, "good.jar"))
        mm.TransactionalRollback(prof).__enter__()  # the process dies here
        _write(os.path.join(mods, "half.jar"))
        pack = self._pack([{"path": "mods/a.jar", "downloads": ["https://x/a.jar"]}])
        self._install(pack, True, lambda *a, **k: _Response(fail=True))
        self.assertEqual(os.listdir(mods), ["good.jar"])
        self.assertFalse(os.path.exists(bak))

        # died while deleting the backup of a finished update: the new mods win
        _write(os.path.join(bak, "older.jar"))
        _write(bak + ".done", b"")
        mm.TransactionalRollback(prof).rollback()
        self.assertEqual(os.listdir(mods), ["good.jar"])
        self.assertEqual(os.listdir(prof), ["mods"])

    def test_mirrors_server_only_files_and_overrides(self):
        asked = []

        def get(url, **kw):
            asked.append(url)
            return _Response(fail=url.startswith("https://dead"))

        pack = self._pack([
            {"path": "mods/a.jar", "downloads": ["https://dead/a.jar", "https://mirror/a.jar"]},
            {"path": "mods/server.jar", "downloads": ["https://x/server.jar"], "env": {"client": "unsupported"}},
            {"path": "../../evil.jar", "downloads": ["https://x/evil.jar"]},
        ], overrides={"options.txt": "fov:90"})
        prof, res = self._install(pack, False, get)
        self.assertTrue(res.ok, res.message)
        self.assertEqual(res.version_id, "1.21.1")
        self.assertEqual(sorted(os.listdir(os.path.join(prof, "mods"))), ["a.jar"])
        self.assertTrue(os.path.isfile(os.path.join(prof, "options.txt")))
        self.assertNotIn("https://x/server.jar", asked)
        self.assertIn("evil.jar", res.message)  # reported, not written outside the profile
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil.jar")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "escape.txt")))


class PackContentTests(_Tmp):
    """CurseForge packs list shader/resource packs like mods; in mods/ they stop the game from loading."""

    def _zip(self, path, entries):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with zipfile.ZipFile(path, "w") as z:
            for name, data in entries.items():
                z.writestr(name, data)
        return path

    def test_content_kind(self):
        d = self.root
        self.assertEqual(mm.content_kind(self._zip(f"{d}/a.jar", {"META-INF/mods.toml": "x"})), "mod")
        self.assertEqual(mm.content_kind(self._zip(f"{d}/b.jar", {"shaders/final.fsh": "x"})), "shaderpack")
        self.assertEqual(mm.content_kind(self._zip(f"{d}/c.jar", {"pack.mcmeta": "{}"})), "resourcepack")
        self.assertEqual(mm.content_kind(self._zip(f"{d}/e.jar", {"fabric.mod.json": '{"environment":"client"}'})),
                         "client_mod")
        self.assertEqual(mm.content_kind(self._zip(f"{d}/f.jar", {"lib/L.class": "x"})), "mod")
        # jar-in-jar library container (Kotlin for Forge): no metadata, no classes, but required on servers
        self.assertEqual(mm.content_kind(self._zip(f"{d}/kff.jar", {"META-INF/MANIFEST.MF": "FMLModType: LIBRARY",
                                                                     "META-INF/jarjar/kotlin-stdlib.jar": "x"})), "mod")
        _write(f"{d}/g.jar", b"not a zip")
        self.assertEqual(mm.content_kind(f"{d}/g.jar"), "unknown")

    def test_curseforge_pack_routes_shader_and_resource_packs(self):
        bodies = {"1": {"META-INF/mods.toml": "x"}, "2": {"shaders/final.fsh": "x"}, "3": {"pack.mcmeta": "{}"}}
        blobs = {}
        for fid, entries in bodies.items():
            p = self._zip(f"{self.root}/blob{fid}.zip", entries)
            with open(p, "rb") as f:
                blobs[fid] = f.read()
        pack = os.path.join(self.root, "cf.zip")
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("manifest.json", json.dumps({
                "minecraft": {"version": "1.21.1", "modLoaders": [{"id": "neoforge-21.1.77", "primary": True}]},
                "files": [{"projectID": 10 + int(f), "fileID": int(f)} for f in bodies]}))
        prof = os.path.join(self.root, "profile")
        os.makedirs(prof)

        def get(url, **kw):
            fid = url.rstrip("/").split("/")[-1]
            return _Response(body=blobs[fid], url=f"https://edge.forgecdn.net/files/{fid}/file{fid}.jar")

        with mock.patch.object(mm.requests, "get", side_effect=get), \
             mock.patch("mod_manager.CurseForgeAPI.get_file_download_url", side_effect=lambda p, f: f"https://cf/{f}"):
            res = ContentCatalog(transport=_Transport(), loader_installer=_NoLoader(),
                                 mc_dir=self.root).install_modpack(prof, pack, is_local=True)
        self.assertTrue(res.ok, res.message)
        self.assertEqual(os.listdir(os.path.join(prof, "mods")), ["file1.jar"])
        self.assertEqual(os.listdir(os.path.join(prof, "shaderpacks")), ["file2.zip"])
        self.assertEqual(os.listdir(os.path.join(prof, "resourcepacks")), ["file3.zip"])

    def test_relocate_repairs_an_old_profile(self):
        prof = os.path.join(self.root, "profile")
        self._zip(f"{prof}/mods/create.jar", {"META-INF/mods.toml": "x"})
        self._zip(f"{prof}/mods/385587-8884656.jar", {"shaders/final.fsh": "x"})
        self._zip(f"{prof}/mods/537890-6724067.jar", {"pack.mcmeta": "{}"})
        moved = mm.relocate_misplaced_packs(prof)
        self.assertEqual(sorted(moved), ["385587-8884656.jar", "537890-6724067.jar"])
        self.assertEqual(os.listdir(f"{prof}/mods"), ["create.jar"])
        self.assertEqual(os.listdir(f"{prof}/shaderpacks"), ["385587-8884656.zip"])
        self.assertEqual(os.listdir(f"{prof}/resourcepacks"), ["537890-6724067.zip"])
        self.assertEqual(mm.relocate_misplaced_packs(prof), [])  # second run: nothing to do


if __name__ == "__main__":
    unittest.main()
