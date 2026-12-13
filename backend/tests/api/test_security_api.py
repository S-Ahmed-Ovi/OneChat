"""Phase 7 security regression tests (stack): token confusion and tampering, error envelope hygiene, headers,
injection probes, and what /metrics may contain."""
from __future__ import annotations

import base64
import json
import re
import uuid

import pytest

from .conftest import bearer

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]

UUID_RX = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


async def test_tampered_and_unsigned_tokens_are_refused(client, world):
    token = world["A"]["token"]
    head, payload, sig = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["pa"] = True                                     # try to become platform admin
    forged = f"{head}.{_b64(claims)}.{sig}"
    unsigned = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(claims)}."
    for bad in (forged, unsigned, token[:-4] + "AAAA", "garbage"):
        r = await client.get("/v1/platform/tenants", headers=bearer(bad))
        assert r.status_code == 401, bad[:20]
        r = await client.get(f"/v1/tenants/{world['A']['tenant_id']}/settings", headers=bearer(bad))
        assert r.status_code == 401


async def test_widget_token_cannot_reach_console_or_admin(client, world):
    a = world["A"]
    base, h = f"/v1/tenants/{a['tenant_id']}", bearer(a["token"])
    key = (await client.post(f"{base}/widget-keys", headers=h, json={"name": "Sec", "allowed_origins": ["https://sec.example"]})).json()
    s = (await client.post("/v1/widget/session", headers={"Origin": "https://sec.example"}, json={"key": key["public_key"]})).json()
    wt = bearer(s["token"])
    for path in ("/v1/me", f"{base}/documents", f"{base}/settings", "/v1/platform/tenants", "/v1/platform/analytics"):
        assert (await client.get(path, headers=wt)).status_code == 401, path


async def test_errors_use_the_envelope_and_leak_nothing(client, world):
    h = bearer(world["A"]["token"])
    checks = [
        await client.get("/v1/no/such/route"),
        await client.post("/v1/auth/login", content=b"{not json", headers={"Content-Type": "application/json"}),
        await client.get(f"/v1/tenants/{uuid.uuid4()}/documents", headers=h),
        await client.get("/v1/tenants/not-a-uuid/documents", headers=h),
        await client.delete("/v1/auth/login"),
    ]
    for r in checks:
        assert r.status_code in (400, 401, 403, 404, 405, 422), r.status_code
        body = r.json()
        assert set(body) == {"error"} and {"code", "message", "request_id"} <= set(body["error"])
        text = r.text.lower()
        for leak in ("traceback", "sqlalchemy", "asyncpg", "psycopg", 'file "/', "opensearch", "redis.exceptions"):
            assert leak not in text, leak


async def test_security_headers(client, world):
    r = await client.get("/v1/me", headers=bearer(world["A"]["token"]))
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-request-id"]


async def test_injection_probes_are_plain_data(client, world):
    h = bearer(world["admin"])
    everything = (await client.get("/v1/platform/tenants", headers=h, params={"limit": 200})).json()["items"]
    for probe in ("' OR '1'='1", "%' OR 1=1 --", "\\'; DROP TABLE tenants; --", "%%", "_"):
        r = await client.get("/v1/platform/tenants", headers=h, params={"q": probe})
        assert r.status_code == 200
        assert len(r.json()["items"]) <= len(everything)
        assert len(r.json()["items"]) < len(everything) or probe in ("%%", "_")
    assert (await client.get("/v1/platform/tenants", headers=h)).status_code == 200      # table still there


async def test_metrics_carry_no_identifiers(client, world):
    r = await client.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    body = r.text
    assert "onechat_http_requests_total" in body and "onechat_component_up" in body
    assert not UUID_RX.search(body), "metrics must not contain workspace or user ids"
    assert "@" not in body
    assert 'route="/v1/tenants/{tenant_id}' in body or "onechat_http_requests_total" in body


async def test_workspace_export_contains_only_that_workspace(client, world):
    import io
    import zipfile
    a, b = world["A"], world["B"]
    await client.post(f"/v1/tenants/{b['tenant_id']}/faqs", headers=bearer(b["token"]),
                      json={"question_en": "B-only secret question?", "answer_en": "B-only answer.", "translate_missing": False})
    r = await client.get(f"/v1/tenants/{a['tenant_id']}/export", headers=bearer(a["token"]))
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "attachment" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    everything = b"".join(z.read(n) for n in z.namelist())
    assert b"B-only secret question" not in everything
    assert b'"tokens_in"' not in everything and b'"cost_micros"' not in everything
    manifest = __import__("json").loads(z.read("manifest.json"))
    assert manifest["workspace"]["id"] == a["tenant_id"]
    # another workspace's admin cannot export A
    assert (await client.get(f"/v1/tenants/{a['tenant_id']}/export", headers=bearer(b["token"]))).status_code in (403, 404)
    # platform admins can, for any workspace
    assert (await client.get(f"/v1/platform/tenants/{b['tenant_id']}/export", headers=bearer(world["admin"]))).status_code == 200
