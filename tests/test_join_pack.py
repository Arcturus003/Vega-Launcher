import hashlib
import json
import os
import shutil
import struct
import tempfile
import unittest
import zipfile

import join_pack


def _parse_servers_dat(data: bytes):
    """Tiny NBT reader for the subset servers.dat uses: compound / list / string."""
    pos = 0

    def u8():
        nonlocal pos
        pos += 1
        return data[pos - 1]

    def s16():
        nonlocal pos
        pos += 2
        return struct.unpack(">H", data[pos - 2:pos])[0]

    def i32():
        nonlocal pos
        pos += 4
        return struct.unpack(">i", data[pos - 4:pos])[0]

    def string():
        nonlocal pos
        n = s16()
        pos += n
        return data[pos - n:pos].decode("utf-8")

    def payload(tag):
        if tag == 8:
            return string()
        if tag == 9:
            elem, count = u8(), i32()
            return [payload(elem) for _ in range(count)]
        if tag == 10:
            out = {}
            while True:
                t = u8()
                if t == 0:
                    return out
                key = string()  # read the name before the payload
                out[key] = payload(t)
        raise AssertionError(f"unexpected tag {tag}")

    assert u8() == 10
    string()  # root name
    root = payload(10)
    assert pos == len(data)
    return root


class FakeTransport:
    def __init__(self, known=None, fail=False):
        self.known = known or {}  # sha512 -> (filename, url)
        self.fail = fail
        self.calls = []

    def get_versions_by_hashes(self, hashes, algorithm="sha512"):
        self.calls.append((list(hashes), algorithm))
        if self.fail:
            raise ConnectionError("offline")
        out = {}
        for h in hashes:
            if h in self.known:
                fname, url = self.known[h]
                out[h] = {"files": [{"hashes": {"sha512": h, "sha1": "x"}, "url": url, "filename": fname}]}
        return out


class TestJoinPack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vega_joinpack_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.server = os.path.join(self.tmp, "Slime")
        os.makedirs(os.path.join(self.server, "mods"))
        self.out = os.path.join(self.tmp, "Slime-join.mrpack")

    def _mkdir(self, *parts):
        os.makedirs(os.path.join(self.server, *parts), exist_ok=True)

    def _mod(self, name, content):
        path = os.path.join(self.server, "mods", name)
        with open(path, "wb") as f:
            f.write(content)
        return hashlib.sha512(content).hexdigest()

    def _fabric_server(self, mc="1.21.1", loader="0.19.5"):
        self._mkdir("versions", mc)
        self._mkdir("libraries", "net", "fabricmc", "fabric-loader", loader)

    def _read_pack(self):
        with zipfile.ZipFile(self.out) as z:
            index = json.loads(z.read("modrinth.index.json").decode("utf-8"))
            return index, set(z.namelist()), z

    def test_linked_and_bundled_mods(self):
        self._fabric_server()
        known = self._mod("create-1.0.jar", b"create")
        self._mod("private-mod.jar", b"private")
        url = "https://cdn.modrinth.com/data/x/create-1.0.jar"
        res = join_pack.build_join_pack(self.server, "Slime", "abc.playit.gg:25565", self.out,
                                        transport=FakeTransport({known: ("create-1.0.jar", url)}))
        self.assertEqual((res.linked, res.bundled, res.warning), (1, 1, None))
        index, names, _ = self._read_pack()
        self.assertEqual(index["formatVersion"], 1)
        self.assertEqual(index["game"], "minecraft")
        self.assertEqual(index["dependencies"], {"minecraft": "1.21.1", "fabric-loader": "0.19.5"})
        self.assertEqual(len(index["files"]), 1)
        f = index["files"][0]
        self.assertEqual(f["path"], "mods/create-1.0.jar")
        self.assertEqual(f["downloads"], [url])
        self.assertEqual(f["hashes"]["sha512"], known)
        self.assertEqual(f["hashes"]["sha1"], hashlib.sha1(b"create").hexdigest())
        self.assertEqual(f["fileSize"], len(b"create"))
        self.assertIn("overrides/mods/private-mod.jar", names)
        self.assertNotIn("overrides/mods/create-1.0.jar", names)

    def test_servers_dat_has_name_and_address(self):
        self._fabric_server()
        join_pack.build_join_pack(self.server, "Slime", "abc.playit.gg:25565", self.out, transport=FakeTransport())
        with zipfile.ZipFile(self.out) as z:
            root = _parse_servers_dat(z.read("overrides/servers.dat"))
        self.assertEqual(root, {"servers": [{"name": "Slime", "ip": "abc.playit.gg:25565"}]})

    def test_transport_failure_bundles_everything_with_warning(self):
        self._fabric_server()
        self._mod("a.jar", b"a")
        self._mod("b.jar", b"b")
        res = join_pack.build_join_pack(self.server, "Slime", "1.2.3.4:25565", self.out,
                                        transport=FakeTransport(fail=True), lang="en")
        self.assertEqual((res.linked, res.bundled), (0, 2))
        self.assertIsNotNone(res.warning)
        index, names, _ = self._read_pack()
        self.assertEqual(index["files"], [])
        self.assertTrue({"overrides/mods/a.jar", "overrides/mods/b.jar"} <= names)

    def test_forge_dependencies(self):
        self._mkdir("libraries", "net", "minecraftforge", "forge", "1.20.1-47.2.0")
        join_pack.build_join_pack(self.server, "F", "h:1", self.out, transport=FakeTransport())
        self.assertEqual(self._read_pack()[0]["dependencies"], {"minecraft": "1.20.1", "forge": "47.2.0"})

    def test_neoforge_dependencies(self):
        self._mkdir("versions", "1.21.1")
        self._mkdir("libraries", "net", "neoforged", "neoforge", "21.1.77")
        join_pack.build_join_pack(self.server, "N", "h:1", self.out, transport=FakeTransport())
        self.assertEqual(self._read_pack()[0]["dependencies"], {"minecraft": "1.21.1", "neoforge": "21.1.77"})

    def test_quilt_dependencies(self):
        self._mkdir("versions", "1.20.1")
        self._mkdir("libraries", "org", "quiltmc", "quilt-loader", "0.26.0")
        join_pack.build_join_pack(self.server, "Q", "h:1", self.out, transport=FakeTransport())
        self.assertEqual(self._read_pack()[0]["dependencies"], {"minecraft": "1.20.1", "quilt-loader": "0.26.0"})

    def test_plugin_server_is_vanilla_and_skips_mods_lookup(self):
        self._mkdir("versions", "1.21.4")
        self._mkdir("plugins")
        with open(os.path.join(self.server, "purpur-1.21.4.jar"), "wb") as f:
            f.write(b"x")
        t = FakeTransport()
        res = join_pack.build_join_pack(self.server, "P", "h:1", self.out, transport=t)
        index, names, _ = self._read_pack()
        self.assertEqual(index["dependencies"], {"minecraft": "1.21.4"})
        self.assertEqual((res.linked, res.bundled), (0, 0))
        self.assertEqual(t.calls, [])
        self.assertIn("overrides/servers.dat", names)

    def test_missing_loader_version_raises(self):
        self._mkdir("versions", "1.21.1")
        self._mkdir("libraries", "net", "fabricmc", "fabric-loader")  # no version subdir
        with self.assertRaises(join_pack.JoinPackError):
            join_pack.build_join_pack(self.server, "S", "h:1", self.out, transport=FakeTransport())
        self.assertFalse(os.path.exists(self.out))

    def test_missing_minecraft_version_raises(self):
        self._mkdir("libraries", "net", "fabricmc", "fabric-loader", "0.19.5")
        with self.assertRaises(join_pack.JoinPackError):
            join_pack.build_join_pack(self.server, "S", "h:1", self.out, transport=FakeTransport())

    def test_fabric_minecraft_version_from_intermediary(self):
        self._mkdir("libraries", "net", "fabricmc", "fabric-loader", "0.16.0")
        self._mkdir("libraries", "net", "fabricmc", "intermediary", "1.20.4")
        join_pack.build_join_pack(self.server, "S", "h:1", self.out, transport=FakeTransport())
        self.assertEqual(self._read_pack()[0]["dependencies"]["minecraft"], "1.20.4")

    def test_newest_loader_version_wins(self):
        self._mkdir("versions", "1.21.1")
        for v in ("0.9.2", "0.16.10", "0.16.9"):
            self._mkdir("libraries", "net", "fabricmc", "fabric-loader", v)
        join_pack.build_join_pack(self.server, "S", "h:1", self.out, transport=FakeTransport())
        self.assertEqual(self._read_pack()[0]["dependencies"]["fabric-loader"], "0.16.10")

    def test_non_jar_files_ignored(self):
        self._fabric_server()
        self._mod("readme.txt", b"hi")
        self._mod("a.jar.disabled", b"off")
        res = join_pack.build_join_pack(self.server, "S", "h:1", self.out, transport=FakeTransport())
        self.assertEqual((res.linked, res.bundled), (0, 0))


class TestModrinthHashLookup(unittest.TestCase):
    def test_posts_hashes_and_returns_json(self):
        from unittest import mock
        from mod_manager import ModrinthAPI
        resp = mock.MagicMock()
        resp.json.return_value = {"abc": {"files": []}}
        with mock.patch("mod_manager.requests.post", return_value=resp) as post:
            self.assertEqual(ModrinthAPI.get_versions_by_hashes(["abc"]), {"abc": {"files": []}})
        url = post.call_args[0][0]
        self.assertTrue(url.endswith("/v2/version_files"))
        self.assertEqual(post.call_args.kwargs["json"], {"hashes": ["abc"], "algorithm": "sha512"})
        resp.raise_for_status.assert_called_once()

    def test_http_error_propagates(self):
        from unittest import mock
        from mod_manager import ModrinthAPI
        resp = mock.MagicMock()
        resp.raise_for_status.side_effect = RuntimeError("500")
        with mock.patch("mod_manager.requests.post", return_value=resp):
            with self.assertRaises(RuntimeError):
                ModrinthAPI.get_versions_by_hashes(["abc"])


if __name__ == "__main__":
    unittest.main()
