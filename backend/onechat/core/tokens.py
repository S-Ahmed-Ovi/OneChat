"""Signed access tokens (JWT, ES256 with key ids) and opaque refresh tokens.

Audiences keep token types apart: a widget token can never be used on console or admin routes,
because every dependency checks the audience it expects.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

ISSUER = "onechat"
AUD_CONSOLE = "onechat:console"
AUD_WIDGET = "onechat:widget"
ALGORITHM = "ES256"


class TokenError(Exception):
    pass


@dataclass(frozen=True)
class SigningKey:
    kid: str
    private_pem: bytes

    @property
    def public_key(self):
        return serialization.load_pem_private_key(self.private_pem, password=None).public_key()


class TokenService:
    def __init__(self, keys: list[SigningKey], access_ttl_s: int = 900, widget_ttl_s: int = 900):
        if not keys:
            raise ValueError("at least one signing key is required")
        self._active = keys[0]
        self._public = {k.kid: k.public_key for k in keys}
        self.access_ttl_s = access_ttl_s
        self.widget_ttl_s = widget_ttl_s

    @classmethod
    def from_env_value(cls, value: str, **kw) -> TokenService:
        """'kid1:<base64 PEM>,kid2:<base64 PEM>'; the first key signs, all keys verify."""
        keys = []
        for part in (p.strip() for p in value.split(",") if p.strip()):
            kid, _, b64 = part.partition(":")
            keys.append(SigningKey(kid, base64.b64decode(b64)))
        return cls(keys, **kw)

    @staticmethod
    def generate_env_value(kid: str = "k1") -> str:
        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        return f"{kid}:{base64.b64encode(pem).decode()}"

    def _sign(self, claims: dict[str, Any]) -> str:
        return jwt.encode(claims, self._active.private_pem, algorithm=ALGORITHM, headers={"kid": self._active.kid})

    def issue_console(self, user_id: str, *, platform_admin: bool, must_change_password: bool = False,
                      now: float | None = None) -> str:
        t = int(now if now is not None else time.time())
        claims = {
            "iss": ISSUER, "aud": AUD_CONSOLE, "sub": user_id, "iat": t, "exp": t + self.access_ttl_s,
            "jti": secrets.token_hex(8), "pa": bool(platform_admin),
        }
        if must_change_password:
            claims["pwc"] = True   # only /v1/me, the password change and sign-out are allowed until it is changed
        return self._sign(claims)

    def issue_widget(self, *, tenant_id: str, widget_key_id: str, origin: str, visitor: str, now: float | None = None) -> str:
        t = int(now if now is not None else time.time())
        return self._sign({
            "iss": ISSUER, "aud": AUD_WIDGET, "sub": visitor, "iat": t, "exp": t + self.widget_ttl_s,
            "jti": secrets.token_hex(8), "tid": tenant_id, "wk": widget_key_id, "org": origin,
        })

    def verify(self, token: str, audience: str) -> dict[str, Any]:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            key = self._public.get(kid)
            if key is None:
                raise TokenError("unknown key id")
            return jwt.decode(token, key, algorithms=[ALGORITHM], audience=audience, issuer=ISSUER,
                              options={"require": ["exp", "iat", "sub", "aud", "iss"]}, leeway=10)
        except TokenError:
            raise
        except jwt.PyJWTError as exc:
            raise TokenError(type(exc).__name__) from exc


def new_refresh_token() -> tuple[str, bytes]:
    """Return (token for the client, sha256 digest to store)."""
    token = secrets.token_urlsafe(48)
    return token, hash_refresh_token(token)


def hash_refresh_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
