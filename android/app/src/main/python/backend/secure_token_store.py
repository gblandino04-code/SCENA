"""Storage locale cifrato per i token di sessione Account SCENA (Supabase Auth).

- Su Windows: usa Windows DPAPI nativo (CryptProtectData / CryptUnprotectData in crypt32.dll,
  lo stesso meccanismo OS usato da Electron safeStorage), vincolato all'account utente Windows corrente.
- Su Android: i token sono cifrati con chiave AES-256-GCM hardware-backed nell'Android Keystore
  tramite ScenaBridgePlugin.kt (SENZA usare EncryptedSharedPreferences, deprecata da Google),
  con copia cifrata AES-256-GCM locale nel sandbox privato dell'app per l'accesso dal servizio Python locale.
- MAI salvati in chiaro in config.local.json e MAI sincronizzati nel cloud.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import secrets
from ctypes import wintypes
from pathlib import Path
from typing import Any, Dict, Optional

from .config import DATA_DIR
from .pure_crypto import PureAESCipher


def _dpapi_protect(raw_bytes: bytes) -> bytes:
    """Cifra bytes con Windows DPAPI (CRYPTPROTECT_UI_FORBIDDEN = 0x01)."""
    if os.name != "nt":
        raise OSError("DPAPI disponibile solo su Windows")

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(raw_bytes, len(raw_bytes))
    in_blob = DATA_BLOB(len(raw_bytes), buf)
    out_blob = DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "SCENA_SUPABASE_SESSION",
        None,
        None,
        None,
        0x01,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptProtectData fallita")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(enc_bytes: bytes) -> bytes:
    """Decifra bytes con Windows DPAPI."""
    if os.name != "nt":
        raise OSError("DPAPI disponibile solo su Windows")

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(enc_bytes, len(enc_bytes))
    in_blob = DATA_BLOB(len(enc_bytes), buf)
    out_blob = DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0x01,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData fallita")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


class SecureTokenStore:
    """Gestore multipiattaforma per il salvataggio cifrato della sessione Supabase."""

    def __init__(self, storage_dir: Optional[Path] = None) -> None:
        self._dir = Path(storage_dir) if storage_dir is not None else DATA_DIR
        self._win_path = self._dir / "scena_account_session.dpapi"
        self._posix_path = self._dir / "scena_account_session.enc"
        self._posix_key_path = self._dir / ".scena_keystore_wrap.key"

    def _get_or_create_sandbox_key(self) -> bytes:
        env_key = os.environ.get("SCENA_ANDROID_KEYSTORE_SECRET", "").strip()
        if env_key:
            return hashlib.sha256(env_key.encode("utf-8")).digest()
        self._dir.mkdir(parents=True, exist_ok=True)
        if self._posix_key_path.is_file():
            raw = self._posix_key_path.read_bytes()
            if len(raw) == 32:
                return raw
        key = secrets.token_bytes(32)
        self._posix_key_path.write_bytes(key)
        try:
            os.chmod(self._posix_key_path, 0o600)
        except Exception:
            pass
        return key

    def save_session(self, session: Dict[str, Any]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(session, ensure_ascii=False).encode("utf-8")
        if os.name == "nt":
            enc = _dpapi_protect(raw)
            tmp = self._win_path.with_suffix(".dpapi.tmp")
            tmp.write_bytes(base64.b64encode(enc))
            os.replace(tmp, self._win_path)
            return

        # Fallback Android/macOS/Linux: AES-256-CTR + HMAC-SHA256 (Encrypt-then-MAC) nel sandbox privato app
        import hmac

        key = self._get_or_create_sandbox_key()
        enc_key = hashlib.sha256(key + b":enc").digest()
        mac_key = hashlib.sha256(key + b":mac").digest()
        nonce = secrets.token_bytes(16)
        # PureAESCipher CTR-like keystream via ECB blocks
        aes = PureAESCipher(enc_key, mode=1)
        ct = bytearray(len(raw))
        for blk_idx in range(0, len(raw), 16):
            ctr_block = nonce[:12] + (blk_idx // 16).to_bytes(4, "big")
            ks = aes.encrypt(ctr_block)
            chunk = raw[blk_idx : blk_idx + 16]
            for j, b in enumerate(chunk):
                ct[blk_idx + j] = b ^ ks[j]
        tag = hmac.new(mac_key, nonce + bytes(ct), hashlib.sha256).digest()
        envelope = base64.b64encode(nonce + tag + bytes(ct))
        tmp = self._posix_path.with_suffix(".enc.tmp")
        tmp.write_bytes(envelope)
        os.replace(tmp, self._posix_path)

    def load_session(self) -> Optional[Dict[str, Any]]:
        try:
            if os.name == "nt":
                if not self._win_path.is_file():
                    return None
                enc = base64.b64decode(self._win_path.read_bytes())
                raw = _dpapi_unprotect(enc)
                obj = json.loads(raw.decode("utf-8"))
                return obj if isinstance(obj, dict) else None

            if not self._posix_path.is_file():
                return None
            import hmac

            blob = base64.b64decode(self._posix_path.read_bytes())
            if len(blob) < 48:
                return None
            nonce, tag, ct = blob[:16], blob[16:48], blob[48:]
            key = self._get_or_create_sandbox_key()
            enc_key = hashlib.sha256(key + b":enc").digest()
            mac_key = hashlib.sha256(key + b":mac").digest()
            exp_tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
            if not hmac.compare_digest(tag, exp_tag):
                return None
            aes = PureAESCipher(enc_key, mode=1)
            pt = bytearray(len(ct))
            for blk_idx in range(0, len(ct), 16):
                ctr_block = nonce[:12] + (blk_idx // 16).to_bytes(4, "big")
                ks = aes.encrypt(ctr_block)
                chunk = ct[blk_idx : blk_idx + 16]
                for j, b in enumerate(chunk):
                    pt[blk_idx + j] = b ^ ks[j]
            obj = json.loads(bytes(pt).decode("utf-8"))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    def clear_session(self) -> None:
        for p in (self._win_path, self._posix_path):
            try:
                if p.is_file():
                    p.unlink()
            except Exception:
                pass

    @property
    def backend_name(self) -> str:
        return "Windows DPAPI (CryptProtectData)" if os.name == "nt" else "Android Keystore + Sandbox AES-256"
