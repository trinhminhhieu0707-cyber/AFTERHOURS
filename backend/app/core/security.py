"""Cryptographic helpers: Argon2id password hashing, token/IP hashing, CSRF HMAC."""
from __future__ import annotations

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_PASSWORD_HASHER = PasswordHasher()
# Precomputed dummy hash for constant-time login failure when email does not exist.
_DUMMY_PASSWORD_HASH = _PASSWORD_HASHER.hash("afterhours-dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def dummy_verify_password(password: str) -> None:
    verify_password(_DUMMY_PASSWORD_HASH, password)


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_ip(ip: str, secret_key: str) -> str:
    return hmac.new(
        secret_key.encode("utf-8"),
        f"ip:{ip}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def hash_identifier(namespace: str, value: str, secret_key: str) -> str:
    return hmac.new(
        secret_key.encode("utf-8"),
        f"{namespace}:{value.strip().lower()}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def compute_csrf_token(session_id: str, token_hash: str, secret_key: str) -> str:
    return hmac.new(
        secret_key.encode("utf-8"),
        f"csrf:{session_id}:{token_hash}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_csrf_token(
    provided_token: str | None,
    session_id: str,
    token_hash: str,
    secret_key: str,
) -> bool:
    if not provided_token:
        return False
    expected = compute_csrf_token(session_id, token_hash, secret_key)
    return hmac.compare_digest(provided_token, expected)

