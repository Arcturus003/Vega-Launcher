import os
import tempfile
import unittest
import zipfile

import i18n
from mod_metadata import display_name_for, fast_display_name, read_jar_metadata


class TestModMetadata(unittest.TestCase):
    def setUp(self):
        i18n.set_language("tr")
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def make_jar(self, name, files):
        path = os.path.join(self.tmp.name, name)
        with zipfile.ZipFile(path, "w") as z:
            for arc, text in files.items():
                z.writestr(arc, text)
        return path

    def test_neoforge_toml(self):
        p = self.make_jar("a.jar", {"META-INF/neoforge.mods.toml":
                                    '[[mods]]\nmodId="sc"\ndisplayName="SecurityCraft"\nversion="1.10.2.1"\n'})
        self.assertEqual(read_jar_metadata(p), ("SecurityCraft", "1.10.2.1"))

    def test_forge_placeholder_version_uses_manifest(self):
        p = self.make_jar("b.jar", {
            "META-INF/mods.toml": '[[mods]]\ndisplayName="Create"\nversion="${file.jarVersion}"\n',
            "META-INF/MANIFEST.MF": "Manifest-Version: 1.0\nImplementation-Version: 6.0.4\n",
        })
        self.assertEqual(read_jar_metadata(p), ("Create", "6.0.4"))

    def test_placeholder_without_manifest_gives_empty_version(self):
        p = self.make_jar("b2.jar", {"META-INF/mods.toml": '[[mods]]\ndisplayName="Create"\nversion="${file.jarVersion}"\n'})
        self.assertEqual(read_jar_metadata(p), ("Create", ""))

    def test_fabric_json(self):
        p = self.make_jar("c.jar", {"fabric.mod.json": '{"id": "sodium", "name": "Sodium", "version": "0.6.0"}'})
        self.assertEqual(read_jar_metadata(p), ("Sodium", "0.6.0"))

    def test_quilt_json(self):
        p = self.make_jar("d.jar", {"quilt.mod.json":
                                    '{"quilt_loader": {"version": "2.1", "metadata": {"name": "QSL"}}}'})
        self.assertEqual(read_jar_metadata(p), ("QSL", "2.1"))

    def test_corrupt_jar_returns_none(self):
        p = os.path.join(self.tmp.name, "bad.jar")
        with open(p, "wb") as f:
            f.write(b"not a zip")
        self.assertIsNone(read_jar_metadata(p))

    def test_bad_toml_returns_none(self):
        p = self.make_jar("e.jar", {"META-INF/mods.toml": "displayName = "})
        self.assertIsNone(read_jar_metadata(p))

    def test_url_encoded_filename_fallback(self):
        t, s, unknown = fast_display_name("%5B1.21.1%5D%20Security%20Craft%20v1.10.2.1.jar")
        self.assertNotIn("%", t)
        self.assertFalse(unknown)

    def test_bracket_tags_and_spaced_version_stripped(self):
        self.assertEqual(fast_display_name("%5B1.21.1%5D%20Security%20Craft%20v1.10.2.1.jar")[0], "Security Craft")
        self.assertEqual(fast_display_name("%5BNeoforge%5D%20ctov-3.6.3.jar")[0], "Ctov")

    def test_numeric_id_is_unknown(self):
        self.assertEqual(fast_display_name("1277995-9103929.jar"), ("Bilinmeyen mod", "1277995-9103929.jar", True))

    def test_disabled_suffix_kept_out_of_name(self):
        self.assertEqual(fast_display_name("1277995-9103929.jar.disabled")[1], "1277995-9103929.jar")

    def test_display_name_for_prefers_jar_metadata(self):
        p = self.make_jar("1277995-9103929.jar", {"fabric.mod.json": '{"name": "Sodium", "version": "0.6.0"}'})
        self.assertEqual(display_name_for(p), ("Sodium", "v0.6.0", False))

    def test_display_name_for_falls_back(self):
        p = os.path.join(self.tmp.name, "1277995-9103929.jar")
        with open(p, "wb") as f:
            f.write(b"x")
        self.assertEqual(display_name_for(p), ("Bilinmeyen mod", "1277995-9103929.jar", True))


if __name__ == "__main__":
    unittest.main()
