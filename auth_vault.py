from __future__ import annotations

import base64
import os
import socket
from typing import Any, Optional

from i18n import tx
from net import requests

# DPAPI Windows native protection
_DPAPI_AVAILABLE = False
if os.name == "nt":
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_byte)),
            ]

        _CryptProtectData = ctypes.windll.crypt32.CryptProtectData
        _CryptUnprotectData = ctypes.windll.crypt32.CryptUnprotectData
        _LocalFree = ctypes.windll.kernel32.LocalFree
        _DPAPI_AVAILABLE = True
    except Exception:
        _DPAPI_AVAILABLE = False


# Sign-in with the official launcher's own id: the user types a short code on microsoft.com, nothing is copied back.
CLIENT_ID = "00000000402b5328"
_SCOPE = "service::user.auth.xboxlive.com::MBI_SSL"
_DEVICE_CODE_URL = "https://login.live.com/oauth20_connect.srf"
_TOKEN_URL = "https://login.live.com/oauth20_token.srf"


class LoginError(Exception):
    """Microsoft, Xbox or Minecraft refused the account; the text is shown to the user."""


def _checked(response):
    """Server trouble is a network problem (requests.HTTPError), not a refused account."""
    if response.status_code == 429 or response.status_code >= 500:
        response.raise_for_status()
    return response


def request_device_code() -> dict:
    """{user_code, device_code, verification_uri, interval, expires_in}"""
    r = _checked(requests.post(_DEVICE_CODE_URL, timeout=15, data={
        "client_id": CLIENT_ID, "scope": _SCOPE, "response_type": "device_code"}))
    r.raise_for_status()
    return r.json()


def poll_device_code(device_code: str) -> tuple[Optional[dict], str]:
    """(tokens, "") once the user signed in, else (None, error), e.g. "authorization_pending"."""
    r = _checked(requests.post(_TOKEN_URL, timeout=15, data={
        "client_id": CLIENT_ID, "device_code": device_code,
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}))
    data = r.json()
    return (data, "") if "access_token" in data else (None, str(data.get("error") or f"HTTP {r.status_code}"))


def refresh_login(refresh_token: str) -> dict:
    """New account data from a stored Microsoft refresh token."""
    r = _checked(requests.post(_TOKEN_URL, timeout=15, data={
        "client_id": CLIENT_ID, "scope": _SCOPE, "grant_type": "refresh_token", "refresh_token": refresh_token}))
    tokens = r.json()
    if "access_token" not in tokens:
        raise LoginError(str(tokens.get("error") or f"HTTP {r.status_code}"))
    return complete_login({"refresh_token": refresh_token, **tokens})


def _xsts_error(code: Any, lang: Optional[str]) -> str:
    if code == 2148916233:
        return tx("This Microsoft account has no Xbox profile. Create one at xbox.com, then try again.",
                  "Bu Microsoft hesabının Xbox profili yok. xbox.com adresinden oluşturup tekrar deneyin.", lang)
    if code == 2148916235:
        return tx("Xbox Live is not available in this account's country.", "Xbox Live bu hesabın ülkesinde kullanılamıyor.", lang)
    if code in (2148916236, 2148916237):
        return tx("This account needs adult verification on xbox.com.", "Bu hesap için xbox.com üzerinde yetişkin doğrulaması gerekiyor.", lang)
    if code == 2148916238:
        return tx("This is a child account; an adult must add it to a Microsoft family first.",
                  "Bu bir çocuk hesabı; önce bir yetişkinin onu Microsoft ailesine eklemesi gerekiyor.", lang)
    return tx(f"Xbox refused the sign-in ({code}).", f"Xbox girişi reddetti ({code}).", lang)


def complete_login(tokens: dict, lang: Optional[str] = None) -> dict:
    """Microsoft tokens -> Xbox Live -> XSTS -> Minecraft -> account data (profile + tokens)."""
    json_headers = {"Accept": "application/json"}
    # The ticket prefix depends on how the token was issued ("t=" for launcher ids, "d=" for Azure apps, or none);
    # a wrong one only answers 400/401.
    for prefix in ("t=", "d=", ""):
        r = _checked(requests.post("https://user.auth.xboxlive.com/user/authenticate", timeout=15, headers=json_headers, json={
            "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com",
                           "RpsTicket": prefix + tokens["access_token"]},
            "RelyingParty": "http://auth.xboxlive.com", "TokenType": "JWT"}))
        if r.status_code == 200:
            break
    else:
        raise LoginError(tx(f"Xbox Live refused the sign-in (HTTP {r.status_code}).",
                            f"Xbox Live girişi reddetti (HTTP {r.status_code}).", lang))
    xbl = r.json()

    r = _checked(requests.post("https://xsts.auth.xboxlive.com/xsts/authorize", timeout=15, headers=json_headers, json={
        "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl["Token"]]},
        "RelyingParty": "rp://api.minecraftservices.com/", "TokenType": "JWT"}))
    if r.status_code != 200:
        try:
            code = r.json().get("XErr")
        except ValueError:
            code = None
        raise LoginError(_xsts_error(code or f"HTTP {r.status_code}", lang))
    userhash = xbl["DisplayClaims"]["xui"][0]["uhs"]

    r = _checked(requests.post("https://api.minecraftservices.com/authentication/login_with_xbox", timeout=15,
                               json={"identityToken": f"XBL3.0 x={userhash};{r.json()['Token']}"}))
    if r.status_code != 200:
        raise LoginError(tx(f"Minecraft refused the sign-in (HTTP {r.status_code}).",
                            f"Minecraft girişi reddetti (HTTP {r.status_code}).", lang))
    mc_token = r.json()["access_token"]

    r = _checked(requests.get("https://api.minecraftservices.com/minecraft/profile", timeout=15,
                              headers={"Authorization": f"Bearer {mc_token}"}))
    if r.status_code != 200:
        raise LoginError(tx("This account has no Minecraft: Java Edition profile. Buy the game, or with Game Pass open the "
                            "official launcher once and choose a player name.",
                            "Bu hesapta Minecraft: Java Edition profili yok. Oyunu satın alın veya Game Pass kullanıyorsanız "
                            "resmi başlatıcıyı bir kez açıp oyuncu adı seçin.", lang))
    return {**r.json(), "type": "ms", "access_token": mc_token, "refresh_token": tokens.get("refresh_token")}


def upload_skin(access_token: str, png: bytes, variant: str, lang: Optional[str] = None) -> None:
    """Replace the account's skin; variant is "classic" or "slim" (arm width)."""
    r = _checked(requests.post("https://api.minecraftservices.com/minecraft/profile/skins", timeout=30,
                               headers={"Authorization": f"Bearer {access_token}"},
                               data={"variant": variant}, files={"file": ("skin.png", png, "image/png")}))
    if r.status_code != 200:
        try:
            reason = r.json().get("errorMessage")
        except (ValueError, AttributeError):
            reason = None
        reason = reason or f"HTTP {r.status_code}"
        raise LoginError(tx(f"Minecraft refused the skin ({reason}).", f"Minecraft skini reddetti ({reason}).", lang))


class AuthenticationVault:
    """
    Deep module encapsulating credential encryption (Windows DPAPI),
    fast offline connectivity probing, and token preparation for game launch.
    Hides cryptographic blobs and HTTP timeout resilience behind clean entry points.
    """

    DPAPI_PREFIX = "dpapi:"

    @classmethod
    def is_network_available(cls, host: str = "1.1.1.1", port: int = 443, timeout: float = 1.2) -> bool:
        """Fast non-blocking connectivity check to avoid HTTP timeout lags when offline."""
        targets = [(host, port), (host, 53)]
        if host != "8.8.8.8":
            targets.append(("8.8.8.8", 53))
        for target_host, target_port in targets:
            try:
                with socket.create_connection((target_host, target_port), timeout=timeout):
                    return True
            except Exception:
                continue
        return False

    @classmethod
    def needs_rebind(cls, data: str) -> bool:
        """Returns True if token is plaintext, contains a legacy portable suffix, or its DPAPI layer cannot be decrypted."""
        if not data or not isinstance(data, str):
            return False
        if not data.startswith(cls.DPAPI_PREFIX):
            return True
        b64_part, sep, _ = data[len(cls.DPAPI_PREFIX):].partition(".")
        if sep:
            return True
        if _DPAPI_AVAILABLE and not cls.decrypt_secret(data):
            return True
        return False

    @classmethod
    def encrypt_secret(cls, secret_text: str) -> str:
        """Encrypt a secret string using Windows DPAPI (tied to current Windows user login)."""
        if not secret_text:
            return ""
        if secret_text.startswith(cls.DPAPI_PREFIX):
            b64_part, sep, _ = secret_text[len(cls.DPAPI_PREFIX):].partition(".")
            if not sep and (not _DPAPI_AVAILABLE or cls.decrypt_secret(secret_text) != ""):
                return secret_text
            decrypted = cls.decrypt_secret(secret_text)
            if not decrypted:
                return f"{cls.DPAPI_PREFIX}{b64_part}" if b64_part else ""
            secret_text = decrypted

        if not _DPAPI_AVAILABLE:
            return f"{cls.DPAPI_PREFIX}{base64.b64encode(secret_text.encode('utf-8')).decode('ascii')}"

        try:
            raw_bytes = secret_text.encode("utf-8")
            in_buffer = ctypes.create_string_buffer(raw_bytes)
            blob_in = DATA_BLOB(len(raw_bytes), ctypes.cast(in_buffer, ctypes.POINTER(ctypes.c_byte)))
            blob_out = DATA_BLOB()

            if _CryptProtectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
                try:
                    encrypted_bytes = ctypes.string_at(blob_out.pbData, blob_out.cbData)
                    b64 = base64.b64encode(encrypted_bytes).decode("ascii")
                    return f"{cls.DPAPI_PREFIX}{b64}"
                finally:
                    _LocalFree(blob_out.pbData)
        except Exception:
            pass

        # Never persist the token in plaintext; the user signs in again instead.
        return ""

    @classmethod
    def decrypt_secret(cls, cipher_text: str) -> str:
        """Decrypt a DPAPI-encrypted string back to plaintext."""
        if not cipher_text:
            return ""
        if not cipher_text.startswith(cls.DPAPI_PREFIX):
            return cipher_text

        b64_part, _, _ = cipher_text[len(cls.DPAPI_PREFIX):].partition(".")
        if not _DPAPI_AVAILABLE:
            try:
                return base64.b64decode(b64_part).decode("utf-8")
            except Exception:
                return ""

        try:
            encrypted_bytes = base64.b64decode(b64_part)
            in_buffer = ctypes.create_string_buffer(encrypted_bytes)
            blob_in = DATA_BLOB(len(encrypted_bytes), ctypes.cast(in_buffer, ctypes.POINTER(ctypes.c_byte)))
            blob_out = DATA_BLOB()

            if _CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
                try:
                    decrypted_bytes = ctypes.string_at(blob_out.pbData, blob_out.cbData)
                    return decrypted_bytes.decode("utf-8", errors="replace")
                finally:
                    _LocalFree(blob_out.pbData)
        except Exception:
            pass

        return ""

    @classmethod
    def unprotect_account_for_runtime(cls, account_data: Optional[dict]) -> Optional[dict]:
        """Return a copy of account dict with DPAPI tokens decrypted for runtime use."""
        if not account_data or not isinstance(account_data, dict):
            return account_data

        copied = dict(account_data)
        for key in ("access_token", "refresh_token"):
            if copied.get(key):
                copied[key] = cls.decrypt_secret(str(copied[key]))
        return copied

    @classmethod
    def validate_or_refresh_session(
        cls,
        ms_login: Optional[dict],
        transport: Any = None,
        refresh_fn: Any = refresh_login,
    ) -> dict[str, Any]:
        """Validate an existing Microsoft session token or silently refresh it.

        Returns a structured dict with keys:
          - status: 'ok' | 'network_error' | 'network_error_abort' | 'need_login'
          - new_data / refreshed_login: refreshed account dict or None
          - error_msg: human-readable network/API error string
        """
        login_dict = cls.unprotect_account_for_runtime(ms_login) or {}
        # Offline accounts are always immediately valid without network validation.
        # Only treat missing tokens as offline when account type is explicitly "offline" or unset (legacy).
        acct_type = login_dict.get("type")
        is_legacy_offline = (
            not acct_type
            and login_dict.get("name")
            and not login_dict.get("refresh_token")
            and login_dict.get("access_token") in ("0", "", None)
        )
        if acct_type == "offline" or is_legacy_offline:
            return {"status": "ok", "new_data": None, "refreshed_login": None, "error_msg": ""}

        token = login_dict.get("access_token", "")
        http = transport
        if http is None:
            http = requests

        if token:
            try:
                resp = http.get(
                    "https://api.minecraftservices.com/minecraft/profile",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=5,
                )
                if resp.status_code == 200:
                    return {"status": "ok", "new_data": None, "refreshed_login": None, "error_msg": ""}
                elif resp.status_code != 401:
                    return {
                        "status": "network_error",
                        "new_data": None,
                        "refreshed_login": None,
                        "error_msg": f"HTTP {resp.status_code}",
                    }
            except Exception as e:
                return {
                    "status": "network_error",
                    "new_data": None,
                    "refreshed_login": None,
                    "error_msg": str(e),
                }

        refresh_token = login_dict.get("refresh_token")
        if refresh_token:
            try:
                new_login_data = refresh_fn(refresh_token)
                if new_login_data and "access_token" in new_login_data:
                    return {
                        "status": "ok",
                        "new_data": new_login_data,
                        "refreshed_login": new_login_data,
                        "error_msg": "",
                    }
            except Exception as e:
                err_str = str(e).lower()
                is_net_err = isinstance(e, (OSError, IOError))
                if not is_net_err:
                    is_net_err = isinstance(e, requests.exceptions.RequestException)
                if is_net_err or any(
                    kw in err_str
                    for kw in [
                        "connection",
                        "timeout",
                        "network",
                        "getaddrinfo",
                        "max retries",
                        "disconnected",
                        "reset",
                        "abort",
                        "unreachable",
                    ]
                ):
                    return {
                        "status": "network_error_abort",
                        "new_data": None,
                        "refreshed_login": None,
                        "error_msg": str(e),
                    }

        return {"status": "need_login", "new_data": None, "refreshed_login": None, "error_msg": ""}


DEFAULT_AUTH_VAULT = AuthenticationVault()

