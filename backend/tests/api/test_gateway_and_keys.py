"""LLM gateway end to end (mock provider), usage ledger, balance, key secrecy, KEK rotation, error envelope."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from onechat.db import queries as Q

from .conftest import bearer

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]


async def test_llm_call_records_usage_with_ledger_cost(ctx, client, world):
    a = world["A"]
    primary = world["ai"]["models"][0]["model_name"]
    ctx.llm_mock.scripts[primary] = [{"text": "Hello "}, {"text": "Acme."}]
    r = await client.post(f"/v1/tenants/{a['tenant_id']}/llm/test", headers=bearer(a["token"]), json={"message": "Hi"})
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "Hello Acme." and r.json()["finish_reason"] == "stop"
    last = ctx.llm_mock.requests[-1]
    assert last["headers"]["authorization"].startswith("Bearer sk-test-")
    assert last["body"]["stream"] is True and last["body"]["stream_options"] == {"include_usage": True}
    async with ctx.db.tenant(uuid.UUID(a["tenant_id"])) as tx:
        usage = await tx.one(Q.USAGE_SUMMARY_APP, since=datetime(2000, 1, 1, tzinfo=UTC))
    # mock reports 120 prompt tokens (20 cached) and 8 completion tokens; prices are 0.15 / 0.075 / 0.6 USD per Mtok
    assert usage["events"] >= 1 and usage["tokens_in"] >= 120 and usage["tokens_out"] >= 8 and usage["cost_micros"] > 0


async def test_fallback_before_first_token(ctx, client, world):
    a = world["A"]
    primary, fallback = (m["model_name"] for m in world["ai"]["models"])
    ctx.llm_mock.scripts[primary] = ("status", 503)
    ctx.llm_mock.scripts[fallback] = [{"text": "From the fallback."}]
    r = await client.post(f"/v1/tenants/{a['tenant_id']}/llm/test", headers=bearer(a["token"]), json={"message": "Hi"})
    assert r.status_code == 200 and r.json()["text"] == "From the fallback."
    models = [q["body"]["model"] for q in ctx.llm_mock.requests[-2:]]
    assert models == [primary, fallback]
    ctx.llm_mock.scripts[primary] = [{"text": "ok"}]


async def test_all_providers_failing_returns_busy_envelope(ctx, client, world):
    a = world["A"]
    for m in world["ai"]["models"]:
        ctx.llm_mock.scripts[m["model_name"]] = ("status", 500)
    r = await client.post(f"/v1/tenants/{a['tenant_id']}/llm/test", headers=bearer(a["token"]), json={"message": "Hi"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "providers_busy"
    assert "mock failure" not in r.text
    for m in world["ai"]["models"]:
        ctx.llm_mock.scripts[m["model_name"]] = [{"text": "ok"}]


async def test_api_keys_are_never_returned_or_stored_in_plaintext(ctx, client, world):
    h = bearer(world["admin"])
    secret = "sk-test-" + uuid.uuid4().hex
    provider_id = world["ai"]["provider"]["id"]
    r = await client.post(f"/v1/platform/providers/{provider_id}/keys", headers=h, json={"label": "second", "secret": secret})
    assert r.status_code == 201 and secret not in r.text and r.json()["masked"].endswith(secret[-4:])
    listing = await client.get("/v1/platform/providers", headers=h)
    assert secret not in listing.text and "ciphertext" not in listing.text
    dup = await client.post(f"/v1/platform/providers/{provider_id}/keys", headers=h, json={"label": "dup", "secret": secret})
    assert dup.status_code == 409
    audit = await client.get("/v1/platform/audit", params={"action": "provider_key"}, headers=h)
    assert secret not in audit.text
    async with ctx.db.gateway() as gtx:
        rows = await gtx.all(Q.GW_KEYS_ALL)
    assert all(secret.encode() not in bytes(r_["ciphertext"]) for r_ in rows)


async def test_kek_rotation_keeps_keys_usable(ctx, client, world):
    from onechat.core.crypto import LocalKeyProvider
    old = ctx.keys
    new_value = LocalKeyProvider.generate_env_value("local-2")
    # keep the old KEK available for unwrapping, make local-2 active
    old_keks = dict(old._keks)  # test-only access
    import base64
    ctx.keys = LocalKeyProvider({"local-2": base64.b64decode(new_value.split(":", 1)[1]), **old_keks}, "local-2")
    try:
        r = await client.post("/v1/platform/keys/rotate-kek", headers=bearer(world["admin"]))
        assert r.status_code == 200 and r.json()["rewrapped"] >= 1
        a = world["A"]
        r = await client.post(f"/v1/tenants/{a['tenant_id']}/llm/test", headers=bearer(a["token"]), json={"message": "Hi"})
        assert r.status_code == 200
    finally:
        pass  # leave rotated keys with the rotated provider for later tests


async def test_balance_is_labelled_estimated_from_the_ledger(client, world):
    r = await client.get(f"/v1/platform/providers/{world['ai']['provider']['id']}/balance", headers=bearer(world["admin"]))
    assert r.status_code == 200
    entry = r.json()["keys"][0]
    assert entry["source"] == "ledger" and entry["estimated"] is True and len(entry["sparkline"]) == 30


async def test_error_envelope_shapes(client, world):
    r = await client.get("/v1/does-not-exist")
    assert r.status_code == 404 and set(r.json()["error"]) == {"code", "message", "request_id", "details"}
    r = await client.post("/v1/auth/login", json={"email": "x"})
    assert r.status_code == 422 and r.json()["error"]["details"]["fields"][0]["field"] == "password"
    assert r.headers["x-request-id"] == r.json()["error"]["request_id"]
    r = await client.get("/healthz")
    assert r.status_code == 200 and r.headers["x-content-type-options"] == "nosniff"


async def test_readyz_reports_components(client):
    r = await client.get("/readyz")
    assert r.json()["components"]["postgres"]["ok"] is True and r.json()["components"]["redis"]["ok"] is True


async def test_disabled_key_can_be_deleted_and_reused_on_another_provider(client, world):
    h = bearer(world["admin"])
    secret = "sk-test-" + uuid.uuid4().hex
    first = world["ai"]["provider"]["id"]
    key = (await client.post(f"/v1/platform/providers/{first}/keys", headers=h, json={"label": "move me", "secret": secret})).json()
    other = await client.post("/v1/platform/providers", headers=h, json={
        "kind": "openai_compatible", "name": f"second-{uuid.uuid4().hex[:6]}", "base_url": "https://llm.example.com/v1"})
    assert other.status_code == 201, other.text
    second = other.json()["id"]
    assert (await client.post(f"/v1/platform/providers/{second}/keys", headers=h, json={"label": "x", "secret": secret})).status_code == 409
    # an active key cannot be deleted
    active = await client.delete(f"/v1/platform/providers/{first}/keys/{key['id']}", headers=h)
    assert active.status_code == 409 and active.json()["error"]["code"] == "key_active"
    assert (await client.post(f"/v1/platform/providers/{first}/keys/{key['id']}/status", headers=h,
                              json={"status": "disabled"})).status_code == 204
    assert (await client.delete(f"/v1/platform/providers/{first}/keys/{key['id']}", headers=h)).status_code == 204
    moved = await client.post(f"/v1/platform/providers/{second}/keys", headers=h, json={"label": "moved", "secret": secret})
    assert moved.status_code == 201
    audit = await client.get("/v1/platform/audit", params={"action": "provider_key.deleted"}, headers=h)
    assert key["id"] in audit.text and secret not in audit.text
    # the unused second provider can be deleted (with its key); the provider with history and plans cannot
    assert (await client.delete(f"/v1/platform/providers/{second}", headers=h)).status_code == 204
    used = await client.delete(f"/v1/platform/providers/{first}", headers=h)
    assert used.status_code == 409 and used.json()["error"]["code"] == "provider_in_use"
    names = [p["name"] for p in (await client.get("/v1/platform/providers", headers=h)).json()]
    assert other.json()["name"] not in names
