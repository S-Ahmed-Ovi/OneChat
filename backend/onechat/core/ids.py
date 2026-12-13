"""Time-ordered UUIDv7 ids (RFC 9562) and opaque public tokens."""
from __future__ import annotations

import os
import secrets
import string
import time
import uuid

_B62 = string.ascii_letters + string.digits


def uuid7() -> uuid.UUID:
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76                      # version
    value |= ((rand >> 62) & 0xFFF) << 64   # rand_a (12 bits)
    value |= 0b10 << 62                     # variant
    value |= rand & ((1 << 62) - 1)         # rand_b (62 bits)
    return uuid.UUID(int=value)


def base62(n: int) -> str:
    return "".join(secrets.choice(_B62) for _ in range(n))


def widget_public_key() -> str:
    """'oc_pk_' + 24 base62 chars (matches the widget_keys CHECK constraint)."""
    return "oc_pk_" + base62(24)


def request_id() -> str:
    return uuid7().hex
