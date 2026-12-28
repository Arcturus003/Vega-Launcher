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
            "26.2-OptiFine_HD_U_K2_pre5": "26.2",
            "neoforge-21.1.77": "1.21.1",
            "neoforge-21.0.167": "1.21",
            "neoforge-20.4.237": "1.20.4",
            "forge-47.4.0": "1.20.1",
            "OptiFine_1.16.5_HD_U_G8": "1.16.5",
            "Forge 10.13.4.1614-1.7.10": "1.7.10",
        }
        for raw, base in cases.items():
            self.assertEqual(mv.extract_base_version(raw), base, raw)

    def test_year_based_versions(self):
        # Mojang's 2026 scheme; these fell back to 1.20.1 and launched on the wrong Java
        cases = {
            "26.1": "26.1",
            "26.1.2": "26.1.2",
            "fabric-loader-0.19.5-26.3": "26.3",
            "26.3-snapshot-10": "26.3-snapshot-10",
            "neoforge-26.1.0.5": "26.1",
            "neoforge-26.1.2.7": "26.1.2",
            "neoforge-26.1.2": "26.1.2",  # no build number: not "1.26.1"
            "fabric-loader-0.20.0-1.20.1": "1.20.1",  # loader 0.20 is not a year version
        }
        for ver, base in cases.items():
            self.assertEqual(mv.extract_base_version(ver, default=None), base, ver)

    def test_snapshots_and_old_versions_keep_their_id(self):
        # each of these used to install a different version: 1.21.11, 1.7.3, 1.2.6...
        for ver in ("1.21.11-pre5", "26.4.1-rc-3", "24w14a", "25w14craftmine", "23w13a_or_b", "1.14.2 Pre-Release 4", "1.RV-Pre1",
                    "3D Shareware v1.34", "b1.7.3", "b1.8.1", "a1.0.5_01", "c0.30_01c", "inf-20100618", "rd-132211"):
            self.assertEqual(mv.extract_base_version(ver), ver)
            self.assertEqual(mv.extract_base_version(f"fabric-loader-0.17.0-{ver}"), ver)
            self.assertEqual(mv.extract_base_version(f"quilt-loader-0.20.0-beta.9-{ver}"), ver)

    def test_default_for_empty_or_unknown(self):
        self.assertEqual(mv.extract_base_version(""), "1.20.1")
        self.assertIsNone(mv.extract_base_version("snapshot-abc", default=None))
        self.assertIsNone(mv.extract_base_version(None, default=None))

    def test_parse_mc_semver(self):
        self.assertEqual(mv.parse_mc_semver("1.21"), (1, 21, 0))
        self.assertEqual(mv.parse_mc_semver("1.20.4"), (1, 20, 4))
        self.assertEqual(mv.parse_mc_semver("1.20-pre7"), (1, 20, 0))
        self.assertEqual(mv.parse_mc_semver(""), (0, 0, 0))


class LoaderSupportTests(unittest.TestCase):
    def test_neoforge_starts_at_1_20_2(self):
        self.assertFalse(mv.is_loader_supported_for_version("neoforge", "1.20.1"))
        self.assertTrue(mv.is_loader_supported_for_version("NeoForge", "1.20.2"))
        self.assertTrue(mv.is_loader_supported_for_version("neoforge", "1.21"))

    def test_fabric_and_quilt_start_at_1_14(self):
        self.assertFalse(mv.is_loader_supported_for_version("fabric", "1.12.2"))
        self.assertTrue(mv.is_loader_supported_for_version("quilt", "1.14.4"))
        self.assertFalse(mv.is_loader_supported_for_version("quilt", "1.14.3"))

    def test_forge_and_vanilla_always(self):
        self.assertTrue(mv.is_loader_supported_for_version("forge", "1.7.10"))
        self.assertTrue(mv.is_loader_supported_for_version("vanilla", "1.21.4"))

    def test_snapshots_and_gaps(self):
        for ver, loaders in {"1.21.2": ["Fabric", "NeoForge", "Quilt"], "1.7.2": ["OptiFine"], "1.7.10": ["Forge", "OptiFine"], "26.4-snapshot-1": ["Fabric", "Quilt"],
                             "24w14a": ["Fabric", "Quilt"], "18w43a": [], "18w43b": ["Fabric"], "13w17a": [], "b1.7.3": [], "rd-132211": [],
                             "1.14 Pre-Release 5": []}.items():
            self.assertEqual(mv.get_supported_loaders(ver), loaders, ver)
        self.assertFalse(mv.is_loader_supported_for_version("quilt", "1.14.4-pre1"))
        self.assertFalse(mv.is_loader_supported_for_version("quilt", "19w35a"))

    def test_supported_loaders_list(self):
        self.assertEqual(mv.get_supported_loaders("1.12.2"), ["Forge", "OptiFine"])
        self.assertEqual(mv.get_supported_loaders("1.20.1"), ["Fabric", "Forge", "Quilt", "OptiFine"])
        self.assertEqual(mv.get_supported_loaders("1.21.1"), ["Fabric", "Forge", "NeoForge", "Quilt", "OptiFine"])


class JavaPolicyTests(unittest.TestCase):
    def test_required_java_major(self):
        cases = {
            "1.12.2": 8, "1.16.5": 8, "1.17.1": 17, "1.18.2": 17, "1.20.1": 17, "1.20.4": 17,
            "1.20.5": 21, "1.21.1": 21,
            "1.20.1-forge-47.4.0": 17,
            "neoforge-20.4.237": 17,  # used to fall through to 21 (no "1.x" in the id)
            "neoforge-21.1.77": 21,
            "b1.7.3": 8, "rd-132211": 8, "13w17a": 8, "1.14 Pre-Release 1": 8, "21w18a": 8, "21w19a": 17, "1.20-pre7": 17,
            "24w13a": 17, "24w14potato": 17, "24w14a": 21, "25w14craftmine": 21, "26w14a": 25, "26.1-snapshot-1": 25,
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
