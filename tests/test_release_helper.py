import os
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import copy_assets as copy_assets_mod
import release_helper


class TestCopyAssetsReadOnly(unittest.TestCase):
    def test_copy_assets_strips_readonly_and_overwrites_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets_sub = os.path.join(tmp, "assets", "icons")
            os.makedirs(assets_sub)
            sample = os.path.join(assets_sub, "a.txt")
            with open(sample, "w", encoding="utf-8") as f:
                f.write("ok")
            os.makedirs(os.path.join(tmp, "assets", "screenshots"))  # README pictures stay out of the installer
            with open(os.path.join(tmp, "credentials.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            with open(os.path.join(tmp, "vega_icon.ico"), "wb") as f:
                f.write(b"icon")

            # Simulate Windows read-only directory & file attributes
            os.chmod(sample, stat.S_IREAD)
            os.chmod(assets_sub, stat.S_IREAD)
            os.chmod(os.path.join(tmp, "assets"), stat.S_IREAD)

            try:
                copy_assets_mod.copy_assets(tmp)
                # Second copy must overwrite without PermissionError
                copy_assets_mod.copy_assets(tmp)

                main_root = os.path.join(tmp, "build_out", "main")
                internal_root = os.path.join(main_root, "_internal")
                copied = os.path.join(main_root, "assets", "icons", "a.txt")
                self.assertTrue(os.path.exists(copied))
                # desktop shortcuts made by older versions still point to this icon name
                self.assertTrue(os.path.exists(os.path.join(main_root, "assets", "ender_pearl.ico")))
                self.assertFalse(os.path.exists(os.path.join(main_root, "assets", "screenshots")))
                self.assertTrue(os.stat(copied).st_mode & stat.S_IWRITE)
                self.assertFalse(os.path.exists(os.path.join(internal_root, "assets")))
                for root in (main_root, internal_root):
                    self.assertTrue(os.path.exists(os.path.join(root, "credentials.json")))

                copy_assets_mod.rmtree_readonly(os.path.join(tmp, "build_out", "main"))
                self.assertFalse(os.path.exists(os.path.join(tmp, "build_out", "main")))
            finally:
                copy_assets_mod.clear_readonly(os.path.join(tmp, "assets"))


class TestPythonLicenses(unittest.TestCase):
    def test_needed_packages_and_python_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "requirements.txt"), "w", encoding="utf-8") as f:
                f.write("requests==2.0\n")
            out = os.path.join(tmp, "out")
            copy_assets_mod.copy_python_licenses(out, tmp)
            names = set(os.listdir(out))
            self.assertLessEqual({"requests", "urllib3", "certifi", "PYTHON-LICENSE.txt"}, names)
            self.assertNotIn("psutil", names)  # not asked for here


class TestReleaseHelperValidation(unittest.TestCase):
    def _write_project(self, tmp, py_ver="3.0.4", iss_ver="3.0.4", tr="· A%n· B", en="· A%n· B"):
        with open(os.path.join(tmp, "version_info.py"), "w", encoding="utf-8") as f:
            f.write(f'__version__ = "{py_ver}"\n')
        with open(os.path.join(tmp, "setup.iss"), "w", encoding="utf-8-sig") as f:
            f.write(
                f'#define MyAppVersion "{iss_ver}"\n'
                f"turkish.WhatsNew={tr}\n"
                f"english.WhatsNew={en}\n"
            )

    def test_bump_version_string(self):
        self.assertEqual(release_helper.bump_version_string("3.0.3", "patch"), "3.0.4")
        self.assertEqual(release_helper.bump_version_string("3.0.3", "minor"), "3.1.0")
        self.assertEqual(release_helper.bump_version_string("3.0.3", "major"), "4.0.0")

    def test_version_and_whatsnew_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_project(tmp, py_ver="3.0.4", iss_ver="3.0.3")
            with self.assertRaises(ValueError):
                release_helper.validate_version_and_whatsnew(tmp, last_tag="")

            self._write_project(tmp, tr="· 1%n· 2%n· 3%n· 4", en="· 1")
            with self.assertRaises(ValueError):
                release_helper.validate_version_and_whatsnew(tmp, last_tag="")

            self._write_project(tmp, tr="· Yeni", en="· New")
            prev_iss = '#define MyAppVersion "3.0.3"\nturkish.WhatsNew=· Yeni\nenglish.WhatsNew=· New\n'
            fake_proc = subprocess.CompletedProcess([], 0, stdout=prev_iss, stderr="")
            with patch("release_helper.subprocess.run", return_value=fake_proc):
                with self.assertRaises(ValueError):
                    release_helper.validate_version_and_whatsnew(tmp, last_tag="v3.0.3")
                self.assertEqual(
                    release_helper.validate_version_and_whatsnew(
                        tmp, allow_unchanged_whatsnew=True, last_tag="v3.0.3"
                    ),
                    "3.0.4",
                )

            prev_old = '#define MyAppVersion "3.0.3"\nturkish.WhatsNew=· Eski\nenglish.WhatsNew=· Old\n'
            fake_old = subprocess.CompletedProcess([], 0, stdout=prev_old, stderr="")
            with patch("release_helper.subprocess.run", return_value=fake_old):
                self.assertEqual(
                    release_helper.validate_version_and_whatsnew(tmp, last_tag="v3.0.3"),
                    "3.0.4",
                )

    def test_failed_bump_keeps_the_old_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_project(tmp)
            with patch("release_helper.PROJECT_ROOT", tmp), \
                    patch("release_helper.validate_version_and_whatsnew", side_effect=ValueError("WhatsNew")), \
                    self.assertRaises(ValueError):
                release_helper.main(["--bump", "patch"])
            self.assertEqual(release_helper.get_current_version(tmp), "3.0.4")
            self.assertEqual(release_helper.get_setup_iss_metadata(tmp)["version"], "3.0.4")

    def test_a_bump_whose_tests_fail_does_not_skip_a_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_project(tmp)
            with patch("release_helper.PROJECT_ROOT", tmp), patch("release_helper.validate_version_and_whatsnew"), \
                    patch("release_helper.run_preflight_checks", side_effect=RuntimeError("test failed")) as tests, \
                    patch("release_helper.build_installer", return_value="x.exe"):
                with self.assertRaises(RuntimeError):
                    release_helper.main(["--bump", "patch"])
                self.assertEqual(release_helper.get_current_version(tmp), "3.0.4")
                tests.side_effect = None
                release_helper.main(["--bump", "patch"])
            self.assertEqual(release_helper.get_current_version(tmp), "3.0.5")

    def test_publish_refuses_an_installer_older_than_its_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_project(tmp)
            exe = os.path.join(tmp, "build_out", "VegaLauncher_Setup_v3.0.4.exe")
            image = os.path.join(tmp, "assets", "icons", "a.png")
            for path in (exe, image, os.path.join(tmp, "release_helper.py")):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "wb").close()
            for path in (image, os.path.join(tmp, "version_info.py"), os.path.join(tmp, "setup.iss")):
                os.utime(path, (1000, 1000))
            os.utime(exe, (2000, 2000))
            args = ["--skip-build", "--publish", "--notes-file", "n.md"]
            with patch("release_helper.PROJECT_ROOT", tmp), patch("release_helper.validate_version_and_whatsnew"), \
                    patch("release_helper.verify_artifacts"), patch("release_helper.publish_release") as publish:
                release_helper.main(args)
                publish.assert_called_once()
                os.utime(image, (3000, 3000))
                with self.assertRaisesRegex(RuntimeError, "a.png"):
                    release_helper.main(args)
                publish.assert_called_once()

    def test_sanitize_and_audit_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            main_dir = os.path.join(tmp, "build_out", "main")
            internal_dir = os.path.join(main_dir, "_internal")
            os.makedirs(internal_dir)

            # Missing credentials.json fails
            with self.assertRaises(FileNotFoundError):
                release_helper.sanitize_and_audit_bundle(tmp)

            for d in (main_dir, internal_dir):
                with open(os.path.join(d, "credentials.json"), "w", encoding="utf-8") as f:
                    f.write("{}")

            # without the libraries' licence texts the bundle is refused
            with self.assertRaises(FileNotFoundError):
                release_helper.sanitize_and_audit_bundle(tmp)
            os.makedirs(os.path.join(main_dir, "licenses", "python", "requests"))
            for rel in ("THIRD_PARTY_NOTICES.txt", os.path.join("licenses", "LGPL-3.0.txt")):
                with open(os.path.join(main_dir, rel), "w", encoding="utf-8") as f:
                    f.write("x")

            # so is the GPL-only Qt part
            gpl_part = os.path.join(internal_dir, "Qt6VirtualKeyboard.dll")
            with open(gpl_part, "wb") as f:
                f.write(b"x")
            with self.assertRaises(RuntimeError):
                release_helper.sanitize_and_audit_bundle(tmp)
            os.remove(gpl_part)

            # token.json is stripped automatically and audit passes
            with open(os.path.join(main_dir, "token.json"), "w", encoding="utf-8") as f:
                f.write("secret")
            release_helper.sanitize_and_audit_bundle(tmp)
            self.assertFalse(os.path.exists(os.path.join(main_dir, "token.json")))

            # launcher_config.json inside bundle fails hard
            with open(os.path.join(internal_dir, "launcher_config.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            with self.assertRaises(RuntimeError):
                release_helper.sanitize_and_audit_bundle(tmp)

    def test_cleanup_old_installers(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in (
                "VegaLauncher_Setup_v3.0.2.exe",
                "VegaLauncher_Setup_v3.0.3.exe",
                "other.exe",
            ):
                with open(os.path.join(tmp, name), "wb") as f:
                    f.write(b"x")
            removed = release_helper.cleanup_old_installers(tmp, "VegaLauncher_Setup_v3.0.3.exe")
            self.assertEqual(removed, ["VegaLauncher_Setup_v3.0.2.exe"])
            self.assertFalse(os.path.exists(os.path.join(tmp, "VegaLauncher_Setup_v3.0.2.exe")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "VegaLauncher_Setup_v3.0.3.exe")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "other.exe")))

    def test_validate_git_for_publish_guardrails(self):
        def fake_run(branch, porcelain):
            def _inner(cmd, cwd=None, check=True, capture_output=False):
                if cmd[:2] == ["git", "branch"]:
                    return subprocess.CompletedProcess(cmd, 0, stdout=branch + "\n", stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout=porcelain, stderr="")
            return _inner

        with patch("release_helper.run_cmd", side_effect=fake_run("feat/x", "")):
            with self.assertRaises(RuntimeError):
                release_helper.validate_git_for_publish()

        with patch("release_helper.run_cmd", side_effect=fake_run("main", "?? .impeccable/\n")):
            with self.assertRaises(RuntimeError):
                release_helper.validate_git_for_publish()

        with patch("release_helper.run_cmd", side_effect=fake_run("main", " M credentials.json\n")):
            with self.assertRaises(RuntimeError):
                release_helper.validate_git_for_publish()

        with patch("release_helper.run_cmd", side_effect=fake_run("main", " M version_info.py\n")):
            tracked = release_helper.validate_git_for_publish()
            self.assertEqual(tracked, ["version_info.py"])

    def test_tool_resolution_helpers(self):
        py = release_helper.resolve_venv_python(release_helper.PROJECT_ROOT)
        self.assertTrue(os.path.exists(py))
        if os.name == "nt":
            self.assertIsNotNone(release_helper.resolve_gh())
            self.assertIsNotNone(release_helper.resolve_iscc())


if __name__ == "__main__":
    unittest.main()
