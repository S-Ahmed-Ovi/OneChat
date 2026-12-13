"""Envelope encryption for provider API keys.

Each secret gets a fresh 256-bit data key (DEK). The secret is encrypted with AES-256-GCM under the DEK,
with associated data binding the ciphertext to its database row. The DEK is wrapped (AES-256-GCM) by a
key-encryption key (KEK) from a KeyProvider. Rotating the KEK only re-wraps DEKs; ciphertexts never change.

v1 ships LocalKeyProvider (KEKs from the environment, e.g. ONECHAT_KEKS="local-2:<b64>,local-1:<b64>",
first entry = active). A KMS-backed provider implements the same two methods.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NONCE_BYTES = 12


class KeyProvider(Protocol):
    active_kek_id: str

    def wrap(self, dek: bytes, kek_id: str | None = None) -> tuple[bytes, str]: ...
    def unwrap(self, wrapped: bytes, kek_id: str) -> bytes: ...


class CryptoError(Exception):
    """Raised for any decryption/unwrap failure. Never includes key material in the message."""


class LocalKeyProvider:
    def __init__(self, keks: dict[str, bytes], active_kek_id: str):
        if active_kek_id not in keks:
            raise ValueError("active KEK id not in key set")
        for kid, key in keks.items():
            if len(key) != 32:
                raise ValueError(f"KEK {kid} must be 32 bytes")
        self._keks = dict(keks)
        self.active_kek_id = active_kek_id

    @classmethod
    def from_env_value(cls, value: str) -> LocalKeyProvider:
        """Parse 'id1:base64key,id2:base64key'; the first id is active."""
        keks: dict[str, bytes] = {}
        order: list[str] = []
        for part in (p.strip() for p in value.split(",") if p.strip()):
            kid, _, b64 = part.partition(":")
            if not kid or not b64:
                raise ValueError("ONECHAT_KEKS entries must look like id:base64key")
            keks[kid] = base64.b64decode(b64)
            order.append(kid)
        if not order:
            raise ValueError("ONECHAT_KEKS is empty")
        return cls(keks, order[0])

    @staticmethod
    def generate_env_value(kek_id: str = "local-1") -> str:
        return f"{kek_id}:{base64.b64encode(os.urandom(32)).decode()}"

    def wrap(self, dek: bytes, kek_id: str | None = None) -> tuple[bytes, str]:
        kid = kek_id or self.active_kek_id
        nonce = os.urandom(NONCE_BYTES)
        return nonce + AESGCM(self._keks[kid]).encrypt(nonce, dek, kid.encode()), kid

    def unwrap(self, wrapped: bytes, kek_id: str) -> bytes:
        key = self._keks.get(kek_id)
        if key is None:
            raise CryptoError("unknown key-encryption key")
        try:
            return AESGCM(key).decrypt(wrapped[:NONCE_BYTES], wrapped[NONCE_BYTES:], kek_id.encode())
        except Exception as exc:  # InvalidTag and friends
            raise CryptoError("could not unwrap data key") from exc


@dataclass(frozen=True)
class SealedSecret:
    ciphertext: bytes
    nonce: bytes
    wrapped_dek: bytes
    kek_id: str


def associated_data(row_id: str, provider_id: str) -> bytes:
    return f"onechat:provider_key:{row_id}:{provider_id}".encode()


def seal(secret: str, *, row_id: str, provider_id: str, keys: KeyProvider) -> SealedSecret:
    if not secret:
        raise ValueError("secret is empty")
    dek = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(NONCE_BYTES)
    ct = AESGCM(dek).encrypt(nonce, secret.encode(), associated_data(row_id, provider_id))
    wrapped, kid = keys.wrap(dek)
    return SealedSecret(ct, nonce, wrapped, kid)


def open_sealed(sealed: SealedSecret, *, row_id: str, provider_id: str, keys: KeyProvider) -> str:
    dek = keys.unwrap(sealed.wrapped_dek, sealed.kek_id)
    try:
        return AESGCM(dek).decrypt(sealed.nonce, sealed.ciphertext, associated_data(row_id, provider_id)).decode()
    except Exception as exc:
        raise CryptoError("could not decrypt secret") from exc


def rewrap(sealed: SealedSecret, keys: KeyProvider) -> SealedSecret:
    """Re-wrap the DEK under the active KEK (KEK rotation). The ciphertext is untouched."""
    if sealed.kek_id == keys.active_kek_id:
        return sealed
    dek = keys.unwrap(sealed.wrapped_dek, sealed.kek_id)
    wrapped, kid = keys.wrap(dek)
    return SealedSecret(sealed.ciphertext, sealed.nonce, wrapped, kid)


def fingerprint(secret: str, pepper: bytes) -> bytes:
    """Keyed hash used to detect duplicate keys without storing or comparing plaintext."""
    return hmac.new(pepper, secret.encode(), hashlib.sha256).digest()


def last4(secret: str) -> str:
    return secret[-4:] if len(secret) >= 8 else "****"
