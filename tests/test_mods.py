import hashlib
import json
import os
import tempfile
import time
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

    def get_project_versions(self, project_id, game_version=None, loader=None):
        return [{"id": "v2", "files": [{"url": "https://cdn/f", "filename": self.filename}]}]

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

            new = b"PK\x05\x06" + b"\0" * 18  # an empty but valid jar

            def download(_url, dest):
                _write(dest, new)
                return True
            info = {"url": "u", "filename": "sodium-0.6.jar", "sha1": hashlib.sha1(new).hexdigest()}
            self.assertEqual(mm.apply_mod_updates(self.mods, {"sodium-0.5.jar": info}, download=download),
                             ([], ["sodium-0.5.jar"], {}))
            self.assertEqual(os.listdir(self.mods), ["sodium-0.5.jar"])

    def test_mod_switched_off_or_deleted_while_updating_stays_so(self):
        new = b"PK\x05\x06" + b"\0" * 18  # an empty but valid jar
        for n in "abc":
            _write(os.path.join(self.mods, f"{n}-1.jar"), new)

        def download(url, dest):
            _write(dest, new)
            if url == "c":  # the user acts while the last file downloads
                os.rename(os.path.join(self.mods, "a-1.jar"), os.path.join(self.mods, "a-1.jar.disabled"))
                os.remove(os.path.join(self.mods, "b-1.jar"))
            return True
        sha1 = hashlib.sha1(new).hexdigest()
        updates = {f"{n}-1.jar": {"url": n, "filename": f"{n}-2.jar", "sha1": sha1} for n in "abc"}
        self.assertEqual(mm.apply_mod_updates(self.mods, updates, download=download), (["a-1.jar", "c-1.jar"], [], {}))
        self.assertEqual(sorted(os.listdir(self.mods)), ["a-2.jar.disabled", "c-2.jar"])

    def test_a_mod_swap_cut_short_by_a_power_cut_gives_the_old_mod_back(self):
        for name in ("a-1.jar.vega-old", "a-1.jar.vega-update",                    # set aside, new one not in place yet
                     "b-1.jar.disabled.vega-old", "b-1.jar.vega-update",
                     "c-1.jar.vega-old", "c-2.jar",                                # swapped: the old one must not come back
                     "d-1.jar", "d-1.jar.vega-update"):                            # not reached
            _write(os.path.join(self.mods, name))
        mm.recover_interrupted_mod_updates(self.mods)
        self.assertEqual(sorted(os.listdir(self.mods)), ["a-1.jar", "b-1.jar.disabled", "c-1.jar.vega-old", "c-2.jar", "d-1.jar"])
        mm.recover_interrupted_mod_updates(os.path.join(self.root, "none"))

    def test_updated_pack_mod_is_not_taken_for_the_players_own(self):
        new = b"PK\x05\x06" + b"\0" * 18  # an empty but valid jar
        for n in ("a-1.jar.disabled", "sodium-0.5.jar", "mine-1.jar"):
            _write(os.path.join(self.mods, n), new)
        mm._write_pack_files(self.root, {"mods/a-1.jar", "mods/sodium-0.5.jar"})

        def download(_url, dest):
            _write(dest, new)
            return True
        info = {"url": "u", "filename": "a-2.jar", "sha1": hashlib.sha1(new).hexdigest()}
        mm.apply_mod_updates(self.mods, {"a-1.jar": info}, download=download)
        ContentCatalog(transport=_Transport()).install_artifact(self.root, self.policy, project_id="p", overwrite=True)
        self.assertEqual(sorted(os.listdir(self.mods)), ["a-2.jar.disabled", "mine-1.jar", "sodium-0.6.jar"])
        self.assertEqual(mm.mods_not_from_pack(self.root), ["mine-1.jar"])

    def test_disabled_mod_counts_as_installed(self):
        _write(os.path.join(self.mods, "sodium-0.5.jar.disabled"), b"old")
        cat = ContentCatalog(transport=_Transport())
        self.assertTrue(cat.install_artifact(self.root, self.policy, project_id="p").already_exists)
        self.assertTrue(cat.install_artifact(self.root, self.policy, project_id="p", overwrite=True).ok)
        self.assertEqual(os.listdir(self.mods), ["sodium-0.6.jar"])

    def test_same_mod_under_another_file_name_is_not_doubled(self):
        def jar(path, mod_id):
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("fabric.mod.json", json.dumps({"id": mod_id, "provides": ["alias"]}))
            return True
        os.makedirs(self.mods)
        old, new = "sodium-fabric-mc1.21-0.5.11.jar", "sodium-fabric-0.6.0+mc1.21.1.jar"
        jar(os.path.join(self.mods, old), "sodium")
        jar(os.path.join(self.mods, "other.jar"), "other")  # shares only an alias: stays
        t = _Transport(filename=new)
        t.download_file = lambda _url, dest: jar(dest, "sodium")
        cat = ContentCatalog(transport=t)
        res = cat.install_artifact(self.root, self.policy, project_id="p")
        self.assertEqual((res.already_exists, res.conflicting_file), (True, old))
        self.assertEqual(sorted(os.listdir(self.mods)), ["other.jar", old])
        self.assertTrue(cat.install_artifact(self.root, self.policy, project_id="p", overwrite=True).ok)
        self.assertEqual(sorted(os.listdir(self.mods)), ["other.jar", new])

    def test_curseforge_packs_are_checked_on_curseforge(self):
        cf, mr = _Transport(), _Transport()
        cf.get_project_versions = lambda *a, **k: [{"id": "cf-new", "files": [{"url": "u", "filename": "p.zip"}]}]
        pack = {"version_id": "old", "loader": "fabric", "game_version": "1.21.1"}
        with mock.patch.object(mm.DEFAULT_CURSEFORGE_CATALOG, "transport", cf):
            found = ContentCatalog(transport=mr).check_updates(
                {"a": {**pack, "project_id": "925200"}, "b": {**pack, "project_id": "1KVo5zza"}})
        self.assertEqual([(pid, art.version_id) for pid, art in found], [("a", "cf-new"), ("b", "v2")])

    def test_packs_prefer_a_release_over_a_newer_alpha(self):
        def versions(*types):
            return [{"id": f"{kind}{i}", "version_type": kind, "files": [{"url": "u"}]} for i, kind in enumerate(types)]

        for kinds, current, want in ((("alpha", "beta", "release", "release"), None, "release2"),
                                     (("alpha", "beta", "release"), "alpha0", "alpha0"),    # already ahead: not sent back
                                     (("alpha", "release", "beta"), "beta2", "release1"),
                                     (("beta", "alpha"), None, "beta0"),
                                     (("beta", "alpha"), "alpha1", "beta0")):
            t = _Transport()
            t.get_project_versions = lambda *a, _v=versions(*kinds), **k: _v
            art = ContentCatalog(transport=t).resolve_artifact("p", CompatibilityPolicy("modpack_update", "1.21.1", "fabric"),
                                                               current_version_id=current)
            self.assertEqual(art.version_id, want, (kinds, current))
        t.get_project_versions = lambda *a, **k: []
        self.assertIsNone(ContentCatalog(transport=t).resolve_artifact("p", CompatibilityPolicy("modpack")))

    def test_curseforge_offline_is_not_an_empty_result(self):
        from curseforge_api import CurseForgeAPI
        with mock.patch.object(CurseForgeAPI, "_get", side_effect=OSError("offline")):
            self.assertIsNone(CurseForgeAPI.search_projects("x", "modpack"))
            t = mm.ProjectDetailsThread("7", catalog=ContentCatalog(transport=CurseForgeAPI))
            failed = []
            t.load_failed.connect(failed.append)
            t.run()
        self.assertEqual(failed, ["7"])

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

    def test_curseforge_key_goes_only_to_its_file_servers(self):
        import curseforge_api
        with mock.patch.object(curseforge_api, "API_KEY", "k"):
            for url, sent in (("https://edge.forgecdn.net/files/1/2/a.jar", True), ("https://mediafilez.forgecdn.net/a.jar", True),
                              ("http://edge.forgecdn.net/a.jar", False), ("https://evilforgecdn.net/a.jar", False),
                              ("https://edge.forgecdn.net.evil.com/a.jar", False), ("https://cdn.modrinth.com/a.jar", False)):
                self.assertEqual("x-api-key" in curseforge_api.cdn_key_headers(url), sent, url)
            with mock.patch.object(curseforge_api.requests, "get", side_effect=OSError, create=True) as get:
                curseforge_api.CurseForgeAPI.download_file("https://edge.forgecdn.net/a.jar", "x")
            self.assertEqual(get.call_args.kwargs["headers"]["x-api-key"], "k")
        with mock.patch.object(curseforge_api, "API_KEY", ""):
            self.assertEqual(curseforge_api.cdn_key_headers("https://edge.forgecdn.net/a.jar"), {})

    def test_file_the_author_keeps_on_curseforge_is_not_downloaded(self):
        from curseforge_api import CurseForgeAPI
        reply = mock.Mock()
        reply.json.return_value = {"data": [{"id": 4567890, "fileName": "a.jar", "downloadUrl": None}]}
        catalog = ContentCatalog(transport=CurseForgeAPI)
        with mock.patch.object(CurseForgeAPI, "_get", return_value=reply), \
                mock.patch.object(CurseForgeAPI, "download_file") as download:
            res = catalog.install_artifact(self.root, CompatibilityPolicy("mod", "1.20.1", "forge"), project_id="1", lang="en")
            self.assertIn("CurseForge page", res.message)
            t = mm.DownloadModpackThread(self.root, project_id="1", policy=CompatibilityPolicy("modpack"), catalog=catalog, lang="en")
            got = []
            t.task_finished.connect(lambda ok, msg, _v: got.append((ok, msg)))
            t.run()
        self.assertFalse(res.ok)
        self.assertFalse(got[0][0])
        self.assertIn("CurseForge page", got[0][1])
        download.assert_not_called()

    def test_quilt_also_finds_fabric_mods_on_curseforge(self):
        from curseforge_api import CurseForgeAPI
        asked = []

        def reply(url, params, **_):
            asked.append(params)
            fabric = params.get("modLoaderType") == 4
            return mock.Mock(json=lambda: {"data": [{"id": 9, "fileName": "f.jar", "downloadUrl": "https://x/f.jar"}] if fabric else []})
        with mock.patch.object(CurseForgeAPI, "_get", side_effect=reply):
            found = CurseForgeAPI.get_latest_version_file("1", "1.20.1", ["quilt", "fabric"])
            self.assertEqual(found["filename"], "f.jar")
            self.assertEqual([p["modLoaderType"] for p in asked], [5, 4])
            CurseForgeAPI.search_projects("x", "mod", loader=["quilt", "fabric"])
            self.assertEqual(asked[-1]["modLoaderTypes"], "[5, 4]")


class LatestFileTests(unittest.TestCase):
    def test_update_check_prefers_releases_and_never_goes_back(self):
        def v(name, kind, day):
            return {"version_number": name, "version_type": kind, "date_published": f"2026-01-0{day}", "loaders": ["fabric"],
                    "game_versions": ["1.21.1"], "files": [{"url": "u", "filename": name, "hashes": {"sha1": name}}]}
        old, release, beta = v("1.0", "release", 1), v("1.1", "release", 2), v("1.2", "beta", 3)
        for current, newest_release, want in ((old, release, "1.1"), (release, release, None), (v("1.2-a", "alpha", 3), release, None),
                                              (v("1.1-b", "beta", 1), release, "1.1"), (v("0.9", "beta", 1), None, "1.2")):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(mm, "_sha1_file", return_value=current["version_number"]):
                open(os.path.join(d, "m.jar"), "w").close()
                h = current["version_number"]
                api = mock.Mock()
                api.check_version_updates.side_effect = lambda hashes, version_types=None, **_: (
                    {h: beta} if not version_types else {h: newest_release} if newest_release else {})
                api.get_versions_by_hashes.return_value = {h: current}
                got = mm.find_mod_update_files(d, ["m.jar"], "fabric", "1.21.1", api=api)
            self.assertEqual(got.get("m.jar", {}).get("version"), want, h)

    def test_release_wins_over_a_newer_beta(self):
        def v(vid, kind):
            return {"id": vid, "version_type": kind, "files": [{"filename": vid, "url": "u"}]}
        for api in (mm.ModrinthAPI, mm.CurseForgeAPI):
            for versions, want in (([v("b", "beta"), v("r", "release")], "r"), ([v("b", "beta")], "b")):
                with mock.patch.object(api, "get_project_versions", return_value=versions):
                    self.assertEqual(api.get_latest_version_file("p")["version_id"], want)
            with mock.patch.object(api, "get_project_versions", return_value=None):
                self.assertIsNone(api.get_latest_version_file("p"))


_real_get_files = mm.CurseForgeAPI.get_files  # ModpackTests.setUp patches it


class ModpackTests(_Tmp):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(mm, "_RETRY_WAITS", (0, 0)),
                      mock.patch.object(mm.CurseForgeAPI, "get_files", return_value={})):  # no network
            patch.start()
            self.addCleanup(patch.stop)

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

    def test_update_keeps_played_worlds_and_drops_old_scripts(self):
        prof = os.path.join(self.root, "profile")
        _write(os.path.join(prof, "saves", "Dunya", "level.dat"), b"played")
        _write(os.path.join(prof, "kubejs", "server_scripts", "old.js"))
        pack = self._pack([], {"saves/dunya/level.dat": "pack", "saves/dunya/extra.dat": "pack", "saves/Yeni/level.dat": "pack",
                               "kubejs/server_scripts/new.js": "x"})
        _, res = self._install(pack, True, lambda *a, **k: _Response())
        self.assertTrue(res.ok, res.message)
        with open(os.path.join(prof, "saves", "Dunya", "level.dat"), "rb") as f:
            self.assertEqual(f.read(), b"played")
        self.assertEqual(os.listdir(os.path.join(prof, "saves", "Dunya")), ["level.dat"])
        self.assertTrue(os.path.exists(os.path.join(prof, "saves", "Yeni", "level.dat")))
        self.assertEqual(os.listdir(os.path.join(prof, "kubejs", "server_scripts")), ["new.js"])

    def test_update_drops_scripts_the_new_version_removed(self):
        prof = os.path.join(self.root, "profile")
        _write(os.path.join(prof, "scripts", "old.zs"))
        _write(os.path.join(prof, "defaultconfigs", "old.toml"))
        _, res = self._install(self._pack([], {"scripts/new.zs": "x"}), True, None)
        self.assertTrue(res.ok, res.message)
        self.assertEqual(os.listdir(os.path.join(prof, "scripts")), ["new.zs"])
        self.assertFalse(os.path.exists(os.path.join(prof, "defaultconfigs")))

    def test_failed_download_waits_before_it_is_tried_again(self):
        tries = []

        def get(url, **kw):
            tries.append(time.monotonic())
            return _Response(fail=len(tries) < 2)

        with mock.patch.object(mm, "_RETRY_WAITS", (0.3, 0.3)):
            _, res = self._install(self._pack([{"path": "mods/a.jar", "downloads": ["https://x/a.jar"]}]), False, get)
        self.assertEqual((res.ok, res.failed_files, len(tries)), (True, (), 2))
        self.assertGreaterEqual(tries[1] - tries[0], 0.25)

    def test_pack_archive_is_tried_again(self):
        with open(self._pack([]), "rb") as f:
            body, tries = f.read(), []

        def get(url, **kw):
            tries.append(url)
            return _Response(body, length=len(body) + (len(tries) == 2), fail=len(tries) == 1)  # error, cut off, whole

        with mock.patch.object(mm.requests, "get", side_effect=get):
            res = ContentCatalog(transport=_Transport(), loader_installer=_NoLoader(), mc_dir=self.root).install_modpack(
                os.path.join(self.root, "p"), "https://x/pack.mrpack")
        self.assertEqual((res.ok, len(tries)), (True, 3), res.message)

    def test_zip_that_is_not_a_pack_is_refused(self):
        pack = os.path.join(self.root, "x.zip")
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("config/some/manifest.json", '{"a": 1}')
            z.writestr("config/other/manifest.json", "[]")
        self.assertFalse(self._install(pack, False, None)[1].ok)
        with zipfile.ZipFile(pack, "a") as z:  # the real one is found next to them, also when saved with a BOM
            z.writestr("pack/manifest.json", b"\xef\xbb\xbf" + json.dumps({"minecraft": {"version": "1.21.1"}}).encode())
        self.assertEqual(self._install(pack, False, None)[1].version_id, "1.21.1")

    def test_update_drops_the_old_versions_resource_packs_only(self):
        prof = os.path.join(self.root, "profile")

        def install(n, is_update=True, fail=""):
            files = [f"mods/m-{n}.jar", f"resourcepacks/rp-{n}.zip", f"shaderpacks/s-{n}.zip"]
            pack = self._pack([{"path": p, "downloads": ["https://x/" + p]} for p in files])
            return self._install(pack, is_update, lambda url, **k: _Response(fail=bool(fail) and fail in url))[1]

        def packs():
            return sorted(os.listdir(os.path.join(prof, "resourcepacks")) + os.listdir(os.path.join(prof, "shaderpacks")))

        self.assertTrue(install(1, is_update=False).ok)
        _write(os.path.join(prof, "resourcepacks", "mine", "pack.mcmeta"), b"mine")
        _write(os.path.join(prof, "shaderpacks", "mine.zip"), b"mine")
        before = packs()
        self.assertFalse(install(2, fail="m-2").ok)
        self.assertEqual(packs(), before)  # an undone update leaves nothing behind

        _write(os.path.join(prof, "options.txt"), b'fov:0.5\nresourcePacks:["vanilla","file/rp-1.zip"]\n')
        self.assertTrue(install(2).ok)
        self.assertEqual(packs(), ["mine", "mine.zip", "rp-1.zip", "rp-2.zip", "s-2.zip"])  # rp-1 is still switched on
        with open(os.path.join(prof, "resourcepacks", "mine", "pack.mcmeta"), "rb") as f:
            self.assertEqual(f.read(), b"mine")
        os.remove(os.path.join(prof, "options.txt"))
        self.assertTrue(install(3).ok)
        self.assertEqual(packs(), ["mine", "mine.zip", "rp-3.zip", "s-3.zip"])
        self.assertFalse([n for n in os.listdir(prof) if ".old_bak" in n])

    def test_files_outside_the_pack_folders_are_undone_and_respect_the_player(self):
        prof = os.path.join(self.root, "profile")

        def read():
            out = []
            for name in ("options.txt", "global_packs/a.zip"):
                with open(os.path.join(prof, name), "rb") as f:
                    out.append(f.read())
            return out

        for name in ("options.txt", "global_packs/a.zip", "mods/old.jar"):
            _write(os.path.join(prof, name), b"old")
        pack = self._pack([{"path": p, "downloads": ["https://x/" + p]}
                           for p in ("options.txt", "global_packs/a.zip", "mods/../new/b.txt", "mods/a.jar")])
        self.assertFalse(self._install(pack, True, lambda url, **k: _Response(fail=url.endswith("a.jar")))[1].ok)
        self.assertEqual(read(), [b"old", b"old"])
        self.assertFalse(os.path.exists(os.path.join(prof, "new")))
        self.assertTrue(self._install(pack, True, lambda url, **k: _Response())[1].ok)
        self.assertEqual(read(), [b"old", b"jar"])  # options.txt is the player's
        self.assertTrue(os.path.exists(os.path.join(prof, "new", "b.txt")))

    def test_mods_the_player_added_are_told_apart(self):
        pack = self._pack([{"path": f"mods/{n}.jar", "downloads": ["https://x"]} for n in "ab"])
        prof, _ = self._install(pack, False, lambda url, **k: _Response())
        self.assertEqual(mm.mods_not_from_pack(prof), [])
        os.rename(os.path.join(prof, "mods", "a.jar"), os.path.join(prof, "mods", "a.jar.disabled"))
        _write(os.path.join(prof, "mods", "mine.jar"))
        self.assertEqual(mm.mods_not_from_pack(prof), ["mine.jar"])
        os.remove(os.path.join(prof, mm.PACK_FILES_LIST))
        self.assertIsNone(mm.mods_not_from_pack(prof))

    def test_curseforge_file_with_the_wrong_content_is_refused(self):
        pack = os.path.join(self.root, "cf.zip")
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("manifest.json", json.dumps({"minecraft": {"version": "1.21.1"}, "files": [
                {"projectID": 1, "fileID": 1}, {"projectID": 2, "fileID": 2}]}))
        known = {f: {"url": f"https://cf/{f}.jar", "sha1": hashlib.sha1(b"jar").hexdigest()} for f in "12"}
        with mock.patch.object(mm.CurseForgeAPI, "get_files", return_value=known), \
                mock.patch.object(mm.CurseForgeAPI, "get_file_download_url", side_effect=AssertionError("asked per file")), \
                mock.patch.object(mm.CurseForgeAPI, "get_project_label", return_value="Two"):
            prof, res = self._install(pack, False, lambda url, **k: _Response(b"<html>" if "2" in url else b"jar", url=url))
        self.assertEqual(res.failed_files, ("Two",))
        self.assertEqual(os.listdir(os.path.join(prof, "mods")), ["1.jar"])

    def test_curseforge_files_are_asked_in_one_request(self):
        reply = mock.Mock()
        reply.json.return_value = {"data": [{"id": 5, "downloadUrl": None, "hashes": [
            {"algo": 2, "value": "md5"}, {"algo": 1, "value": "sha"}]}]}
        session = mock.Mock(post=mock.Mock(return_value=reply))
        with mock.patch.object(mm.CurseForgeAPI, "get_session", return_value=session):
            self.assertEqual(_real_get_files([5, None]), {"5": {"url": None, "sha1": "sha"}})
            session.post.side_effect = OSError("offline")
            self.assertEqual(_real_get_files([5]), {})

    def test_curseforge_search_puts_the_typed_name_first(self):
        reply = mock.Mock()
        reply.json.return_value = {"data": [{"id": i, "name": n} for i, n in enumerate(("Big Pack", "ATM 10", "ATM 9"))]}
        with mock.patch.object(mm.CurseForgeAPI, "_get", return_value=reply):
            def names(**kw):
                return [h["title"] for h in mm.CurseForgeAPI.search_projects("atm 9", "modpack", **kw)]
            self.assertEqual(names(), ["ATM 9", "Big Pack", "ATM 10"])
            self.assertEqual(names(index="downloads"), ["Big Pack", "ATM 10", "ATM 9"])

    def test_update_keeps_shared_packs_of_a_profile_without_a_list(self):
        prof = os.path.join(self.root, "profile")
        _write(os.path.join(prof, "resourcepacks", "any.zip"))
        self.assertTrue(self._install(self._pack([]), True, None)[1].ok)
        self.assertEqual(os.listdir(os.path.join(prof, "resourcepacks")), ["any.zip"])

    def test_curseforge_file_names_are_decoded(self):
        pack = os.path.join(self.root, "cf.zip")
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("manifest.json", json.dumps({"minecraft": {"version": "1.21.1"}, "files": [
                {"projectID": 1, "fileID": i} for i in (1, 2, 3)]}))
        names = ("Stay%20True%20%2B1.zip", "..%2F..%2Fevil.jar", "what%3F.jar")
        with mock.patch("mod_manager.CurseForgeAPI.get_file_download_url", side_effect=lambda p, f: "https://cf/" + names[f - 1]):
            prof, res = self._install(pack, False, lambda url, **k: _Response(url=url))
        self.assertTrue(res.ok, res.message)
        self.assertEqual(sorted(os.listdir(os.path.join(prof, "mods"))), ["Stay True +1.zip", "evil.jar", "what_.jar"])

    def test_every_missing_file_is_reported(self):
        pack = self._pack([{"path": f"mods/{i}.jar", "downloads": [f"https://x/{i}.jar"]} for i in range(9)])
        _, res = self._install(pack, False, lambda url, **k: _Response(fail=not url.endswith("8.jar")))
        self.assertTrue(res.ok)
        self.assertEqual(res.failed_files, tuple(f"{i}.jar" for i in range(8)))

    def test_cancel_reaches_the_engine_install(self):
        cancelled = []

        class Backend:
            def install_client_runtime(self, spec, mc_dir=None, on_progress=None, is_cancelled=None, lang="tr"):
                self.lang = lang
                cancelled.append(True)
                if is_cancelled():
                    raise RuntimeError("stopped")

        backend, prof = Backend(), os.path.join(self.root, "p")
        pack = os.path.join(self.root, "a.mrpack")
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("modrinth.index.json", json.dumps({"dependencies": {"minecraft": "1.21.1", "forge": "1"}}))
        with mock.patch("runtime_provisioner.RuntimeProvisioner", return_value=backend):
            res = ContentCatalog(transport=_Transport(), mc_dir=self.root).install_modpack(
                prof, pack, is_local=True, is_cancelled=lambda: bool(cancelled), lang="en")
        self.assertEqual((res.ok, res.message, backend.lang), (False, "Modpack installation cancelled.", "en"))

    def test_offline_is_not_reported_as_no_compatible_version(self):
        for api in (mm.ModrinthAPI, mm.CurseForgeAPI):
            got = []
            th = mm.DownloadModpackThread(self.root, project_id="1", policy=CompatibilityPolicy("modpack"),
                                          catalog=ContentCatalog(transport=api), lang="en")
            th.task_finished.connect(lambda *a: got.append(a))
            with mock.patch.object(api, "_get", side_effect=OSError("offline")):
                th.run()
            self.assertIn("internet connection", got[0][1])

    def test_curseforge_manifest_names_its_folder_and_engine(self):
        def install(named):
            pack, prof = os.path.join(self.root, "c.zip"), tempfile.mkdtemp(dir=self.root)
            with zipfile.ZipFile(pack, "w") as z:
                z.writestr("manifest.json", json.dumps({"overrides": named, "minecraft": {"version": "1.20.1", "modLoaders": [
                    {"id": "fabric-1"}, {"id": "forge-47.2.0", "primary": True}]}}))
                z.writestr("custom/a.txt", "x")
                z.writestr("overrides/b.txt", "x")
            res = ContentCatalog(transport=_Transport(), loader_installer=_NoLoader(), mc_dir=self.root).install_modpack(
                prof, pack, is_local=True)
            self.assertEqual(res.version_id, "forge-47.2.0")
            return os.listdir(prof)
        self.assertEqual(install("custom"), ["a.txt"])
        for unsafe in ("..", "../..", "", None):
            self.assertEqual(install(unsafe), ["b.txt"])

    def test_curseforge_search_goes_past_fifty(self):
        def get(url, params=None, **kw):
            n = params["index"]
            reply = mock.Mock()
            reply.json.return_value = {"data": [{"id": i} for i in range(n, n + params["pageSize"])]}
            return reply
        with mock.patch.object(mm.CurseForgeAPI, "_get", side_effect=get):
            hits = mm.CurseForgeAPI.search_projects("", "modpack", limit=72)
            last = mm.CurseForgeAPI.search_projects("", "modpack", limit=24, offset=9984)
        self.assertEqual([h["id"] for h in hits], [str(i) for i in range(72)])
        self.assertEqual((last[0]["id"], len(last)), ("9984", 16))  # the API refuses to go past 10000

    def test_every_loader_is_read_from_both_pack_formats(self):
        for name, key in (("fabric", "fabric-loader"), ("quilt", "quilt-loader"), ("neoforge", "neoforge"), ("forge", "forge"), ("", "")):
            mr, cf = os.path.join(self.root, "a.mrpack"), os.path.join(self.root, "b.zip")
            with zipfile.ZipFile(mr, "w") as z:
                z.writestr("modrinth.index.json", json.dumps({"dependencies": {"minecraft": "1.21.1", **({key: "9.1"} if key else {})}}))
            with zipfile.ZipFile(cf, "w") as z:
                z.writestr("manifest.json", json.dumps({"minecraft": {
                    "version": "1.21.1", "modLoaders": [{"id": f"{name}-9.1"}] if name else []}}))
            for pack in (mr, cf):
                self.assertEqual(self._install(pack, False, None)[1].version_id, f"{name}-9.1" if name else "1.21.1")

    def test_missing_curseforge_mod_is_named(self):
        pack = os.path.join(self.root, "cf.zip")
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("manifest.json", json.dumps({"minecraft": {"version": "1.21.1"}, "files": [
                {"projectID": 1, "fileID": 1}, {"projectID": 2, "fileID": 2}]}))
        reply = mock.Mock()
        reply.json.return_value = {"data": {"name": "Gizli Mod", "links": {"websiteUrl": "https://cf/gizli"}}}
        with mock.patch("mod_manager.CurseForgeAPI.get_file_download_url", side_effect=lambda p, f: f"https://cf/{f}.jar"), \
                mock.patch("mod_manager.CurseForgeAPI._get", return_value=reply):
            _, res = self._install(pack, False, lambda url, **k: _Response(fail=url.endswith("2.jar"), url=url))
        self.assertTrue(res.ok)
        self.assertIn("Gizli Mod (https://cf/gizli)", res.message)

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
            {"path": "mods/nobody.jar", "downloads": ["https://x/nobody.jar"],
             "env": {"client": "unsupported", "server": "unsupported"}},
            {"path": "../../evil2.jar", "downloads": ["https://x/evil2.jar"], "env": {"client": "unsupported"}},
            {"path": "../../evil.jar", "downloads": ["https://x/evil.jar"]},
        ], overrides={"options.txt": "fov:90"})
        prof, res = self._install(pack, False, get)
        self.assertTrue(res.ok, res.message)
        self.assertEqual(res.version_id, "1.21.1")
        self.assertEqual(sorted(os.listdir(os.path.join(prof, "mods"))), ["a.jar"])
        self.assertTrue(os.path.isfile(os.path.join(prof, "options.txt")))
        self.assertTrue(os.path.isfile(os.path.join(prof, mm.SERVER_ONLY_DIR, "mods", "server.jar")))  # waits for a server
        self.assertNotIn("https://x/nobody.jar", asked)
        self.assertIn("evil2.jar", res.message)
        self.assertIn("evil.jar", res.message)  # reported, not written outside the profile
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil.jar")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "escape.txt")))


    def test_server_only_files_follow_the_pack_version(self):
        def pack(name):
            path = self._pack([{"path": "mods/a.jar", "downloads": ["https://x/a.jar"]},
                               {"path": f"mods/{name}.jar", "downloads": [f"https://x/{name}.jar"], "env": {"client": "unsupported"}}])
            with zipfile.ZipFile(path, "a") as z:
                z.writestr(f"server-overrides/config/{name}.toml", "x")
            return path

        def kept():
            return sorted(f for _d, _s, files in os.walk(os.path.join(self.root, "profile", mm.SERVER_ONLY_DIR)) for f in files)

        self.assertTrue(self._install(pack("old"), False, lambda *a, **k: _Response())[1].ok)
        self.assertEqual(kept(), ["old.jar", "old.toml"])
        res = self._install(pack("new"), True, lambda url, **k: _Response(fail="new" in url))[1]
        self.assertFalse(res.ok)  # undone as a whole
        self.assertEqual(kept(), ["old.jar", "old.toml"])
        self.assertTrue(self._install(pack("new"), True, lambda *a, **k: _Response())[1].ok)
        self.assertEqual(kept(), ["new.jar", "new.toml"])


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
             mock.patch.object(mm.CurseForgeAPI, "get_files", return_value={}), \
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

    def test_truncated_curseforge_download_without_hash_is_rejected(self):
        pack = os.path.join(self.root, "cf_trunc.zip")
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("manifest.json", json.dumps({
                "minecraft": {"version": "1.21.1"},
                "files": [{"projectID": 10, "fileID": 1}],
            }))
        prof = os.path.join(self.root, "prof_trunc")
        os.makedirs(prof)
        with mock.patch.object(mm.requests, "get", side_effect=lambda url, **k: _Response(b"part", length=100, url="https://cf/a.jar")), \
             mock.patch.object(mm.CurseForgeAPI, "get_files", return_value={}), \
             mock.patch("mod_manager.CurseForgeAPI.get_file_download_url", return_value="https://cf/a.jar"), \
             mock.patch.object(mm.CurseForgeAPI, "get_project_label", return_value="BrokenMod"):
            res = ContentCatalog(transport=_Transport(), loader_installer=_NoLoader(),
                                 mc_dir=self.root).install_modpack(prof, pack, is_local=True)
        self.assertFalse(res.ok)
        self.assertFalse(os.path.exists(os.path.join(prof, "mods", "a.jar")))

    def test_curseforge_api_key_is_not_hardcoded_and_loads_from_env(self):
        import curseforge_api
        self.assertFalse(hasattr(curseforge_api, "_DEFAULT_CF_KEY"))
        with mock.patch.dict(os.environ, {"CURSEFORGE_API_KEY": "test-env-key"}):
            self.assertEqual(curseforge_api._load_api_key(), "test-env-key")

    def test_mod_update_apply_thread_respects_custom_mc_dir(self):
        from installed_mods import ModUpdateApplyThread
        custom_mc = os.path.join(self.root, "custom_mc")
        mods_dir = os.path.join(self.root, "mods")
        os.makedirs(mods_dir, exist_ok=True)
        th = ModUpdateApplyThread(mods_dir, {}, "neoforge", "1.21.1", mc_dir=custom_mc)
        seen = []
        with mock.patch("runtime_provisioner.RuntimeProvisioner") as prov_cls, \
             mock.patch("mod_manager.apply_mod_updates", return_value=([], [], {})):
            prov_cls.side_effect = lambda **kw: (seen.append(kw.get("mc_dir")), mock.Mock(find_installed_loader_version=mock.Mock(return_value="neoforge-21.1.268")))[1]
            th.run()
        self.assertEqual(seen, [custom_mc])


if __name__ == "__main__":
    unittest.main()
