import unittest

import mc_versions as mv


class ExtractBaseVersionTests(unittest.TestCase):
    def test_engine_ids(self):
        cases = {
            "1.20.1": "1.20.1",
            "1.21": "1.21",
            "fabric-loader-0.16.10-1.21.1": "1.21.1",
            "quilt-loader-0.26.4-1.20.4": "1.20.4",
            "1.20.1-forge-47.4.0": "1.20.1",
            "neoforge-21.1.77": "1.21.1",
            "neoforge-21.0.167": "1.21",
            "neoforge-20.4.237": "1.20.4",
            "forge-47.4.0": "1.20.1",
            "OptiFine_1.16.5_HD_U_G8": "1.16.5",
        }
        for raw, base in cases.items():
            self.assertEqual(mv.extract_base_version(raw), base, raw)

    def test_year_based_versions(self):
        # Mojang's 2026 scheme; these fell back to 1.20.1 and launched on the wrong Java
        cases = {
            "26.1": "26.1",
            "26.1.2": "26.1.2",
            "fabric-loader-0.19.5-26.3": "26.3",
            "26.3-snapshot-10": "26.3",
            "neoforge-26.1.0.5": "26.1",
            "neoforge-26.1.2.7": "26.1.2",
            "neoforge-26.1.2": "26.1.2",  # no build number: not "1.26.1"
            "fabric-loader-0.20.0-1.20.1": "1.20.1",  # loader 0.20 is not a year version
        }
        for ver, base in cases.items():
            self.assertEqual(mv.extract_base_version(ver, default=None), base, ver)

    def test_default_for_empty_or_unknown(self):
        self.assertEqual(mv.extract_base_version(""), "1.20.1")
        self.assertIsNone(mv.extract_base_version("snapshot-abc", default=None))
        self.assertIsNone(mv.extract_base_version(None, default=None))

    def test_parse_mc_semver(self):
        self.assertEqual(mv.parse_mc_semver("1.21"), (1, 21, 0))
        self.assertEqual(mv.parse_mc_semver("1.20.4"), (1, 20, 4))
        self.assertEqual(mv.parse_mc_semver(""), (0, 0, 0))


class LoaderSupportTests(unittest.TestCase):
    def test_neoforge_starts_at_1_20_2(self):
        self.assertFalse(mv.is_loader_supported_for_version("neoforge", "1.20.1"))
        self.assertTrue(mv.is_loader_supported_for_version("NeoForge", "1.20.2"))
        self.assertTrue(mv.is_loader_supported_for_version("neoforge", "1.21"))

    def test_fabric_and_quilt_start_at_1_14(self):
        self.assertFalse(mv.is_loader_supported_for_version("fabric", "1.12.2"))
        self.assertTrue(mv.is_loader_supported_for_version("quilt", "1.14"))

    def test_forge_and_vanilla_always(self):
        self.assertTrue(mv.is_loader_supported_for_version("forge", "1.7.10"))
        self.assertTrue(mv.is_loader_supported_for_version("vanilla", "1.21.4"))

    def test_supported_loaders_list(self):
        self.assertEqual(mv.get_supported_loaders("1.12.2"), ["Forge"])
        self.assertEqual(mv.get_supported_loaders("1.20.1"), ["Fabric", "Forge"])
        self.assertEqual(mv.get_supported_loaders("1.21.1"), ["Fabric", "Forge", "NeoForge"])


class JavaPolicyTests(unittest.TestCase):
    def test_required_java_major(self):
        cases = {
            "1.12.2": 8, "1.16.5": 8, "1.17.1": 17, "1.18.2": 17, "1.20.1": 17, "1.20.4": 17,
            "1.20.5": 21, "1.21.1": 21,
            "1.20.1-forge-47.4.0": 17,
            "neoforge-20.4.237": 17,  # used to fall through to 21 (no "1.x" in the id)
            "neoforge-21.1.77": 21,
            "": 21, "nonsense": 21,
        }
        for ver, major in cases.items():
            self.assertEqual(mv.required_java_major(ver), major, ver)

    def test_year_versions_need_java_25(self):
        for ver in ("26.1", "fabric-loader-0.19.5-26.3", "neoforge-26.1.0.5"):
            self.assertEqual(mv.required_java_major(ver), 25, ver)
        self.assertFalse(mv.is_java_major_compatible(21, 25))
        self.assertTrue(mv.is_java_major_compatible(25, 21))
        import runtime_provisioner
        self.assertEqual(runtime_provisioner.get_required_jvm_info("26.2", "Z:/no-mc"), ("java-runtime-epsilon", 25))

    def test_strict_generations(self):
        ok = [(8, 8), (16, 16), (17, 16), (17, 17), (21, 21), (25, 21)]
        bad = [(11, 8), (17, 8), (16, 17), (21, 17), (8, 17), (17, 21), (None, 17)]
        for major, target in ok:
            self.assertTrue(mv.is_java_major_compatible(major, target), (major, target))
        for major, target in bad:
            self.assertFalse(mv.is_java_major_compatible(major, target), (major, target))


if __name__ == "__main__":
    unittest.main()
