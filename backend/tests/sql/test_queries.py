"""Every registered SQL statement is valid for its role.

For each statement: PREPARE (syntax, columns, parameter type inference - the same inference asyncpg relies on),
then EXPLAIN EXECUTE as the statement's role (privilege checks run at executor start, so a missing GRANT fails
here). Tenant-scoped statements run with a tenant context set, like the app does.
"""
from __future__ import annotations

import pytest

from onechat.db import queries  # noqa: F401  (registers statements)
from onechat.db.sql import REGISTRY, Stmt

from .conftest import Pg


def _explain_sql(s: Stmt) -> str:
    args = ", ".join(["NULL"] * len(s.params))
    call = f"EXECUTE q({args})" if args else "EXECUTE q"
    return f"PREPARE q AS {s.to_positional()};\nEXPLAIN {call};\nDEALLOCATE q;"


def test_registry_is_populated():
    assert len(REGISTRY) > 80


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_statement_prepares_and_is_permitted(db: Pg, two_tenants, name):
    s = REGISTRY[name]
    tenant = two_tenants["A"] if s.tenant_scoped else None
    db.run("BEGIN;\n" + _explain_sql(s) + "\nROLLBACK;", role=s.role, tenant=tenant)


def test_bind_parameter_conversion():
    s = Stmt("t", "x", "SELECT CAST(:a AS uuid), :b, :a, 'x::y', now()::date")
    assert s.params == ["a", "b"]
    assert s.to_positional() == "SELECT CAST($1 AS uuid), $2, $1, 'x::y', now()::date"
