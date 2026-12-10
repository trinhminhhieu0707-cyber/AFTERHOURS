"""TOTP MFA service using `pyotp` and `cryptography` AES-256-GCM (user_id AAD)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from uuid import UUID

import pyotp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

TOTP_INTERVAL_SECONDS = 30
TOTP_VALID_WINDOW = 1  # +/- 1 step (+/- 30s)
AES_GCM_NONCE_BYTES = 12
CURRENT_KEY_VERSION = 1

_DEV_FALLBACK_KEY = hashlib.sha256(b"afterhours-dev-only-mfa-encryption-key").digest()


@dataclass(frozen=True)
class EncryptedSecret:
    ciphertext: bytes
    nonce: bytes
    key_version: int = CURRENT_KEY_VERSION


def resolve_mfa_key(raw_key: str, *, app_env: str, require_explicit: bool = False) -> bytes:
    """Resolve a 32-byte AES-256 key from MFA_ENCRYPTION_KEY."""
    cleaned = raw_key.strip()
    if not cleaned:
        if require_explicit or app_env == "production":
            raise RuntimeError("MFA_ENCRYPTION_KEY must be configured.")
        return _DEV_FALLBACK_KEY

    # Accept 64-character hex string.
    if len(cleaned) == 64:
        try:
            key = bytes.fromhex(cleaned)
            if len(key) == 32:
                return key
        except ValueError:
            pass

    # Accept standard or URL-safe base64 encoding of 32 bytes.
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            padded = cleaned + "=" * (-len(cleaned) % 4)
            key = decoder(padded.encode("ascii"))
            if len(key) == 32:
                return key
        except Exception:
            continue

    raise ValueError("MFA_ENCRYPTION_KEY must decode to exactly 32 bytes (hex or base64).")


def _build_aad(user_id: UUID, key_version: int) -> bytes:
    return f"afterhours:mfa:v{key_version}:{user_id}".encode("utf-8")


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def build_provisioning_uri(secret: str, *, email: str, issuer: str = "AFTERHOURS") -> str:
    return pyotp.TOTP(secret, interval=TOTP_INTERVAL_SECONDS).provisioning_uri(
        name=email,
        issuer_name=issuer,
    )


def encrypt_totp_secret(
    secret: str,
    *,
    user_id: UUID,
    key: bytes,
    key_version: int = CURRENT_KEY_VERSION,
) -> EncryptedSecret:
    nonce = os.urandom(AES_GCM_NONCE_BYTES)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, secret.encode("utf-8"), _build_aad(user_id, key_version))
    return EncryptedSecret(ciphertext=ciphertext, nonce=nonce, key_version=key_version)


def decrypt_totp_secret(
    ciphertext: bytes,
    nonce: bytes,
    *,
    user_id: UUID,
    key: bytes,
    key_version: int = CURRENT_KEY_VERSION,
) -> str:
    """Decrypt TOTP secret; raises cryptography.exceptions.InvalidTag if AAD/user_id mismatches."""
    aesgcm = AESGCM(key)
    plaintext = aesgcm.decrypt(nonce, ciphertext, _build_aad(user_id, key_version))
    return plaintext.decode("utf-8")


def verify_totp_code(
    secret: str,
    code: str,
    *,
    last_used_step: int | None = None,
    now_timestamp: float | None = None,
    valid_window: int = TOTP_VALID_WINDOW,
) -> int | None:
    """Verify a 6-digit RFC 6238 TOTP code via `pyotp` with anti-replay protection.

    Returns the matched time-step integer on success, or None if invalid or replayed.
    """
    cleaned = code.strip()
    if len(cleaned) != 6 or not cleaned.isdigit():
        return None

    ts = time.time() if now_timestamp is None else now_timestamp
    current_step = int(ts // TOTP_INTERVAL_SECONDS)
    totp = pyotp.TOTP(secret, interval=TOTP_INTERVAL_SECONDS)

    for offset in range(-valid_window, valid_window + 1):
        step = current_step + offset
        if step < 0:
            continue
        expected = totp.at(step * TOTP_INTERVAL_SECONDS)
        if hmac.compare_digest(expected, cleaned):
            if last_used_step is not None and step <= last_used_step:
                return None
            return step
    return None


__all__ = [
    "AES_GCM_NONCE_BYTES",
    "CURRENT_KEY_VERSION",
    "EncryptedSecret",
    "InvalidTag",
    "TOTP_INTERVAL_SECONDS",
    "TOTP_VALID_WINDOW",
    "build_provisioning_uri",
    "decrypt_totp_secret",
    "encrypt_totp_secret",
    "generate_totp_secret",
    "resolve_mfa_key",
    "verify_totp_code",
]

