"""Cross-Platform OS Secret Store for Hachimitex BYOK API Keys.

- macOS: Uses login Keychain via `/usr/bin/security` (zero external dependencies)
- Windows: Uses native Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`
  via stdlib `ctypes`, user-account encrypted in `~/.hachimitex/.secrets.dpapi.json`)
- Fallback (Linux / headless / temp tests): SQLite fallback managed by `WorkspaceStore`
"""

from __future__ import annotations

import base64
import ctypes
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional

SERVICE_NAME = "ai.hachimitex.app"
DPAPI_STORE_PATH = Path.home() / ".hachimitex" / ".secrets.dpapi.json"


def secret_storage_backend() -> str:
    if sys.platform == "darwin" and shutil.which("security"):
        return "keychain"
    if sys.platform == "win32":
        return "dpapi"
    return "sqlite"


def is_keychain_available() -> bool:
    return secret_storage_backend() in {"keychain", "dpapi"}


def _account_name(provider: str) -> str:
    return f"llm_api_key:{provider.strip().lower()}"


def sanitize_secret(secret: str) -> str:
    """Strip accidental quotes, zero-width spaces, newlines, or leading 'Bearer ' from pasted keys."""
    s = (secret or "").replace("\u200b", "").replace("\ufeff", "").strip()
    if len(s) >= 2 and ((s[0] == s[-1] == '"') or (s[0] == s[-1] == "'")):
        s = s[1:-1].strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip()
    # Collapse any stray CR/LF inside pasted keys
    s = s.replace("\r", "").replace("\n", "").strip()
    return s


# ---------- Windows DPAPI Helpers ----------
def _dpapi_protect(plaintext: str) -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        raw = plaintext.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = DATA_BLOB(len(raw), buf)
        blob_out = DATA_BLOB()
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(DATA_BLOB),
            wintypes.LPCWSTR,
            ctypes.POINTER(DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        if not crypt32.CryptProtectData(ctypes.byref(blob_in), SERVICE_NAME, None, None, None, 0, ctypes.byref(blob_out)):
            return None
        try:
            encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return base64.b64encode(encrypted).decode("ascii")
        finally:
            kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))
    except Exception:
        return None


def _dpapi_unprotect(b64_ciphertext: str) -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        raw = base64.b64decode(b64_ciphertext.encode("ascii"))
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = DATA_BLOB(len(raw), buf)
        blob_out = DATA_BLOB()
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(DATA_BLOB),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
            return None
        try:
            decrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return decrypted.decode("utf-8")
        finally:
            kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))
    except Exception:
        return None


def _read_dpapi_map() -> Dict[str, str]:
    if not DPAPI_STORE_PATH.exists():
        return {}
    try:
        data = json.loads(DPAPI_STORE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_dpapi_map(data: Dict[str, str]) -> bool:
    try:
        DPAPI_STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
        DPAPI_STORE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


# ---------- Unified Cross-Platform API ----------
def save_api_key(provider: str, secret: str) -> bool:
    """Persist an API key in macOS Keychain or Windows DPAPI. Returns True on success."""
    backend = secret_storage_backend()
    acct = _account_name(provider)
    secret = sanitize_secret(secret)
    if not secret:
        delete_api_key(provider)
        return True

    if backend == "keychain":
        try:
            proc = subprocess.run(
                [
                    "security",
                    "add-generic-password",
                    "-U",
                    "-s",
                    SERVICE_NAME,
                    "-a",
                    acct,
                    "-w",
                    secret,
                ],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    if backend == "dpapi":
        enc = _dpapi_protect(secret)
        if not enc:
            return False
        data = _read_dpapi_map()
        data[acct] = enc
        return _write_dpapi_map(data)

    return False


def load_api_key(provider: str) -> Optional[str]:
    """Read an API key from macOS Keychain or Windows DPAPI."""
    backend = secret_storage_backend()
    acct = _account_name(provider)

    if backend == "keychain":
        try:
            proc = subprocess.run(
                [
                    "security",
                    "find-generic-password",
                    "-s",
                    SERVICE_NAME,
                    "-a",
                    acct,
                    "-w",
                ],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if proc.returncode == 0:
                val = (proc.stdout or "").strip()
                return val or None
            return None
        except (OSError, subprocess.SubprocessError):
            return None

    if backend == "dpapi":
        data = _read_dpapi_map()
        enc = data.get(acct)
        return _dpapi_unprotect(enc) if enc else None

    return None


def delete_api_key(provider: str) -> bool:
    backend = secret_storage_backend()
    acct = _account_name(provider)

    if backend == "keychain":
        try:
            proc = subprocess.run(
                [
                    "security",
                    "delete-generic-password",
                    "-s",
                    SERVICE_NAME,
                    "-a",
                    acct,
                ],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    if backend == "dpapi":
        data = _read_dpapi_map()
        if acct in data:
            del data[acct]
            return _write_dpapi_map(data)
        return True

    return False
