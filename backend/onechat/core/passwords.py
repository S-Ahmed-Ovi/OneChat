"""Password hashing with argon2id (argon2-cffi) and a password policy."""
from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# OWASP-recommended argon2id baseline (m=19 MiB, t=2, p=1); tuned up slightly for a small server.
_hasher = PasswordHasher(time_cost=3, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16)

MIN_LENGTH = 10
MAX_LENGTH = 256


def check_policy(password: str) -> str | None:
    """Return a user-facing problem description, or None when the password is acceptable."""
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if len(password) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    if password.strip() != password:
        return "Remove spaces at the start or end."
    if len(set(password)) < 4:
        return "Use a less repetitive password."
    return None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


_dummy_hash: str | None = None


def dummy_verify(password: str) -> None:
    """Spend the same time as a real verification when the email is unknown (no account enumeration by timing)."""
    global _dummy_hash
    if _dummy_hash is None:
        import secrets
        _dummy_hash = hash_password(secrets.token_urlsafe(24))
    verify_password(_dummy_hash, password)
