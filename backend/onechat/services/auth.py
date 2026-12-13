"""Registration, sign-in, refresh-token rotation, email verification and password reset."""
from __future__ import annotations

import re
import secrets
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..core import passwords
from ..core.errors import Conflict, Forbidden, NotFound, Unauthenticated, ValidationFailed
from ..core.ids import uuid7
from ..core.tokens import hash_refresh_token, new_refresh_token
from ..db import queries as Q
from ..db.engine import Tx, jdump
from . import audit
from .audit import Actor

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,46}[a-z0-9]$")
TRIAL_DAYS = 14
SELF_SERVE_PLANS = {"free", "starter", "growth"}


@dataclass
class Session:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime
    user: dict


def normalize_email(value: str) -> str:
    v = unicodedata.normalize("NFKC", (value or "").strip()).lower()
    if not EMAIL_RE.match(v) or len(v) > 254:
        raise ValidationFailed("Enter a valid email address.", details={"field": "email"})
    return v


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:48].strip("-")
    if len(slug) < 3:
        slug = (slug + "-workspace").strip("-")
    return slug


def default_settings(company: str) -> dict:
    return {
        "bot_name": f"{company} Assistant"[:60],
        "brand_color": "#A8156A",
        "widget": {"position": "bottom-right"},
        "languages": ["bn", "en"],
        "welcome": {"en": f"Hi! Ask me anything about {company}.",
                    "bn": f"হ্যালো! {company} নিয়ে যেকোনো প্রশ্ন করুন।"},
        "topics": {"en": "", "bn": ""},
    }


def _public_user(row: dict) -> dict:
    return {"id": str(row["id"]), "email": row["email"], "full_name": row["full_name"],
            "is_platform_admin": bool(row["is_platform_admin"]), "locale": row["locale"],
            "must_change_password": bool(row.get("must_change_password"))}


async def _issue_session(ctx, tx: Tx, user: dict, actor: Actor, family_id: uuid.UUID | None = None) -> Session:
    token, digest = new_refresh_token()
    expires = datetime.now(UTC) + timedelta(days=ctx.settings.refresh_token_ttl_days)
    await tx.run(Q.REFRESH_INSERT, id=uuid7(), user_id=user["id"], family_id=family_id or uuid7(), token_hash=digest,
                 expires_at=expires, user_agent=(actor.user_agent or "")[:300] or None, ip=actor.ip)
    access = ctx.tokens.issue_console(str(user["id"]), platform_admin=bool(user["is_platform_admin"]),
                                      must_change_password=bool(user.get("must_change_password")))
    return Session(access, ctx.tokens.access_ttl_s, token, expires, _public_user(user))


# --------------------------------------------------------------------------------------------- registration
async def register(ctx, *, email_addr: str, password: str, full_name: str, company: str, slug: str | None,
                   locale: str, plan_code: str, notice_version: int, accept_notice: bool, actor: Actor) -> tuple[Session, dict]:
    email_addr = normalize_email(email_addr)
    problem = passwords.check_policy(password)
    if problem:
        raise ValidationFailed(problem, details={"field": "password"})
    full_name, company = full_name.strip(), company.strip()
    if not (1 <= len(full_name) <= 120):
        raise ValidationFailed("Enter your name.", details={"field": "full_name"})
    if not (2 <= len(company) <= 120):
        raise ValidationFailed("Enter your company or workspace name.", details={"field": "company"})
    slug = (slug or slugify(company)).lower()
    if not SLUG_RE.match(slug):
        raise ValidationFailed("Use 3-48 lowercase letters, digits or hyphens.", details={"field": "slug"})
    if locale not in ("en", "bn"):
        locale = "en"
    if plan_code not in SELF_SERVE_PLANS:
        raise ValidationFailed("Choose an available plan.", details={"field": "plan"})
    if not accept_notice:
        raise ValidationFailed("Accept the data-processing notice to continue.", details={"field": "accept_notice"})

    password_hash = passwords.hash_password(password)
    async with ctx.db.platform() as tx:
        notice = await tx.one(Q.NOTICE_CURRENT)
        if not notice or int(notice["version"]) != int(notice_version):
            raise Conflict("The data-processing notice was updated. Read the current version and accept it again.",
                           code="notice_outdated", details={"current_version": notice and notice["version"]})
        if await tx.one(Q.USER_BY_EMAIL, email=email_addr):
            raise Conflict("An account with this email already exists. Sign in instead.", code="email_taken")
        if await tx.scalar(Q.TENANT_SLUG_TAKEN, slug=slug):
            raise Conflict("This workspace address is taken. Choose another.", code="slug_taken", details={"field": "slug"})
        plan = await tx.one(Q.PLAN_BY_CODE, code=plan_code)
        if not plan:
            raise ValidationFailed("Choose an available plan.", details={"field": "plan"})

        user_id, tenant_id = uuid7(), uuid7()
        now = datetime.now(UTC)
        await tx.run(Q.USER_INSERT, id=user_id, email=email_addr, password_hash=password_hash, full_name=full_name,
                     locale=locale, is_platform_admin=False, verified=False)
        await tx.run(Q.TENANT_INSERT, id=tenant_id, slug=slug, name=company, plan_id=plan["id"])
        await tx.run(Q.MEMBERSHIP_INSERT, tenant_id=tenant_id, user_id=user_id, role="tenant_admin")
        await tx.run(Q.CONSENT_INSERT, id=uuid7(), tenant_id=tenant_id, user_id=user_id, notice_version=notice["version"],
                     processing_mode="standard", ip=actor.ip, user_agent=(actor.user_agent or "")[:300] or None)
        await tx.run(Q.SUBSCRIPTION_INSERT, tenant_id=tenant_id, plan_id=plan["id"], period_start=now,
                     period_end=now + timedelta(days=TRIAL_DAYS))
        await tx.run(Q.SETTINGS_INSERT, tenant_id=tenant_id, data=jdump(default_settings(company)), created_by=user_id)

        await audit.platform_event(tx, Actor(str(user_id), actor.ip, actor.user_agent, actor.request_id),
                                   "tenant.registered", tenant_id=str(tenant_id), target_type="tenant",
                                   target_id=str(tenant_id), after={"slug": slug, "plan": plan_code})
        user = await tx.one(Q.USER_BY_ID, id=user_id)
        session = await _issue_session(ctx, tx, user, actor)
    return session, {"id": str(tenant_id), "slug": slug, "name": company, "status": "pending"}


# --------------------------------------------------------------------------------------------- sign in / out
async def login(ctx, *, email_addr: str, password: str, actor: Actor) -> Session:
    try:
        email_addr = normalize_email(email_addr)
    except ValidationFailed:
        passwords.dummy_verify(password)
        raise Unauthenticated("Email or password is incorrect.", code="invalid_credentials") from None
    async with ctx.db.platform() as tx:
        user = await tx.one(Q.USER_BY_EMAIL, email=email_addr)
        if not user:
            passwords.dummy_verify(password)
            raise Unauthenticated("Email or password is incorrect.", code="invalid_credentials")
        if not passwords.verify_password(user["password_hash"], password):
            raise Unauthenticated("Email or password is incorrect.", code="invalid_credentials")
        if user["status"] != "active":
            raise Forbidden("This account is disabled. Contact support.", code="account_disabled")
        new_hash = passwords.hash_password(password) if passwords.needs_rehash(user["password_hash"]) else None
        await tx.run(Q.USER_LOGIN_OK, id=user["id"], new_hash=new_hash)
        return await _issue_session(ctx, tx, user, actor)


async def refresh(ctx, *, token: str | None, actor: Actor) -> Session:
    if not token:
        raise Unauthenticated(code="no_session")
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.REFRESH_BY_HASH, token_hash=hash_refresh_token(token))
        if not row:
            raise Unauthenticated(code="invalid_session")
        if row["revoked_at"] is not None:
            # A rotated token was presented again: assume theft and end the whole session family.
            await tx.run(Q.REFRESH_REVOKE_FAMILY, family_id=row["family_id"])
            await audit.platform_event(tx, Actor(str(row["user_id"]), actor.ip, actor.user_agent, actor.request_id),
                                       "auth.refresh_reuse_detected", target_type="user", target_id=str(row["user_id"]))
            raise Unauthenticated("Your session ended. Sign in again.", code="session_reused")
        if row["expires_at"] <= datetime.now(UTC):
            raise Unauthenticated("Your session expired. Sign in again.", code="session_expired")
        user = await tx.one(Q.USER_BY_ID, id=row["user_id"])
        if not user or user["status"] != "active":
            await tx.run(Q.REFRESH_REVOKE_FAMILY, family_id=row["family_id"])
            raise Unauthenticated(code="account_disabled")
        session = await _issue_session(ctx, tx, user, actor, family_id=row["family_id"])
        new_row = await tx.one(Q.REFRESH_BY_HASH, token_hash=hash_refresh_token(session.refresh_token))
        await tx.run(Q.REFRESH_REVOKE, id=row["id"], replaced_by=new_row["id"] if new_row else None)
        return session


async def logout(ctx, *, token: str | None) -> None:
    if not token:
        return
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.REFRESH_BY_HASH, token_hash=hash_refresh_token(token))
        if row:
            await tx.run(Q.REFRESH_REVOKE_FAMILY, family_id=row["family_id"])


# --------------------------------------------------------------------------------------------- passwords & profile
# OneChat sends no email. A forgotten password is reset by a platform admin, who receives a one-time temporary
# password to pass on; the user must then choose a new one before doing anything else.
TEMP_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"


def temporary_password() -> str:
    """16 characters without look-alikes (0/O, 1/l/I), in groups of four for reading aloud."""
    raw = "".join(secrets.choice(TEMP_PASSWORD_ALPHABET) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


async def change_password(ctx, user_id: str, *, current_password: str, new_password: str, actor: Actor) -> Session:
    """The signed-in user changes their own password. Other sessions end; a fresh session is returned."""
    problem = passwords.check_policy(new_password)
    if problem:
        raise ValidationFailed(problem, details={"field": "new_password"})
    if current_password == new_password:
        raise ValidationFailed("Choose a password different from the current one.", details={"field": "new_password"})
    async with ctx.db.platform() as tx:
        user = await tx.one(Q.USER_BY_ID, id=uuid.UUID(user_id))
        if not user or user["status"] != "active":
            raise Unauthenticated(code="account_disabled")
        if not passwords.verify_password(user["password_hash"], current_password):
            raise ValidationFailed("The current password is not correct.", code="wrong_password",
                                   details={"field": "current_password"})
        await tx.run(Q.USER_SET_PASSWORD, id=user["id"], password_hash=passwords.hash_password(new_password), must_change=False)
        await tx.run(Q.REFRESH_REVOKE_USER, user_id=user["id"])
        await audit.platform_event(tx, actor, "auth.password_changed", target_type="user", target_id=str(user["id"]))
        user = await tx.one(Q.USER_BY_ID, id=user["id"])
        return await _issue_session(ctx, tx, user, actor)


async def update_profile(ctx, user_id: str, *, full_name: str, locale: str, actor: Actor) -> dict:
    full_name = full_name.strip()
    if not (1 <= len(full_name) <= 120):
        raise ValidationFailed("Enter your name.", details={"field": "full_name"})
    async with ctx.db.platform() as tx:
        user = await tx.one(Q.USER_BY_ID, id=uuid.UUID(user_id))
        if not user:
            raise Unauthenticated(code="account_disabled")
        await tx.run(Q.USER_SET_PROFILE, id=user["id"], full_name=full_name, locale=locale if locale in ("en", "bn") else "en")
        await audit.platform_event(tx, actor, "user.profile_updated", target_type="user", target_id=str(user["id"]),
                                   before={"full_name": user["full_name"], "locale": user["locale"]},
                                   after={"full_name": full_name, "locale": locale})
        return _public_user(await tx.one(Q.USER_BY_ID, id=user["id"]))


async def admin_reset_password(ctx, user_id: str, *, actor: Actor) -> str:
    """A platform admin issues a temporary password. All of the user's sessions end. Returned once, never stored."""
    temp = temporary_password()
    async with ctx.db.platform() as tx:
        user = await tx.one(Q.USER_BY_ID, id=uuid.UUID(user_id))
        if not user:
            raise NotFound("User not found.")
        await tx.run(Q.USER_SET_PASSWORD, id=user["id"], password_hash=passwords.hash_password(temp), must_change=True)
        await tx.run(Q.REFRESH_REVOKE_USER, user_id=user["id"])
        await audit.platform_event(tx, actor, "user.password_reset_by_admin", target_type="user", target_id=str(user["id"]))
    return temp


async def me(ctx, user_id: str) -> dict:
    async with ctx.db.platform() as tx:
        user = await tx.one(Q.USER_BY_ID, id=uuid.UUID(user_id))
        if not user or user["status"] != "active":
            raise Unauthenticated(code="account_disabled")
        memberships = await tx.all(Q.MEMBERSHIPS_FOR_USER, user_id=user["id"])
        notice = await tx.one(Q.NOTICE_CURRENT)
    return {
        "user": _public_user(user),
        "memberships": [{"tenant_id": str(m["tenant_id"]), "role": m["role"], "slug": m["slug"], "name": m["name"],
                         "status": m["status"],
                         # why a workspace was rejected or suspended: shown to its owner in the console
                         "status_reason": m["status_reason"] if m["status"] in ("rejected", "suspended") else None}
                        for m in memberships],
        "current_notice_version": notice["version"] if notice else None,
    }
