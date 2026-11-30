"""Encryption and keyed hashes for secrets the server must read back or compare.

One 32-byte master key lives in a file (TRUSTPUNCH_MASTER_KEY_FILE), never in
the database, so a copy of the database alone reveals none of these secrets.
Everything is derived from it with HKDF, one key per purpose and scope
("totp" for tenant X is a different key from "recovery" for tenant X), so a
weakness in one use can't spill into another:

    encrypt(purpose, scope, data, aad) / decrypt(...)   AES-256-GCM
    mac(purpose, scope, text)                           HMAC-SHA-256

`aad` binds a ciphertext to the row it belongs to (e.g. the user id): moving
an encrypted secret to another user's row makes it fail to decrypt.

Stored ciphertext looks like ``v1.<base64url(nonce + ciphertext + tag)>``; the
version prefix lets the format change later without guessing.

The key file is created on first use with owner-only permissions. If it is
lost, everything encrypted with it is unrecoverable (people re-enrol their
authenticator apps), so back it up separately from the database.
"""

import base64
import hashlib
import hmac
import os
from functools import lru_cache
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import get_settings

KEY_BYTES = 32
NONCE_BYTES = 12
FORMAT = "v1"


class CryptoError(RuntimeError):
    pass


class MasterKeyError(CryptoError):
    """The master key file is missing a safe state (wrong size, open permissions)."""


class DecryptionError(CryptoError):
    """The data was changed, belongs to another row, or the key is not the one used."""


@lru_cache(maxsize=16)
def _master_key(path: str) -> bytes:
    key_file = Path(path)
    if not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass  # another process created it a moment ago
        else:
            with os.fdopen(fd, "wb") as f:
                f.write(os.urandom(KEY_BYTES))
    if os.name == "posix" and key_file.stat().st_mode & 0o077:
        raise MasterKeyError(f"{key_file} can be read by other users; run: chmod 600 {key_file}")
    key = key_file.read_bytes()
    if len(key) != KEY_BYTES:
        raise MasterKeyError(f"{key_file} must hold exactly {KEY_BYTES} bytes, not {len(key)}")
    return key


@lru_cache(maxsize=64)
def _subkey(path: str, purpose: str, scope: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=KEY_BYTES,
        salt=None,
        info=f"trustpunch/{FORMAT}/{purpose}/{scope}".encode(),
    ).derive(_master_key(path))


def _key(purpose: str, scope: str) -> bytes:
    return _subkey(get_settings().master_key_file, purpose, scope)


def encrypt(purpose: str, scope: str, plaintext: bytes, aad: bytes = b"") -> str:
    nonce = os.urandom(NONCE_BYTES)
    sealed = AESGCM(_key(purpose, scope)).encrypt(nonce, plaintext, aad)
    return f"{FORMAT}." + base64.urlsafe_b64encode(nonce + sealed).decode().rstrip("=")


def decrypt(purpose: str, scope: str, token: str, aad: bytes = b"") -> bytes:
    version, _, body = token.partition(".")
    if version != FORMAT or not body:
        raise DecryptionError("unknown ciphertext format")
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except ValueError:
        raise DecryptionError("ciphertext is not valid") from None
    if len(raw) <= NONCE_BYTES:
        raise DecryptionError("ciphertext is too short")
    nonce, sealed = raw[:NONCE_BYTES], raw[NONCE_BYTES:]
    try:
        return AESGCM(_key(purpose, scope)).decrypt(nonce, sealed, aad)
    except InvalidTag:
        raise DecryptionError(
            "could not decrypt (changed data, another row, or another key)"
        ) from None


def mac(purpose: str, scope: str, text: str) -> str:
    """A keyed hash (hex). Unlike a plain SHA-256, it can't be brute-forced
    from a copy of the database, because the key is not in it."""
    return hmac.new(_key(purpose, scope), text.encode(), hashlib.sha256).hexdigest()
