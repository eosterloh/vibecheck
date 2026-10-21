"""AES-256-GCM blobs. The key is SECRET_BOX_KEY (base64, 32 bytes) and is never written next to the ciphertext."""

from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import NotConfigured


def load_key(raw: str | None = None) -> bytes:
    value = raw if raw is not None else os.environ.get("SECRET_BOX_KEY")
    if not value:
        raise NotConfigured(
            "SECRET_BOX_KEY is not set. See SETUP.md. Generate 32 random bytes, base64-encoded."
        )
    try:
        key = base64.b64decode(value)
    except Exception as exc:
        raise NotConfigured("SECRET_BOX_KEY is not valid base64") from exc
    if len(key) != 32:
        raise NotConfigured("SECRET_BOX_KEY must decode to 32 bytes")
    return key


def encrypt(plaintext: str, key: bytes, *, nonce: bytes | None = None) -> str:
    fresh = nonce if nonce is not None else os.urandom(12)
    if len(fresh) != 12:
        raise ValueError("nonce must be 12 bytes")
    blob = fresh + AESGCM(key).encrypt(fresh, plaintext.encode(), None)
    return base64.b64encode(blob).decode()


def decrypt(token: str, key: bytes) -> str:
    raw = base64.b64decode(token)
    if len(raw) < 12 + 16:
        raise ValueError("ciphertext is too short")
    nonce, body = raw[:12], raw[12:]
    return AESGCM(key).decrypt(nonce, body, None).decode()
