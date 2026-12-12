"""AES-256-GCM authenticated encryption for database snapshots and sensitive data.

Keys are NEVER stored in GitHub. They come exclusively from environment variables.

DATABASE_ENCRYPTION_KEY may be:
- base64 encoding of exactly 32 raw bytes, OR
- any passphrase/string (hashed with SHA-256 to 32 bytes)
"""

from __future__ import annotations

import base64
import hashlib
import os
import struct
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class EncryptionError(Exception):
    """Raised when encryption or decryption fails."""


def _normalize_key(key_input: str) -> bytes:
    """Turn env value into exactly 32 bytes for AES-256."""
    if not key_input or not str(key_input).strip():
        return hashlib.sha256(b"INSECURE_DEFAULT_CHANGE_ME").digest()

    raw = str(key_input).strip()

    try:
        decoded = base64.b64decode(raw, validate=False)
        if len(decoded) == 32:
            return decoded
        if len(decoded) > 0:
            return hashlib.sha256(decoded).digest()
    except Exception:
        pass

    try:
        if len(raw) == 64:
            return bytes.fromhex(raw)
    except Exception:
        pass

    return hashlib.sha256(raw.encode("utf-8")).digest()


class AESGCMEncryptor:
    NONCE_SIZE = 12
    KEY_SIZE = 32
    VERSION = 1
    HEADER = b"TAE1"

    def __init__(self, key_b64: str):
        key = _normalize_key(key_b64)
        if len(key) != self.KEY_SIZE:
            raise EncryptionError(
                f"Encryption key must be {self.KEY_SIZE} bytes (got {len(key)})"
            )
        self._aesgcm = AESGCM(key)
        self._key = key

    @classmethod
    def generate_key(cls) -> str:
        return base64.b64encode(os.urandom(cls.KEY_SIZE)).decode("ascii")

    def encrypt(self, plaintext: bytes, associated_data: Optional[bytes] = None) -> bytes:
        nonce = os.urandom(self.NONCE_SIZE)
        ciphertext = self._aesgcm.encrypt(nonce, plaintext, associated_data)
        header = self.HEADER + struct.pack("BB", self.VERSION, self.NONCE_SIZE)
        return header + nonce + ciphertext

    def decrypt(self, blob: bytes, associated_data: Optional[bytes] = None) -> bytes:
        if len(blob) < 6 + self.NONCE_SIZE + 16:
            raise EncryptionError("Ciphertext too short")
        if blob[:4] != self.HEADER:
            raise EncryptionError("Invalid encryption header / magic")
        version, nonce_len = struct.unpack("BB", blob[4:6])
        if version != self.VERSION:
            raise EncryptionError(f"Unsupported encryption version: {version}")
        if nonce_len != self.NONCE_SIZE:
            raise EncryptionError(f"Unexpected nonce length: {nonce_len}")
        offset = 6
        nonce = blob[offset : offset + nonce_len]
        ciphertext = blob[offset + nonce_len :]
        try:
            return self._aesgcm.decrypt(nonce, ciphertext, associated_data)
        except Exception as exc:
            raise EncryptionError("Decryption failed – wrong key or tampered data") from exc

    def encrypt_string(self, text: str, associated_data: Optional[bytes] = None) -> str:
        return base64.b64encode(
            self.encrypt(text.encode("utf-8"), associated_data)
        ).decode("ascii")

    def decrypt_string(self, b64_blob: str, associated_data: Optional[bytes] = None) -> str:
        return self.decrypt(base64.b64decode(b64_blob), associated_data).decode("utf-8")

    def encrypt_json(self, data, associated_data: Optional[bytes] = None) -> bytes:
        import orjson
        return self.encrypt(orjson.dumps(data), associated_data)

    def decrypt_json(self, blob: bytes, associated_data: Optional[bytes] = None):
        import orjson
        return orjson.loads(self.decrypt(blob, associated_data))


def get_encryptor(key_b64: Optional[str] = None) -> AESGCMEncryptor:
    if key_b64 is None:
        from app.core.config import get_settings
        key_b64 = get_settings().database_encryption_key or ""
    return AESGCMEncryptor(key_b64)
