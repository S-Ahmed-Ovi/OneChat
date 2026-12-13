"""/v1/auth/* and /v1/me"""
from __future__ import annotations

from fastapi import APIRouter, Cookie, Depends, Header, Request, Response, status

from ...core.errors import Forbidden
from ...core.ratelimit import Limit
from ...services import auth as auth_svc
from ...services.context import AppContext
from ..deps import Caller, actor_for, current_caller, get_ctx, limit_email, rate_limit
from ..schemas import AccountIn, LoginIn, PasswordChangeIn, RegisterIn

router = APIRouter(tags=["auth"])
COOKIE = "oc_refresh"
COOKIE_PATH = "/v1/auth"


def _set_cookie(response: Response, ctx: AppContext, session: auth_svc.Session) -> None:
    secure = ctx.settings.is_production or ctx.settings.public_base_url.startswith("https://")
    response.set_cookie(COOKIE, session.refresh_token, httponly=True, secure=secure, samesite="strict",
                        path=COOKIE_PATH, expires=session.refresh_expires_at)


def _session_body(session: auth_svc.Session) -> dict:
    return {"access_token": session.access_token, "token_type": "bearer", "expires_in": session.expires_in, "user": session.user}


def _csrf(x_requested_with: str | None) -> None:
    # Cookie-authenticated endpoints also require a custom header, which cross-site forms cannot send.
    if (x_requested_with or "").lower() != "onechat":
        raise Forbidden("Missing request header.", code="csrf")


@router.post("/auth/register", status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(rate_limit("register", Limit(limit=5, period_s=3600, burst=3)))])
async def register(body: RegisterIn, request: Request, response: Response, ctx: AppContext = Depends(get_ctx)):
    """Create an account and a workspace awaiting approval by a platform admin."""
    session, tenant = await auth_svc.register(
        ctx, email_addr=body.email, password=body.password, full_name=body.full_name, company=body.company,
        slug=body.slug, locale=body.locale, plan_code=body.plan, notice_version=body.notice_version,
        accept_notice=body.accept_notice, actor=actor_for(request))
    _set_cookie(response, ctx, session)
    return {**_session_body(session), "tenant": tenant}


@router.post("/auth/login", dependencies=[Depends(rate_limit("login_ip", Limit(limit=30, period_s=60, burst=10)))])
async def login(body: LoginIn, request: Request, response: Response, ctx: AppContext = Depends(get_ctx)):
    """Email and password in, a 15-minute access token out; the refresh token is set as an HttpOnly cookie."""
    await limit_email(ctx, "login_email", body.email, Limit(limit=10, period_s=900, burst=5))
    session = await auth_svc.login(ctx, email_addr=body.email, password=body.password, actor=actor_for(request))
    _set_cookie(response, ctx, session)
    return _session_body(session)


@router.post("/auth/refresh")
async def refresh(request: Request, response: Response, ctx: AppContext = Depends(get_ctx),
                  oc_refresh: str | None = Cookie(default=None), x_requested_with: str | None = Header(default=None)):
    """Exchange the refresh cookie (rotated on every use) for a new access token. Needs X-Requested-With."""
    _csrf(x_requested_with)
    session = await auth_svc.refresh(ctx, token=oc_refresh, actor=actor_for(request))
    _set_cookie(response, ctx, session)
    return _session_body(session)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, ctx: AppContext = Depends(get_ctx), oc_refresh: str | None = Cookie(default=None),
                 x_requested_with: str | None = Header(default=None)):
    """Revoke the refresh token and clear the cookie."""
    _csrf(x_requested_with)
    await auth_svc.logout(ctx, token=oc_refresh)
    response.delete_cookie(COOKIE, path=COOKIE_PATH)


@router.get("/me")
async def me(caller: Caller = Depends(current_caller), ctx: AppContext = Depends(get_ctx)):
    """The signed-in user and their workspaces with role and status."""
    return await auth_svc.me(ctx, caller.user_id)


@router.patch("/me")
async def update_me(body: AccountIn, request: Request, caller: Caller = Depends(current_caller),
                    ctx: AppContext = Depends(get_ctx)):
    """Change your own name and language."""
    return await auth_svc.update_profile(ctx, caller.user_id, full_name=body.full_name, locale=body.locale,
                                         actor=actor_for(request, caller))


@router.post("/me/password", dependencies=[Depends(rate_limit("password_change", Limit(limit=10, period_s=900, burst=5)))])
async def change_password(body: PasswordChangeIn, request: Request, response: Response,
                          caller: Caller = Depends(current_caller), ctx: AppContext = Depends(get_ctx)):
    """Change your own password (required after an admin reset). Ends other sessions and returns a fresh one."""
    session = await auth_svc.change_password(ctx, caller.user_id, current_password=body.current_password,
                                             new_password=body.new_password, actor=actor_for(request, caller))
    _set_cookie(response, ctx, session)
    return _session_body(session)
