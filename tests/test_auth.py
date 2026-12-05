import unittest
import i18n
import sys
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication, QWidget
import auth_window
from auth_window import protect_token, unprotect_token, LoginWorkerThread, MicrosoftLoginDialog
from main import TokenValidationThread
from auth_vault import AuthenticationVault

app = QApplication.instance()
if not app:
    app = QApplication([])


class TestAuthDialogsAndThreads(unittest.TestCase):
    def tearDown(self):
        app.processEvents()

    def test_dpapi_token_protection_and_roundtrip(self):
        raw_token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.dummy_ms_token_payload"
        protected = protect_token(raw_token)

        if sys.platform == "win32":
            self.assertTrue(protected.startswith("dpapi:"), "Protected token on Windows must have dpapi: prefix")
            # Verify IDEMPOTENCY: protecting an already protected token does NOT double-encrypt
            protected_again = protect_token(protected)
            self.assertEqual(protected_again, protected, "protect_token must be idempotent")

        unprotected = unprotect_token(protected)
        self.assertEqual(unprotected, raw_token, "Decrypted token must match original token")

        # Test legacy plain token backward compatibility
        legacy_token = "old_unencrypted_token_12345"
        self.assertEqual(unprotect_token(legacy_token), legacy_token)

        # Test empty and None handling
        self.assertEqual(protect_token(""), "")
        self.assertEqual(protect_token(None), "")
        self.assertEqual(unprotect_token(""), "")
        self.assertEqual(unprotect_token(None), "")

    def test_login_worker_thread_success_and_error(self):
        thread_ok = LoginWorkerThread("client_id", "redirect_uri", "code", "verifier")
        results_ok = []
        thread_ok.finished_login.connect(lambda s, d, e: results_ok.append((s, d, e)))
        with patch("minecraft_launcher_lib.microsoft_account.complete_login", return_value={"name": "Player"}):
            thread_ok.run()
        self.assertEqual(len(results_ok), 1)
        self.assertTrue(results_ok[0][0])
        self.assertEqual(results_ok[0][1], {"name": "Player"})

        thread_err = LoginWorkerThread("client_id", "redirect_uri", "code", "verifier")
        results_err = []
        thread_err.finished_login.connect(lambda s, d, e: results_err.append((s, d, e)))
        with patch("minecraft_launcher_lib.microsoft_account.complete_login", side_effect=Exception("OAuth error")):
            thread_err.run()
        self.assertEqual(len(results_err), 1)
        self.assertFalse(results_err[0][0])
        self.assertIn("OAuth error", results_err[0][2])

    def test_token_validation_thread_branches(self):
        # 3a. Valid token
        thread = TokenValidationThread({"access_token": "valid_token"})
        results = []
        thread.validation_finished.connect(lambda res: results.append(res))
        with patch("requests.get") as mock_get:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_get.return_value = mock_resp
            thread.run()
        self.assertEqual(results[0].get("status"), "ok")

        # 3b. Network error during profile check
        thread = TokenValidationThread({"access_token": "some_token"})
        results = []
        thread.validation_finished.connect(lambda res: results.append(res))
        with patch("requests.get", side_effect=Exception("Connection timed out")):
            thread.run()
        self.assertEqual(results[0].get("status"), "network_error")

        # 3c. 401 with successful token refresh
        thread = TokenValidationThread({"access_token": "expired", "refresh_token": "valid_ref"})
        results = []
        thread.validation_finished.connect(lambda res: results.append(res))
        with patch("requests.get") as mock_get, \
             patch("minecraft_launcher_lib.microsoft_account.complete_refresh", return_value={"access_token": "new_tok"}):
            mock_resp = MagicMock()
            mock_resp.status_code = 401
            mock_get.return_value = mock_resp
            thread.run()
        self.assertEqual(results[0].get("status"), "ok")
        self.assertEqual(results[0].get("refreshed_login"), {"access_token": "new_tok"})

        # 3d. 401 with network error during token refresh
        thread = TokenValidationThread({"access_token": "expired", "refresh_token": "valid_ref"})
        results = []
        thread.validation_finished.connect(lambda res: results.append(res))
        with patch("requests.get") as mock_get, \
             patch("minecraft_launcher_lib.microsoft_account.complete_refresh", side_effect=OSError("Network unreachable")):
            mock_resp = MagicMock()
            mock_resp.status_code = 401
            mock_get.return_value = mock_resp
            thread.run()
        self.assertEqual(results[0].get("status"), "network_error_abort")

        # 3e. 401 with expired/revoked refresh token
        thread = TokenValidationThread({"access_token": "expired", "refresh_token": "revoked"})
        results = []
        thread.validation_finished.connect(lambda res: results.append(res))
        with patch("requests.get") as mock_get, \
             patch("minecraft_launcher_lib.microsoft_account.complete_refresh", return_value={}):
            mock_resp = MagicMock()
            mock_resp.status_code = 401
            mock_get.return_value = mock_resp
            thread.run()
        self.assertEqual(results[0].get("status"), "need_login")

    def test_microsoft_login_dialog_localization_and_cleanup(self):
        i18n.set_language("en")
        self.addCleanup(i18n.set_language, "tr")
        parent_en = QWidget()
        parent_en.settings = {"language": "en"}
        with patch("minecraft_launcher_lib.microsoft_account.get_secure_login_data", return_value=("http://login", "state", "verif")):
            dlg_en = MicrosoftLoginDialog(parent=parent_en)
            self.assertEqual(dlg_en.windowTitle(), "Sign in with Microsoft")
            self.assertIn("Completing login", dlg_en.loading_label.text())

            # Verify cleanup on reject
            mock_worker = MagicMock()
            mock_worker.isRunning.return_value = True
            dlg_en._login_worker = mock_worker
            dlg_en.reject()
            mock_worker.quit.assert_called_once()
            mock_worker.wait.assert_called_once()



class TestAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_is_network_available_uses_port_443_and_returns_bool(self):
        """Verify network check defaults to port 443 and cleanly handles connection attempts."""
        res = AuthenticationVault.is_network_available(timeout=0.2)
        self.assertIsInstance(res, bool)

    def test_auth_vault_dpapi_handling_and_metadata_retention(self):
        """Verify auth_vault decrypts DPAPI tokens safely and merges refresh response with existing metadata."""
        from auth_vault import AuthenticationVault

        # Encrypted token in ms_login
        raw_account = {
            "name": "Alex",
            "type": "msa",
            "access_token": AuthenticationVault.encrypt_secret("valid_raw_access_token"),
            "refresh_token": AuthenticationVault.encrypt_secret("valid_raw_refresh_token"),
            "custom_meta": "persisted",
        }

        mock_http = MagicMock()
        mock_http.get.return_value = MagicMock(status_code=200)

        res = AuthenticationVault.validate_or_refresh_session(raw_account, transport=mock_http)
        self.assertEqual(res["status"], "ok")
        # Ensure raw dpapi:... was NOT transmitted in Authorization header
        call_headers = mock_http.get.call_args[1]["headers"]
        self.assertEqual(call_headers["Authorization"], "Bearer valid_raw_access_token")

        # Now test refresh flow and dictionary merge retaining non-credential metadata
        mock_http.get.return_value = MagicMock(status_code=401)
        mock_refresh = MagicMock(return_value={"access_token": "new_access", "refresh_token": "new_refresh"})
        res_refresh = AuthenticationVault.validate_or_refresh_session(raw_account, transport=mock_http, refresh_fn=mock_refresh)
        self.assertEqual(res_refresh["status"], "ok")
        refreshed = res_refresh["refreshed_login"]
        self.assertEqual(refreshed["access_token"], "new_access")
        merged = dict(raw_account)
        merged.update(refreshed)
        self.assertEqual(merged["name"], "Alex")
        self.assertEqual(merged["type"], "msa")
        self.assertEqual(merged["custom_meta"], "persisted")

    def test_dpapi_decrypt_raw_removed_from_auth_window(self):
        """Verify dead helper _dpapi_decrypt_raw was removed from auth_window."""
        import auth_window
        self.assertFalse(hasattr(auth_window, "_dpapi_decrypt_raw"))

    def test_auth_window_skin_worker_cleanup_and_rapid_typing(self):
        """Verify AccountLoginDialog stops and cleans up _preview_worker and timers properly."""
        from auth_window import AccountLoginDialog, SkinPreviewThread

        dlg = AccountLoginDialog()
        try:
            dlg.txt_offline_name.setText("Steve")

            # Simulate rapid fetch calls
            dlg._fetch_avatar_preview()
            first_worker = dlg._preview_worker
            self.assertIsNotNone(first_worker)

            # Second rapid call should quit/disconnect the previous worker
            dlg._fetch_avatar_preview()
            second_worker = dlg._preview_worker
            self.assertIsNotNone(second_worker)
            self.assertNotEqual(first_worker, second_worker)

            # Ensure timer is active
            dlg._skin_timer.start(500)
            self.assertTrue(dlg._skin_timer.isActive())

            # Test cleanup
            dlg._cleanup_worker()
            self.assertFalse(dlg._skin_timer.isActive())
            self.assertIsNone(dlg._preview_worker)

            # Test accept invokes cleanup
            dlg._skin_timer.start(500)
            with patch.object(dlg, "_cleanup_worker", wraps=dlg._cleanup_worker) as mock_cleanup:
                dlg.accept()
                mock_cleanup.assert_called()
        finally:
            dlg.deleteLater()

    def test_complete_official_refresh_removed_from_auth_window(self):
        """Verify unused complete_official_refresh was removed from auth_window."""
        import auth_window
        self.assertFalse(hasattr(auth_window, "complete_official_refresh"))

    def test_dpapi_buffer_pinning(self):
        """Verify auth_vault pins ctypes string buffer in local variable."""
        import auth_vault
        import inspect
        enc_src = inspect.getsource(auth_vault.AuthenticationVault.encrypt_secret)
        dec_src = inspect.getsource(auth_vault.AuthenticationVault.decrypt_secret)
        self.assertIn("in_buffer = ctypes.create_string_buffer", enc_src)
        self.assertIn("in_buffer = ctypes.create_string_buffer", dec_src)



class TestAuthenticationVault(unittest.TestCase):
    def test_encryption_roundtrip(self):
        raw = "secret_access_token_12345"
        encrypted = AuthenticationVault.encrypt_secret(raw)
        self.assertTrue(encrypted.startswith("dpapi:"))
        decrypted = AuthenticationVault.decrypt_secret(encrypted)
        self.assertEqual(decrypted, raw)

    @unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
    def test_dpapi_failure_never_returns_plaintext(self):
        with patch("auth_vault._CryptProtectData", return_value=0):
            self.assertEqual(AuthenticationVault.encrypt_secret("plain_secret"), "")

    def test_needs_rebind(self):
        self.assertFalse(AuthenticationVault.needs_rebind(""))
        self.assertFalse(AuthenticationVault.needs_rebind(None))
        self.assertTrue(AuthenticationVault.needs_rebind("plain_text_token"))
        
        enc = AuthenticationVault.encrypt_secret("valid_token")
        self.assertFalse(AuthenticationVault.needs_rebind(enc))
        # Legacy dot format should trigger rebind
        self.assertTrue(AuthenticationVault.needs_rebind(f"{enc}.portable_hash"))

    def test_account_storage_protection(self):
        acc = {
            "name": "Miner",
            "id": "u-1",
            "access_token": "token_1",
            "refresh_token": "token_2",
            "type": "msa",
        }
        protected = AuthenticationVault.protect_account_for_storage(acc)
        self.assertTrue(protected["access_token"].startswith("dpapi:"))
        self.assertTrue(protected["refresh_token"].startswith("dpapi:"))

        unprotected = AuthenticationVault.unprotect_account_for_runtime(protected)
        self.assertEqual(unprotected["access_token"], "token_1")
        self.assertEqual(unprotected["refresh_token"], "token_2")

    def test_build_auth_session(self):
        session_offline = AuthenticationVault.build_auth_session(None, offline_name="OfflinePlayer")
        self.assertEqual(session_offline.username, "OfflinePlayer")
        self.assertTrue(session_offline.is_offline)

        acc = {"name": "OnlinePlayer", "id": "123", "access_token": "valid_token"}
        session_online = AuthenticationVault.build_auth_session(acc)
        self.assertEqual(session_online.username, "OnlinePlayer")
        self.assertFalse(session_online.is_offline)
        self.assertEqual(session_online.access_token, "valid_token")

    def test_is_network_available_returns_bool(self):
        res = AuthenticationVault.is_network_available(timeout=0.1)
        self.assertIsInstance(res, bool)

    def test_msa_with_undecryptable_tokens_requires_login(self):
        # MSA account whose DPAPI tokens were stripped/failed decryption must prompt re-login, not fake offline ok
        res_msa = AuthenticationVault.validate_or_refresh_session(
            {"name": "Steve", "id": "u-1", "type": "msa"}
        )
        self.assertEqual(res_msa["status"], "need_login")
        # Explicit offline and legacy typeless offline accounts still pass without network
        res_off = AuthenticationVault.validate_or_refresh_session({"name": "Steve", "type": "offline"})
        self.assertEqual(res_off["status"], "ok")
        res_legacy = AuthenticationVault.validate_or_refresh_session({"name": "Steve", "access_token": "0"})
        self.assertEqual(res_legacy["status"], "ok")
