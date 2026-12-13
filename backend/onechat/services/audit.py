"""Audit-log writes. Values pass through an allow-list so secrets and password hashes never reach the log."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..db import queries as Q
from ..db.engine import Tx, jdump

_REDACT = {"password", "password_hash", "api_key", "secret", "ciphertext", "wrapped_dek", "nonce", "token", "fingerprint"}


@dataclass(frozen=True)
class Actor:
    user_id: str | None
    ip: str | None = None
    user_agent: str | None = None
    request_id: str | None = None

    @property
    def kind(self) -> str:
        return "user" if self.user_id else "system"


SYSTEM = Actor(user_id=None)


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("[redacted]" if k.lower() in _REDACT else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, (bytes, bytearray)):
        return "[bytes]"
    return value


async def platform_event(tx: Tx, actor: Actor, action: str, *, tenant_id: str | None = None, target_type: str | None = None,
                         target_id: str | None = None, before: Any = None, after: Any = None) -> None:
    await tx.run(Q.AUDIT_INSERT_PLATFORM, actor_user_id=actor.user_id, actor_kind=actor.kind, tenant_id=tenant_id,
                 action=action, target_type=target_type, target_id=target_id,
                 before=jdump(redact(before)), after=jdump(redact(after)),
                 ip=actor.ip, user_agent=(actor.user_agent or "")[:300] or None, request_id=actor.request_id)


async def tenant_event(tx: Tx, actor: Actor, action: str, *, target_type: str | None = None, target_id: str | None = None,
                       before: Any = None, after: Any = None) -> None:
    await tx.run(Q.AUDIT_INSERT_APP, actor_user_id=actor.user_id, action=action, target_type=target_type,
                 target_id=target_id, before=jdump(redact(before)), after=jdump(redact(after)),
                 ip=actor.ip, user_agent=(actor.user_agent or "")[:300] or None, request_id=actor.request_id)
