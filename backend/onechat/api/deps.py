"""Request dependencies: context, caller identity, tenant access, rate limits."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, Request

from ..core import redis_keys
from ..core.errors import Forbidden, NotFound, RateLimited, Unauthenticated
from ..core.ratelimit import Limit
from ..core.tokens import AUD_CONSOLE, TokenError
from ..db import queries as Q
from ..services.audit import Actor
from ..services.context import AppContext


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def client_ip(request: Request) -> str | None:
    # Caddy sets X-Forwarded-For; uvicorn runs with --proxy-headers --forwarded-allow-ips limited to the proxy.
    return request.client.host if request.client else None


# The only routes a user with a temporary (admin-issued) password may call.
PASSWORD_CHANGE_PATHS = frozenset({"/v1/me", "/v1/me/password"})


@dataclass(frozen=True)
class Caller:
    user_id: str
    platform_admin: bool


async def current_caller(request: Request, ctx: AppContext = Depends(get_ctx),
                         authorization: str | None = Header(default=None)) -> Caller:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Unauthenticated()
    try:
        claims = ctx.tokens.verify(authorization[7:].strip(), AUD_CONSOLE)
    except TokenError:
        raise Unauthenticated("Your session expired. Sign in again.", code="invalid_token") from None
    if claims.get("pwc") and request.url.path not in PASSWORD_CHANGE_PATHS:
        raise Forbidden("Choose a new password to continue.", code="password_change_required")
    caller = Caller(user_id=claims["sub"], platform_admin=bool(claims.get("pa")))
    request.state.user_id = caller.user_id
    return caller


def actor_for(request: Request, caller: Caller | None = None) -> Actor:
    return Actor(user_id=caller.user_id if caller else None, ip=client_ip(request),
                 user_agent=request.headers.get("user-agent"), request_id=getattr(request.state, "request_id", None))


async def platform_admin(request: Request, caller: Caller = Depends(current_caller),
                         ctx: AppContext = Depends(get_ctx)) -> Caller:
    if not caller.platform_admin:
        raise Forbidden()
    # The token claim is re-checked against the database so a demoted admin loses access immediately.
    async with ctx.db.platform() as tx:
        user = await tx.one(Q.USER_BY_ID, id=uuid.UUID(caller.user_id))
    if not user or not user["is_platform_admin"] or user["status"] != "active":
        raise Forbidden()
    return caller


@dataclass(frozen=True)
class TenantAccess:
    tenant_id: uuid.UUID
    role: str
    status: str
    caller: Caller


async def tenant_access(tenant_id: str, caller: Caller = Depends(current_caller),
                        ctx: AppContext = Depends(get_ctx)) -> TenantAccess:
    """Membership is checked inside the tenant's own RLS context, so a caller can never reach another tenant's rows."""
    try:
        tid = uuid.UUID(tenant_id)
    except ValueError:
        raise NotFound() from None
    async with ctx.db.tenant(tid) as tx:
        role = await tx.scalar(Q.MEMBERSHIP_ROLE_APP, user_id=uuid.UUID(caller.user_id))
        tenant = await tx.one(Q.TENANT_SELF)
    if not role or not tenant:
        raise NotFound()   # same answer whether the workspace exists or not
    return TenantAccess(tid, role, tenant["status"], caller)


async def tenant_admin(access: TenantAccess = Depends(tenant_access)) -> TenantAccess:
    if access.role != "tenant_admin":
        raise Forbidden("Only workspace admins can do this.")
    return access


async def active_tenant_admin(access: TenantAccess = Depends(tenant_admin)) -> TenantAccess:
    if access.status != "active":
        raise Forbidden("This workspace is not active yet.", code="tenant_not_active")
    return access


def rate_limit(name: str, limit: Limit, by: str = "ip"):
    """Dependency factory. by='ip' keys on the hashed client IP (platform-wide)."""
    async def dep(request: Request, ctx: AppContext = Depends(get_ctx)) -> None:
        key = redis_keys.p("rl", name, ctx.ip_hash(client_ip(request)))
        decision = await ctx.limiter.hit(key, limit, now_ms=int(time.time() * 1000))
        if not decision.allowed:
            raise RateLimited(decision.retry_after_s)
    return dep


async def limit_email(ctx: AppContext, name: str, email_addr: str, limit: Limit) -> None:
    key = redis_keys.p("rl", name, ctx.email_hash(email_addr))
    decision = await ctx.limiter.hit(key, limit, now_ms=int(time.time() * 1000))
    if not decision.allowed:
        raise RateLimited(decision.retry_after_s)
