import hashlib
import os
import tempfile
import unittest
from unittest import mock

from mod_manager import ModrinthAPI, apply_mod_updates, find_mod_update_files, find_mod_updates


def sha1_of(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


class FakeApi:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def check_version_updates(self, file_hashes, loaders=None, game_versions=None, algorithm="sha1"):
        self.calls.append({"hashes": file_hashes, "loaders": loaders, "game_versions": game_versions, "algorithm": algorithm})
        return self.result


class TestFindModUpdates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        for name, data in (("a.jar", b"aaa"), ("b.jar", b"bbb")):
            with open(os.path.join(self.d, name), "wb") as f:
                f.write(data)

    def tearDown(self):
        self.tmp.cleanup()

    def test_reports_changed_primary_sha1(self):
        a, b = sha1_of(os.path.join(self.d, "a.jar")), sha1_of(os.path.join(self.d, "b.jar"))
        api = FakeApi({
            a: {"version_number": "2.0", "game_versions": ["1.21.1"], "loaders": ["neoforge"],
                "files": [{"primary": True, "hashes": {"sha1": "zzz"}}]},
            b: {"version_number": "1.0", "game_versions": ["1.21.1"], "loaders": ["neoforge"],
                "files": [{"primary": True, "hashes": {"sha1": b}}]},
        })
        self.assertEqual(find_mod_updates(self.d, ["a.jar", "b.jar"], "neoforge", "1.21.1", api=api), {"a.jar": "2.0"})
        self.assertEqual(api.calls[0]["loaders"], ["neoforge"])
        self.assertEqual(api.calls[0]["game_versions"], ["1.21.1"])
        self.assertEqual(api.calls[0]["algorithm"], "sha1")

    def test_disabled_file_keyed_without_suffix(self):
        os.rename(os.path.join(self.d, "a.jar"), os.path.join(self.d, "a.jar.disabled"))
        a = sha1_of(os.path.join(self.d, "a.jar.disabled"))
        api = FakeApi({a: {"version_number": "2.0", "game_versions": ["1.21.1"], "loaders": ["fabric"],
                           "files": [{"primary": True, "hashes": {"sha1": "zzz"}}]}})
        self.assertEqual(find_mod_updates(self.d, ["a.jar.disabled"], "fabric", "1.21.1", api=api), {"a.jar": "2.0"})

    def _one_update(self, **ver):
        a = sha1_of(os.path.join(self.d, "a.jar"))
        base = {"version_number": "2.0", "game_versions": ["1.20.1"], "loaders": ["forge"],
                "files": [{"primary": True, "hashes": {"sha1": "zzz"}}]}
        base.update(ver)
        return find_mod_updates(self.d, ["a.jar"], "forge", "1.20.1", api=FakeApi({a: base}))

    def test_wrong_game_version_is_not_an_update(self):
        self.assertEqual(self._one_update(game_versions=["1.21.1"]), {})

    def test_wrong_loader_is_not_an_update(self):
        self.assertEqual(self._one_update(loaders=["fabric"]), {})

    def test_badge_text_drops_mc_version_and_loader(self):
        cases = {
            "1.5.5+1.20.4-forge": "1.5.5",
            "build.58+mc1.20": "build.58",
            "1.20-2.16.39-forge": "2.16.39",
            "2.5.2-1.20+Forge": "2.5.2",
            "2001.6.5-build.26+forge": "2001.6.5-build.26",
            "v1.6.6": "v1.6.6",
            "1.20.1": "1.20.1",  # nothing left after stripping: keep the original
        }
        for raw, shown in cases.items():
            with self.subTest(raw=raw):
                got = self._one_update(version_number=raw, game_versions=["1.20", "1.20.1", "1.20.4"])
                self.assertEqual(got, {"a.jar": shown})

    def test_badge_drops_short_mc_prefix_of_tagged_version(self):
        self.assertEqual(self._one_update(version_number="1.20-2.16.39"), {"a.jar": "2.16.39"})

    def test_quilt_also_queries_fabric(self):
        api = FakeApi({})
        find_mod_updates(self.d, ["a.jar"], "quilt", "1.21.1", api=api)
        self.assertEqual(api.calls[0]["loaders"], ["quilt", "fabric"])

    def test_vanilla_skips_network(self):
        api = FakeApi({})
        self.assertEqual(find_mod_updates(self.d, ["a.jar"], "vanilla", "1.21.1", api=api), {})
        self.assertEqual(api.calls, [])

    def test_check_version_updates_posts_update_endpoint(self):
        resp = mock.Mock()
        resp.json.return_value = {"h": {}}
        with mock.patch.object(ModrinthAPI, "_post", return_value=resp) as post:
            self.assertEqual(ModrinthAPI.check_version_updates(["h"], loaders=["fabric"], game_versions=["1.21.1"]), {"h": {}})
        url = post.call_args.args[0]
        self.assertTrue(url.endswith("/version_files/update"))
        self.assertEqual(post.call_args.kwargs["json"],
                         {"hashes": ["h"], "algorithm": "sha1", "loaders": ["fabric"], "game_versions": ["1.21.1"]})
        resp.raise_for_status.assert_called_once()


class TestApplyModUpdates(unittest.TestCase):
    NEW = b"new jar bytes"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        for name in ("a-1.0.jar", "b-1.0.jar.disabled"):
            with open(os.path.join(self.d, name), "wb") as f:
                f.write(b"old")

    def tearDown(self):
        self.tmp.cleanup()

    def info(self, filename, data=NEW):
        return {"version": "2.0", "url": "https://cdn.modrinth.com/x/" + filename, "filename": filename,
                "sha1": hashlib.sha1(data).hexdigest()}

    def fake_download(self, data=NEW, ok=True):
        def dl(url, dest):
            if ok:
                with open(dest, "wb") as f:
                    f.write(data)
            return ok
        return dl

    def test_details_carry_url_filename_and_sha1(self):
        a = sha1_of(os.path.join(self.d, "a-1.0.jar"))
        api = FakeApi({a: {"version_number": "2.0", "game_versions": ["1.21.1"], "loaders": ["fabric"],
                           "files": [{"primary": True, "url": "https://cdn/a-2.0.jar", "filename": "a-2.0.jar",
                                      "hashes": {"sha1": "zzz"}}]}})
        self.assertEqual(find_mod_update_files(self.d, ["a-1.0.jar"], "fabric", "1.21.1", api=api),
                         {"a-1.0.jar": {"version": "2.0", "url": "https://cdn/a-2.0.jar", "filename": "a-2.0.jar", "sha1": "zzz"}})

    def test_replaces_old_jar_with_verified_new_one(self):
        ok, failed = apply_mod_updates(self.d, {"a-1.0.jar": self.info("a-2.0.jar")}, download=self.fake_download())
        self.assertEqual((ok, failed), (["a-1.0.jar"], []))
        self.assertEqual(sorted(os.listdir(self.d)), ["a-2.0.jar", "b-1.0.jar.disabled"])

    def test_disabled_mod_stays_disabled(self):
        apply_mod_updates(self.d, {"b-1.0.jar": self.info("b-2.0.jar")}, download=self.fake_download())
        self.assertEqual(sorted(os.listdir(self.d)), ["a-1.0.jar", "b-2.0.jar.disabled"])

    def test_hash_mismatch_keeps_old_file(self):
        ok, failed = apply_mod_updates(self.d, {"a-1.0.jar": self.info("a-2.0.jar")},
                                       download=self.fake_download(data=b"tampered"))
        self.assertEqual((ok, failed), ([], ["a-1.0.jar"]))
        self.assertEqual(sorted(os.listdir(self.d)), ["a-1.0.jar", "b-1.0.jar.disabled"])

    def test_failed_download_keeps_old_file(self):
        ok, failed = apply_mod_updates(self.d, {"a-1.0.jar": self.info("a-2.0.jar")}, download=self.fake_download(ok=False))
        self.assertEqual(failed, ["a-1.0.jar"])
        self.assertEqual(sorted(os.listdir(self.d)), ["a-1.0.jar", "b-1.0.jar.disabled"])

    def test_unsafe_filename_rejected(self):
        for bad in ("../evil.jar", "evil.exe", "sub/evil.jar"):
            with self.subTest(bad=bad):
                ok, failed = apply_mod_updates(self.d, {"a-1.0.jar": self.info(bad)}, download=self.fake_download())
                self.assertEqual(failed, ["a-1.0.jar"])
        self.assertEqual(sorted(os.listdir(self.d)), ["a-1.0.jar", "b-1.0.jar.disabled"])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.d), "evil.jar")))

    def test_progress_and_cancel(self):
        seen = []
        ok, failed = apply_mod_updates(self.d, {"a-1.0.jar": self.info("a-2.0.jar"), "b-1.0.jar": self.info("b-2.0.jar")},
                                       download=self.fake_download(), on_progress=lambda i, n: seen.append((i, n)),
                                       is_cancelled=lambda: len(seen) >= 1)
        self.assertEqual(ok, ["a-1.0.jar"])
        self.assertEqual(seen, [(1, 2)])


if __name__ == "__main__":
    unittest.main()
