"""Async engines per database role and transaction helpers.

    async with db.tenant(tenant_id) as tx:          # role onechat_app, RLS context set for this transaction
        row = await tx.one(Q.TENANT_SELF)
    async with db.platform() as tx: ...             # role onechat_platform (BYPASSRLS) - platform routes and jobs only
    async with db.gateway() as tx: ...              # role onechat_gateway - LLM key loader only

Statements must come from onechat.db.queries (registered with their role); running a statement under a
different role, or a tenant-scoped statement outside a tenant transaction, raises immediately.
"""
from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from .jsonutil import jdump, jload  # noqa: F401  (re-exported)
from .sql import APP, GATEWAY, PLATFORM, Stmt

_TEXT_CACHE: dict[str, Any] = {}


def _clause(s: Stmt):
    c = _TEXT_CACHE.get(s.name)
    if c is None:
        c = _TEXT_CACHE[s.name] = text(s.sql)
    return c




@dataclass
class Tx:
    conn: AsyncConnection
    role: str
    tenant_id: uuid.UUID | None

    def _check(self, s: Stmt) -> None:
        if s.role != self.role:
            raise RuntimeError(f"statement {s.name} is registered for {s.role}, transaction is {self.role}")
        if s.tenant_scoped and self.tenant_id is None:
            raise RuntimeError(f"statement {s.name} needs a tenant transaction")

    def _params(self, s: Stmt, params: dict[str, Any]) -> dict[str, Any]:
        missing = [p for p in s.params if p not in params]
        if missing:
            raise KeyError(f"{s.name}: missing parameters {missing}")
        return {k: params[k] for k in s.params}

    async def all(self, s: Stmt, **params: Any) -> list[dict[str, Any]]:
        self._check(s)
        res = await self.conn.execute(_clause(s), self._params(s, params))
        return [dict(r._mapping) for r in res] if res.returns_rows else []

    async def one(self, s: Stmt, **params: Any) -> dict[str, Any] | None:
        rows = await self.all(s, **params)
        return rows[0] if rows else None

    async def scalar(self, s: Stmt, **params: Any) -> Any:
        row = await self.one(s, **params)
        return next(iter(row.values())) if row else None

    async def run(self, s: Stmt, **params: Any) -> int:
        self._check(s)
        res = await self.conn.execute(_clause(s), self._params(s, params))
        return res.rowcount


class Database:
    def __init__(self, *, app_url: str, platform_url: str, gateway_url: str, pool_size: int = 10):
        kw = dict(pool_size=pool_size, max_overflow=pool_size, pool_pre_ping=True, pool_recycle=1800)
        self.engines: dict[str, AsyncEngine] = {
            APP: create_async_engine(app_url, **kw),
            PLATFORM: create_async_engine(platform_url, **kw),
            GATEWAY: create_async_engine(gateway_url, pool_size=4, max_overflow=4, pool_pre_ping=True),
        }

    async def dispose(self) -> None:
        for e in self.engines.values():
            await e.dispose()

    @asynccontextmanager
    async def tenant(self, tenant_id: str | uuid.UUID) -> AsyncIterator[Tx]:
        tid = uuid.UUID(str(tenant_id))
        async with self.engines[APP].begin() as conn:
            await conn.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tid)})
            yield Tx(conn, APP, tid)

    @asynccontextmanager
    async def platform(self) -> AsyncIterator[Tx]:
        async with self.engines[PLATFORM].begin() as conn:
            yield Tx(conn, PLATFORM, None)

    @asynccontextmanager
    async def gateway(self) -> AsyncIterator[Tx]:
        async with self.engines[GATEWAY].begin() as conn:
            yield Tx(conn, GATEWAY, None)
