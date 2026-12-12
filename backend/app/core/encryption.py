"""AES-256-GCM authenticated encryption for database snapshots and sensitive data.

Keys are NEVER stored in GitHub. They come exclusively from environment variables.
"""

from __future__ import annotations

import base64
import os
import struct
from typing import Optional, Tuple

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class EncryptionError(Exception):
    """Raised when encryption or decryption fails."""


class AESGCMEncryptor:
    """AES-256-GCM encryptor/decryptor.

    Format of encrypted blob:
        nonce (12 bytes) + ciphertext + tag (16 bytes)
    When stored as files we also prefix a small header for versioning.
    """

    NONCE_SIZE = 12
    KEY_SIZE = 32
    VERSION = 1
    HEADER = b"TAE1"  # Telegram Automation Encrypted v1

    def __init__(self, key_b64: str):
        try:
            key = base64.b64decode(key_b64)
        except Exception as exc:
            raise EncryptionError("Invalid base64 encryption key") from exc

        if len(key) != self.KEY_SIZE:
            raise EncryptionError(
                f"Encryption key must be {self.KEY_SIZE} bytes (got {len(key)})"
            )
        self._aesgcm = AESGCM(key)
        self._key = key

    @classmethod
    def generate_key(cls) -> str:
        """Generate a new random 32-byte key and return it as base64."""
        return base64.b64encode(os.urandom(cls.KEY_SIZE)).decode("ascii")

    def encrypt(self, plaintext: bytes, associated_data: Optional[bytes] = None) -> bytes:
        """Encrypt plaintext. Returns header + nonce + ciphertext+tag."""
        nonce = os.urandom(self.NONCE_SIZE)
        ciphertext = self._aesgcm.encrypt(nonce, plaintext, associated_data)
        # header (4) + version (1) + nonce_len (1) + nonce + ciphertext
        header = self.HEADER + struct.pack("BB", self.VERSION, self.NONCE_SIZE)
        return header + nonce + ciphertext

    def decrypt(self, blob: bytes, associated_data: Optional[bytes] = None) -> bytes:
        """Decrypt a blob produced by encrypt()."""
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
        """Encrypt a UTF-8 string and return base64."""
        return base64.b64encode(self.encrypt(text.encode("utf-8"), associated_data)).decode(
            "ascii"
        )

    def decrypt_string(self, b64_blob: str, associated_data: Optional[bytes] = None) -> str:
        """Decrypt a base64 string produced by encrypt_string()."""
        return self.decrypt(base64.b64decode(b64_blob), associated_data).decode("utf-8")

    def encrypt_json(self, data: dict | list, associated_data: Optional[bytes] = None) -> bytes:
        """Serialize to JSON (orjson preferred) and encrypt."""
        import orjson

        return self.encrypt(orjson.dumps(data), associated_data)

    def decrypt_json(self, blob: bytes, associated_data: Optional[bytes] = None) -> dict | list:
        """Decrypt and parse JSON."""
        import orjson

        return orjson.loads(self.decrypt(blob, associated_data))


def get_encryptor(key_b64: Optional[str] = None) -> AESGCMEncryptor:
    """Factory that uses settings if no key is supplied."""
    if key_b64 is None:
        from app.core.config import get_settings

        key_b64 = get_settings().database_encryption_key
    return AESGCMEncryptor(key_b64)
