"""Registration, sign-in, refresh rotation, own password and profile changes, admin-issued temporary passwords."""
from __future__ import annotations

import uuid

import pytest

from onechat.db import queries as Q

from .conftest import PASSWORD, bearer, make_platform_admin, notice_version, register, reset_limits

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]
CSRF = {"X-Requested-With": "OneChat"}


async def test_register_creates_pending_workspace_with_consent_and_trial(client, ctx):
    slug = "acme-" + uuid.uuid4().hex[:6]
    body = await register(client, f"owner@{slug}.example", "Acme Cloud", slug=slug, locale="bn")
    assert body["tenant"]["status"] == "pending" and body["user"]["must_change_password"] is False
    assert "oc_refresh" in client.cookies
    tid = uuid.UUID(body["tenant"]["id"])
    async with ctx.db.tenant(tid) as tx:
        assert await tx.scalar(Q.CONSENT_LATEST_APP) == await notice_version(client)
        sub = await tx.one(Q.SUBSCRIPTION_GET_APP)
        assert sub["status"] == "trialing" and sub["plan_code"] == "free"


async def test_register_rejects_outdated_notice_duplicate_email_and_weak_password(client, ctx):
    slug = "dup-" + uuid.uuid4().hex[:6]
    base = {"email": f"a@{slug}.example", "password": PASSWORD, "full_name": "A", "company": "Dup Co", "slug": slug,
            "notice_version": await notice_version(client), "accept_notice": True}
    r = await client.post("/v1/auth/register", json={**base, "notice_version": 999})
    assert r.status_code == 409 and r.json()["error"]["code"] == "notice_outdated"
    r = await client.post("/v1/auth/register", json={**base, "accept_notice": False})
    assert r.status_code == 422
    await reset_limits(ctx)
    r = await client.post("/v1/auth/register", json={**base, "password": "short"})
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "password"
    assert (await client.post("/v1/auth/register", json=base)).status_code == 201
    await reset_limits(ctx)
    r = await client.post("/v1/auth/register", json={**base, "slug": slug + "x"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


async def test_login_errors_do_not_reveal_which_part_was_wrong(client):
    slug = "login-" + uuid.uuid4().hex[:6]
    await register(client, f"u@{slug}.example", "Login Co", slug=slug)
    wrong_pw = await client.post("/v1/auth/login", json={"email": f"u@{slug}.example", "password": "wrong-password-1"})
    no_user = await client.post("/v1/auth/login", json={"email": f"nobody@{slug}.example", "password": "wrong-password-1"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json()["error"]["message"] == no_user.json()["error"]["message"]
    assert "request_id" in wrong_pw.json()["error"]


async def test_refresh_rotates_and_reuse_ends_the_session_family(client):
    slug = "rot-" + uuid.uuid4().hex[:6]
    await register(client, f"r@{slug}.example", "Rotate Co", slug=slug)
    r = await client.post("/v1/auth/login", json={"email": f"r@{slug}.example", "password": PASSWORD})
    first = client.cookies.get("oc_refresh")
    assert r.status_code == 200 and first
    assert (await client.post("/v1/auth/refresh")).status_code == 403          # CSRF header required
    r = await client.post("/v1/auth/refresh", headers=CSRF)
    assert r.status_code == 200
    second = client.cookies.get("oc_refresh")
    assert second and second != first
    # replaying the first (already rotated) token revokes the family, including the second token
    client.cookies.set("oc_refresh", first, path="/v1/auth")
    r = await client.post("/v1/auth/refresh", headers=CSRF)
    assert r.status_code == 401 and r.json()["error"]["code"] == "session_reused"
    client.cookies.set("oc_refresh", second, path="/v1/auth")
    assert (await client.post("/v1/auth/refresh", headers=CSRF)).status_code == 401


async def test_logout_revokes_refresh_token(client):
    slug = "out-" + uuid.uuid4().hex[:6]
    await register(client, f"o@{slug}.example", "Logout Co", slug=slug)
    token = client.cookies.get("oc_refresh")
    assert (await client.post("/v1/auth/logout", headers=CSRF)).status_code == 204
    client.cookies.set("oc_refresh", token, path="/v1/auth")
    assert (await client.post("/v1/auth/refresh", headers=CSRF)).status_code == 401


async def test_change_own_password_and_profile(client, ctx):
    slug = "pw-" + uuid.uuid4().hex[:6]
    body = await register(client, f"p@{slug}.example", "Password Co", slug=slug)
    h = bearer(body["access_token"])
    r = await client.post("/v1/me/password", headers=h, json={"current_password": "wrong-password-1", "new_password": "Another-Pass-99"})
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "current_password"
    r = await client.post("/v1/me/password", headers=h, json={"current_password": PASSWORD, "new_password": "short"})
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "new_password"
    r = await client.post("/v1/me/password", headers=h, json={"current_password": PASSWORD, "new_password": "Another-Pass-99"})
    assert r.status_code == 200 and r.json()["access_token"]
    assert (await client.post("/v1/auth/login", json={"email": f"p@{slug}.example", "password": PASSWORD})).status_code == 401
    r = await client.post("/v1/auth/login", json={"email": f"p@{slug}.example", "password": "Another-Pass-99"})
    assert r.status_code == 200
    r = await client.patch("/v1/me", headers=bearer(r.json()["access_token"]), json={"full_name": "Rahim Uddin", "locale": "bn"})
    assert r.status_code == 200 and r.json()["full_name"] == "Rahim Uddin" and r.json()["locale"] == "bn"


async def test_admin_issues_temporary_password_and_user_must_change_it(client, ctx):
    admin = await make_platform_admin(ctx, client, "admin-pw@onechat.test")
    slug = "tmp-" + uuid.uuid4().hex[:6]
    body = await register(client, f"t@{slug}.example", "Temp Co", slug=slug)
    uid = body["user"]["id"]
    r = await client.post(f"/v1/platform/users/{uid}/reset-password", headers=bearer(admin))
    assert r.status_code == 200
    temp = r.json()["temporary_password"]
    assert len(temp) == 19 and temp.count("-") == 3
    # the old password and the old sessions are gone
    assert (await client.post("/v1/auth/login", json={"email": f"t@{slug}.example", "password": PASSWORD})).status_code == 401
    r = await client.post("/v1/auth/login", json={"email": f"t@{slug}.example", "password": temp})
    assert r.status_code == 200 and r.json()["user"]["must_change_password"] is True
    h = bearer(r.json()["access_token"])
    assert (await client.get("/v1/me", headers=h)).status_code == 200
    blocked = await client.get(f"/v1/tenants/{body['tenant']['id']}/analytics", headers=h)
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "password_change_required"
    r = await client.post("/v1/me/password", headers=h, json={"current_password": temp, "new_password": "Brand-New-Pass-1"})
    assert r.status_code == 200 and r.json()["user"]["must_change_password"] is False
    assert (await client.get(f"/v1/tenants/{body['tenant']['id']}/analytics", headers=bearer(r.json()["access_token"]))).status_code == 200
    # admins change their own password under Account, not here
    me = await client.get("/v1/me", headers=bearer(admin))
    r = await client.post(f"/v1/platform/users/{me.json()['user']['id']}/reset-password", headers=bearer(admin))
    assert r.status_code == 409


async def test_rejection_reason_is_shown_to_the_owner(client, ctx):
    admin = await make_platform_admin(ctx, client, "admin-rej@onechat.test")
    slug = "rej-" + uuid.uuid4().hex[:6]
    body = await register(client, f"r@{slug}.example", "Reject Co", slug=slug)
    r = await client.post(f"/v1/platform/tenants/{body['tenant']['id']}/reject", headers=bearer(admin), json={"reason": "Not a business"})
    assert r.status_code in (200, 204)
    me = (await client.get("/v1/me", headers=bearer(body["access_token"]))).json()
    m = me["memberships"][0]
    assert m["status"] == "rejected" and m["status_reason"] == "Not a business"


async def test_login_is_rate_limited_per_email(client):
    slug = "rl-" + uuid.uuid4().hex[:6]
    codes = [(await client.post("/v1/auth/login", json={"email": f"x@{slug}.example", "password": "nope-nope-1"})).status_code
             for _ in range(8)]
    assert codes[-1] == 429
    r = await client.post("/v1/auth/login", json={"email": f"x@{slug}.example", "password": "nope-nope-1"})
    assert r.headers.get("Retry-After") and r.json()["error"]["code"] == "rate_limited"
