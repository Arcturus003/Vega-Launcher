import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import sys
from app_updater import UpdateCheckThread, UpdateDownloadThread
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])


class TestUpdater(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="vega_test_v10_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_launch_installer_invocation(self):
        """Verify launch_installer invokes ShellExecuteW with silent Inno Setup parameters."""
        import app_updater
        with patch("sys.platform", "win32"), \
             patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_shell:
            ok = app_updater.launch_installer("C:\\temp\\setup.exe")
            self.assertTrue(ok)
            mock_shell.assert_called_once_with(
                None,
                "open",
                "C:\\temp\\setup.exe",
                "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /SP-",
                None,
                1,
            )

        with patch("sys.platform", "win32"), \
             patch("ctypes.windll.shell32.ShellExecuteW", return_value=5): # <= 32 is error code
            ok = app_updater.launch_installer("C:\\temp\\setup.exe")
            self.assertFalse(ok)

    def test_app_updater_sha256_detection_and_verification(self):
        import json
        good = "sha256:" + "0123456789abcdef" * 4
        asset = {
            "name": "VegaLauncher_Setup.exe",
            "browser_download_url": "https://github.com/example/VegaLauncher/releases/download/v9.9.9/VegaLauncher_Setup.exe",
            "size": 1024,
        }

        def check(release):
            checker = UpdateCheckThread("v1.0.0")
            offered = []
            checker.update_available.connect(lambda *a: offered.append(a))
            with patch("urllib.request.urlopen") as mock_urlopen:
                mock_resp = MagicMock()
                mock_resp.read.return_value = json.dumps(release).encode("utf-8")
                mock_urlopen.return_value.__enter__.return_value = mock_resp
                checker.run()
            return checker, offered

        checker, offered = check({"tag_name": "v9.9.9", "assets": [dict(asset, digest=good)]})
        self.assertEqual(checker.asset_digest, good)
        self.assertEqual(len(offered), 1)

        # No GitHub digest -> no update offered, even if the body claims a hash.
        _, offered = check({"tag_name": "v9.9.9", "body": "SHA256: " + "0" * 64, "assets": [asset]})
        self.assertEqual(offered, [])

        # Missing expected digest must fail the download, not skip the check.
        t0 = UpdateDownloadThread("https://fake/url", "test_setup.exe", expected_digest="")
        with patch("urllib.request.urlopen") as mock_dl:
            mock_resp = MagicMock()
            mock_resp.headers.get.return_value = "12"
            mock_resp.read.side_effect = [b"hello world\n", b""]
            mock_dl.return_value.__enter__.return_value = mock_resp
            res0 = []
            t0.download_finished.connect(lambda ok, val: res0.append(ok))
            t0.run()
        self.assertEqual(res0, [False])

        # Test UpdateDownloadThread digest verification failure
        t = UpdateDownloadThread(
            "https://fake/url",
            "test_setup.exe",
            expected_digest="sha256:ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
        )
        with patch("urllib.request.urlopen") as mock_dl:
            mock_resp = MagicMock()
            mock_resp.headers.get.return_value = "12"
            mock_resp.read.side_effect = [b"hello world\n", b""]
            mock_dl.return_value.__enter__.return_value = mock_resp

            results = []
            t.download_finished.connect(lambda ok, val: results.append((ok, val)))
            t.run()
            self.assertEqual(len(results), 1)
            ok, val = results[0]
            self.assertFalse(ok)
            self.assertIn("SHA-256", str(val))

    def test_launch_installer_runas_fallback(self):
        """Verify launch_installer falls back to 'runas' if 'open' returns error code <= 32."""
        import sys
        from app_updater import launch_installer

        if sys.platform != "win32":
            return

        with patch("ctypes.windll.shell32.ShellExecuteW") as mock_exec:
            # First call ("open") returns 5 (access denied / elevation required)
            # Second call ("runas") returns 42 (success)
            mock_exec.side_effect = [5, 42]
            res = launch_installer("C:/fake/setup.exe")
            self.assertTrue(res)
            self.assertEqual(mock_exec.call_count, 2)
            first_verb = mock_exec.call_args_list[0][0][1]
            second_verb = mock_exec.call_args_list[1][0][1]
            self.assertEqual(first_verb, "open")
            self.assertEqual(second_verb, "runas")
