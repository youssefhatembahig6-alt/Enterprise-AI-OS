"""Authenticated encryption of Google credentials at rest (ADR 0604 item 2).

AES-256-GCM with a random 96-bit nonce. The associated data binds every ciphertext to
its tenant, its row, the connection generation and its purpose, so a sealed value copied
to another row, tenant or generation does not open. The key is a file outside Git
(``GOOGLE_TOKEN_KEY_FILE``: 32 random bytes, base64), read on use and never logged.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
from pathlib import Path
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NONCE_BYTES = 12


class KeyUnavailable(Exception):
    """The key file is missing, unreadable or not 32 bytes of base64."""


class SealBroken(Exception):
    """A sealed value does not open with this key and context (tampered, moved or
    sealed under another key)."""


def load_key(path: str | None) -> bytes:
    if not path:
        raise KeyUnavailable("GOOGLE_TOKEN_KEY_FILE is not set")
    try:
        raw = Path(path).read_text(encoding="ascii").strip()
        key = base64.b64decode(raw, validate=True)
    except (OSError, UnicodeDecodeError, binascii.Error, ValueError) as exc:
        raise KeyUnavailable(type(exc).__name__) from exc
    if len(key) != 32:
        raise KeyUnavailable("the key must be 32 bytes")
    return key


def fingerprint(key: bytes) -> str:
    """A short, non-secret identifier of the key (detects a rotated key file)."""

    return hashlib.sha256(b"eaios-google-key:" + key).hexdigest()[:16]


def context(tenant_id: UUID, row_id: UUID, generation: int, purpose: str) -> bytes:
    return f"eaios-google|{tenant_id}|{row_id}|{generation}|{purpose}".encode()


def seal(key: bytes, plaintext: str, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext.encode(), aad)


def open_sealed(key: bytes, sealed: bytes, aad: bytes) -> str:
    if len(sealed) <= NONCE_BYTES + 16:
        raise SealBroken("too short")
    try:
        return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], aad).decode()
    except (InvalidTag, UnicodeDecodeError) as exc:
        raise SealBroken("does not open") from exc
