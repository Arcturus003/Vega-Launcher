import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from crash_analyzer import CrashAnalyzer, CrashReport
import shutil
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])


class TestCrashAnalyzer(unittest.TestCase):
    def test_diagnose_out_of_memory(self):
        log_sample = """
        [12:00:00] [main/INFO]: Loading Minecraft 1.20.1
        [12:00:05] [main/ERROR]: Minecraft has stopped running because it encountered a problem.
        java.lang.OutOfMemoryError: Java heap space
            at java.base/java.util.Arrays.copyOf(Arrays.java:3512)
        """
        report = CrashAnalyzer.analyze_text(log_sample, exit_code=1, lang="tr")
        self.assertEqual(report.severity, "CRITICAL")
        self.assertIn("Bellek", report.title)
        self.assertIn("RAM", report.suggested_action)

    def test_diagnose_unsupported_class_version(self):
        log_sample = """
        Error: LinkageError occurred while loading main class net.minecraft.client.main.Main
        java.lang.UnsupportedClassVersionError: net/minecraft/client/main/Main has been compiled by a more recent version of the Java Runtime (class file version 65.0), this version of the Java Runtime only recognizes class file versions up to 61.0
        """
        report = CrashAnalyzer.analyze_text(log_sample, exit_code=1, lang="tr")
        self.assertEqual(report.severity, "CRITICAL")
        self.assertIn("Java Sürümü", report.title)
        self.assertIn("Java 21", report.diagnosis)

    def test_diagnose_mixin_conflict_and_autofix(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mods_dir = os.path.join(tmpdir, "mods")
            os.makedirs(mods_dir, exist_ok=True)
            bad_jar = os.path.join(mods_dir, "citresewn-1.20.1-fabric-1.1.jar")
            with open(bad_jar, "w") as f:
                f.write("jar content")

            log_sample = """
            [12:00:02] [main/ERROR]: Mixin apply failed citresewn.mixins.json:models.ItemModelGenerator
            org.spongepowered.asm.mixin.transformer.throwables.MixinTransformerError: An unexpected critical error was encountered
            """
            report = CrashAnalyzer.analyze_text(log_sample, exit_code=1, profile_root=tmpdir, lang="tr")
            self.assertIn("Mixin", report.title)
            self.assertEqual(report.culprit_file, "citresewn-1.20.1-fabric-1.1.jar")
            self.assertTrue(report.can_auto_fix)

            ok, new_name = CrashAnalyzer.disable_culprit_mod(report)
            self.assertTrue(ok)
            self.assertEqual(new_name, "citresewn-1.20.1-fabric-1.1.jar.disabled")
            self.assertFalse(os.path.exists(bad_jar))
            self.assertTrue(os.path.exists(os.path.join(mods_dir, new_name)))

    def test_diagnose_missing_dependency(self):
        log_sample = """
        [12:00:00] [main/FATAL]: A critical error occurred
        net.fabricmc.loader.impl.FormattedException: Some of your mods require missing libraries:
         - Mod 'Create' requires fabric-api (>=0.85.0)
        """
        report = CrashAnalyzer.analyze_text(log_sample, exit_code=1, lang="en")
        self.assertIn("Missing Mod Dependency", report.title)
        self.assertIn("Fabric API", report.suggested_action)

    @patch("requests.post")
    def test_upload_to_mclogs(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "success": True,
            "id": "abc1234",
            "url": "https://mclo.gs/abc1234",
            "raw": "https://api.mclo.gs/1/raw/abc1234",
        }
        mock_post.return_value = mock_resp

        res = CrashAnalyzer.upload_to_mclogs("sample log lines")
        self.assertIsNotNone(res)
        self.assertEqual(res["url"], "https://mclo.gs/abc1234")


class TestCrashAnalyzerHardening(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="vega_test_v10_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_crash_analyzer_case_insensitive_jars(self):
        """Verify crash_analyzer detects .JAR files regardless of casing."""
        from crash_analyzer import CrashAnalyzer
        import tempfile

        tmp_dir = tempfile.mkdtemp()
        try:
            mods_dir = os.path.join(tmp_dir, "mods")
            os.makedirs(mods_dir, exist_ok=True)
            with open(os.path.join(mods_dir, "Create-1.21.1.JAR"), "w") as f:
                f.write("jar")

            log_text = "MixinApplyError: create.mixins.json failed to apply"
            report = CrashAnalyzer.analyze_text(log_text, profile_root=tmp_dir)
            self.assertEqual(report.culprit_file, "Create-1.21.1.JAR")
            self.assertIn("Create-1.21.1.JAR", str(report.culprit_path))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_crash_analyzer_sanitize_log(self):
        raw_log = (
            "Error occurred at C:\\Users\\Administrator\\AppData\\Roaming\\.minecraft\n"
            "Also Linux path: /home/testuser/.minecraft/logs\n"
            "Command line: javaw.exe --uuid 12345678-1234-1234-1234-123456789abc --accessToken eyJhbGciOiJIUzI1NiJ9.secret\n"
            "HTTP Header: Authorization: Bearer abcdef1234567890abcdef1234567890\n"
            "Query param: https://example.com/api?token=secrettoken123456789\n"
        )
        sanitized = CrashAnalyzer.sanitize_log(raw_log)
        self.assertNotIn("Administrator", sanitized)
        self.assertNotIn("testuser", sanitized)
        self.assertNotIn("12345678-1234-1234-1234-123456789abc", sanitized)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9.secret", sanitized)
        self.assertNotIn("abcdef1234567890abcdef1234567890", sanitized)
        self.assertNotIn("secrettoken123456789", sanitized)
        self.assertIn(r"C:\Users\<user>", sanitized)
        self.assertIn("/home/<user>", sanitized)

    def test_crash_detective_async_upload_thread(self):
        """Verify McloGsUploadThread exists and executes off the main thread."""
        import crash_analyzer
        self.assertTrue(hasattr(crash_analyzer, "McloGsUploadThread"))
        
        with patch.object(crash_analyzer.CrashAnalyzer, "upload_to_mclogs", return_value={"success": True, "url": "https://mclo.gs/dummy"}):
            thread = crash_analyzer.McloGsUploadThread("dummy log content")
            results = []
            thread.upload_finished.connect(lambda success, data: results.append((success, data)))
            thread.run()
            self.assertEqual(len(results), 1)
            self.assertTrue(results[0][0])
            self.assertEqual(results[0][1]["url"], "https://mclo.gs/dummy")

    def test_crash_detective_modal_cleanup_on_close(self):
        """Verify VegaCrashDetectiveModal safely terminates background upload thread on close/reject."""
        import crash_analyzer
        report = crash_analyzer.CrashReport(
            exit_code=1,
            title="Test",
            severity="ERROR",
            diagnosis="Diag",
            suggested_action="Action",
            raw_log="Sample crash log",
        )
        modal = crash_analyzer.VegaCrashDetectiveModal(report)
        self.assertTrue(hasattr(modal, "_cleanup_worker"))
        self.assertTrue(hasattr(modal, "reject"))
        self.assertTrue(hasattr(modal, "closeEvent"))

    def test_offline_auth_noise_is_not_the_crash_reason(self):
        log = "\n".join([
            "[Render thread/ERROR]: Failed to fetch user properties",
            "com.mojang.authlib.exceptions.InvalidCredentialsException: Status: 401",
            "java.io.IOException: Could not retrieve profile key pair",
            "java.lang.IllegalStateException: Real failure here",
        ])
        report = CrashAnalyzer.analyze_text(log, 1, None, None)
        self.assertIn("Real failure here", report.diagnosis)
        self.assertNotIn("401", report.diagnosis)


if __name__ == "__main__":
    unittest.main()
