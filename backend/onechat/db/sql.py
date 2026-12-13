"""Named SQL statements with the database role that runs them.

Every statement the application executes is registered here. tests/sql/test_queries.py prepares each one
against a migrated database and runs EXPLAIN EXECUTE as its role, which checks syntax, column names, types
and privileges without a Python driver. Parameters use SQLAlchemy's :name style; write casts as
CAST(:x AS type), never :x::type (the latter is not recognised as a bind parameter).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

APP, PLATFORM, GATEWAY = "onechat_app", "onechat_platform", "onechat_gateway"
_BIND = re.compile(r"(?<![:\w]):(\w+)(?!:)")


@dataclass(frozen=True)
class Stmt:
    name: str
    role: str
    sql: str
    tenant_scoped: bool = False   # runs inside a tenant transaction (app.tenant_id set)

    @property
    def params(self) -> list[str]:
        seen: list[str] = []
        for m in _BIND.finditer(self.sql):
            if m.group(1) not in seen:
                seen.append(m.group(1))
        return seen

    def to_positional(self) -> str:
        order = self.params
        return _BIND.sub(lambda m: f"${order.index(m.group(1)) + 1}", self.sql)


REGISTRY: dict[str, Stmt] = {}


def stmt(name: str, role: str, sql: str, *, tenant: bool = False) -> Stmt:
    if name in REGISTRY:
        raise ValueError(f"duplicate statement {name}")
    if "::" in _BIND.sub("", sql) and re.search(r":\w+::", sql):
        raise ValueError(f"{name}: use CAST(:x AS type) instead of :x::type")
    s = Stmt(name, role, sql.strip(), tenant)
    REGISTRY[name] = s
    return s
