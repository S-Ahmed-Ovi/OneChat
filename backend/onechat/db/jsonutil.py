"""JSON helpers for jsonb parameters and results (no database imports, so pure code can use them)."""
from __future__ import annotations

import json
from typing import Any


def jdump(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


def jload(value: Any) -> Any:
    return json.loads(value) if isinstance(value, (str, bytes)) else value
