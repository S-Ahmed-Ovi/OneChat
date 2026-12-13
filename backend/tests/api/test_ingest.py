"""Phase 3 API: streaming upload, type checks, limits, dedupe, worker pipeline, delete, re-index, download, isolation,
website crawling (mock site), blue/green rebuild."""
from __future__ import annotations

import httpx
import pytest

from onechat.core import redis_keys
from onechat.search.resolver import alias_name, index_name
from onechat.worker.dispatch import drain_background

from .conftest import bearer

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]
MD = "# Refund policy\n\n## Monthly\n\nMonthly plans can be refunded within 7 days.\n\n## Yearly\n\nYearly plans within 30 days.\n"


async def up(client, t, name, data: bytes, **kw):
    return await client.post(f"/v1/tenants/{t['tenant_id']}/documents", params={"filename": name}, content=data,
                             headers={**bearer(t["token"]), "Content-Type": "application/octet-stream", **kw.get("headers", {})})


async def chunk_count(ctx, tid, doc_id, index=None) -> int:
    r = await ctx.search.count(index=index or alias_name(tid), body={"query": {"term": {"doc_id": doc_id}}})
    return r["count"]


async def test_upload_markdown_is_processed_to_ready(client, ctx, world):
    a = world["A"]
    r = await up(client, a, "refunds.md", MD.encode())
    assert r.status_code == 202, r.text
    doc = r.json()
    assert doc["status"] == "queued" and doc["detected_type"] == "md" and "storage_key" not in doc
    await drain_background(ctx)
    got = (await client.get(f"/v1/tenants/{a['tenant_id']}/documents/{doc['id']}", headers=bearer(a["token"]))).json()
    assert got["status"] == "ready" and got["chunk_count"] >= 1 and got["title"] == "Refund policy"
    assert got["jobs"][0]["status"] == "succeeded" and got["jobs"][0]["progress"] == 100
    assert await chunk_count(ctx, a["tenant_id"], doc["id"]) >= 2          # children + parents
    listing = (await client.get(f"/v1/tenants/{a['tenant_id']}/documents", headers=bearer(a["token"]))).json()
    assert listing["usage"]["documents"] >= 1 and listing["usage"]["max_file_bytes"] == 10 * 1024 * 1024
    # original download returns the exact bytes
    orig = await client.get(f"/v1/tenants/{a['tenant_id']}/documents/{doc['id']}/original", headers=bearer(a["token"]))
    assert orig.content == MD.encode() and orig.headers["content-type"] == "application/octet-stream"


@pytest.mark.parametrize("name,data,status,code", [
    ("setup.exe", b"MZ\x90\x00rest", 415, "file_rejected"),
    ("tool.pdf", b"MZ\x90\x00rest", 415, "executable"),
    ("bundle.zip", b"PK\x03\x04rest", 415, "archive"),
    ("fake.pdf", b"just text", 415, "type_mismatch"),
    ("empty.txt", b"", 415, "empty_file"),
])
async def test_rejected_files_leave_nothing_behind(client, ctx, world, name, data, status, code):
    a = world["A"]
    before = (await client.get(f"/v1/tenants/{a['tenant_id']}/documents", headers=bearer(a["token"]))).json()["usage"]
    r = await up(client, a, name, data)
    assert r.status_code == status and r.json()["error"]["code"] == code, r.text
    after = (await client.get(f"/v1/tenants/{a['tenant_id']}/documents", headers=bearer(a["token"]))).json()["usage"]
    assert after == before
    uploads = ctx.storage.backend._path(ctx.storage.tenant_prefix(a["tenant_id"]) + "uploads")
    assert not any(p.name.endswith(".part") or ".part-" in p.name for p in uploads.iterdir())


async def test_size_limit_enforced_while_streaming(client, world):
    a = world["A"]

    async def stream():
        for _ in range(11):
            yield b"y" * (1024 * 1024)
    r = await client.post(f"/v1/tenants/{a['tenant_id']}/documents", params={"filename": "big.txt"}, content=stream(),
                          headers={**bearer(a["token"]), "Content-Type": "application/octet-stream"})
    assert r.status_code == 413 and r.json()["error"]["code"] == "file_too_large"


async def test_duplicate_upload_is_rejected_with_the_existing_document(client, ctx, world):
    a = world["A"]
    data = b"Support hours are 9 AM to 11 PM every day.\n"
    first = await up(client, a, "hours.txt", data)
    await drain_background(ctx)
    again = await up(client, a, "hours-copy.txt", data)
    assert again.status_code == 409 and again.json()["error"]["details"]["document_id"] == first.json()["id"]


async def test_failed_parse_is_reported_not_retried(client, ctx, world):
    a = world["A"]
    r = await up(client, a, "broken.json", b'{"not": "closed"')
    await drain_background(ctx)
    got = (await client.get(f"/v1/tenants/{a['tenant_id']}/documents/{r.json()['id']}", headers=bearer(a["token"]))).json()
    assert got["status"] == "failed" and got["status_reason"] == "The JSON file isn't valid JSON."
    assert got["jobs"][0]["error_code"] == "corrupt_file"


async def test_delete_and_reindex(client, ctx, world):
    a = world["A"]
    r = await up(client, a, "plans.md", b"# Plans\n\n## Growth\n\nGrowth costs 4,500 BDT per month.\n")
    doc = r.json()["id"]
    await drain_background(ctx)
    r = await client.post(f"/v1/tenants/{a['tenant_id']}/documents/{doc}/reindex", headers=bearer(a["token"]))
    assert r.status_code == 202
    await drain_background(ctx)
    assert (await client.get(f"/v1/tenants/{a['tenant_id']}/documents/{doc}", headers=bearer(a["token"]))).json()["status"] == "ready"
    kb_before = int(await ctx.redis.hget(redis_keys.versions(a["tenant_id"]), "kb"))
    assert (await client.delete(f"/v1/tenants/{a['tenant_id']}/documents/{doc}", headers=bearer(a["token"]))).status_code == 204
    assert await chunk_count(ctx, a["tenant_id"], doc) == 0
    assert int(await ctx.redis.hget(redis_keys.versions(a["tenant_id"]), "kb")) == kb_before + 1
    assert (await client.get(f"/v1/tenants/{a['tenant_id']}/documents/{doc}", headers=bearer(a["token"]))).status_code == 404


async def test_other_tenant_cannot_touch_documents(client, ctx, world):
    a, b = world["A"], world["B"]
    doc = (await up(client, a, "private.txt", b"A's private notes about pricing.\n")).json()["id"]
    await drain_background(ctx)
    hb = bearer(b["token"])
    for method, path in (("GET", f"/documents/{doc}"), ("GET", f"/documents/{doc}/original"), ("DELETE", f"/documents/{doc}"),
                         ("POST", f"/documents/{doc}/reindex")):
        r = await client.request(method, f"/v1/tenants/{b['tenant_id']}{path}", headers=hb)
        assert r.status_code == 404, (method, path)
        r = await client.request(method, f"/v1/tenants/{a['tenant_id']}{path}", headers=hb)
        assert r.status_code == 404, (method, path)
    assert await chunk_count(ctx, a["tenant_id"], doc) > 0
    assert await chunk_count(ctx, b["tenant_id"], doc) == 0


# ------------------------------------------------------------------------------------------- website sources
SITE = {
    "/robots.txt": ("text/plain", "User-agent: *\nAllow: /\n"),
    "/": ("text/html", "<html><title>Acme Help</title><body><main><h1>Help</h1><p>Welcome to Acme help.</p>"
                       "<a href='/fees'>Fees</a> <a href='/old'>Old</a></main></body></html>"),
    "/fees": ("text/html", "<h1>Fees</h1><p>Setup fee is 500 BDT.</p>"),
    "/old": ("text/html", "<h1>Old page</h1><p>This page will be removed.</p>"),
}


def mock_site(pages: dict) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] != "help.acme-test.com":
            return httpx.Response(599)
        page = pages.get(request.url.path)
        if page is None:
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": page[0]}, text=page[1])
    return httpx.MockTransport(handler)


async def public(host, port):
    return ["93.184.216.34"]


async def test_web_source_crawl_index_recrawl_and_removal(client, ctx, world):
    from onechat.services import crawl
    b = world["B"]
    ctx.crawl_resolver = public
    base, hb = f"/v1/tenants/{b['tenant_id']}", bearer(b["token"])
    bad = await client.post(f"{base}/web-sources", headers=hb, json={"root_url": "http://169.254.169.254/"})
    assert bad.status_code == 422
    r = await client.post(f"{base}/web-sources", headers=hb, json={"root_url": "https://help.acme-test.com/", "max_depth": 2})
    assert r.status_code == 201, r.text
    src = r.json()
    assert src["registered_domain"] == "acme-test.com" and src["max_pages"] == 50
    second = await client.post(f"{base}/web-sources", headers=hb, json={"root_url": "https://other-test.com/"})
    assert second.status_code == 409 and second.json()["error"]["code"] == "plan_limit"      # free plan: 1 source

    async def nosleep(_):
        return None
    out = await crawl.crawl_source(ctx, b["tenant_id"], src["id"], resolver=public, transport=mock_site(SITE), sleep=nosleep)
    assert out["status"] == "ok" and out["indexed"] == 3, out
    docs = (await client.get(f"{base}/documents", headers=hb)).json()["items"]
    web = {d["original_filename"]: d for d in docs if d["source_type"] == "web"}
    assert set(web) == {"https://help.acme-test.com/", "https://help.acme-test.com/fees", "https://help.acme-test.com/old"}
    assert all(d["status"] == "ready" for d in web.values())
    hit = await ctx.search.mget(index=alias_name(b["tenant_id"]), body={"ids": [f"{web['https://help.acme-test.com/fees']['id']}:c0"]})
    assert hit["docs"][0]["_source"]["url"] == "https://help.acme-test.com/fees"
    # re-crawl: one page changed, one gone
    changed = dict(SITE)
    changed["/fees"] = ("text/html", "<h1>Fees</h1><p>Setup fee is 600 BDT.</p>")
    changed.pop("/old")
    out = await crawl.crawl_source(ctx, b["tenant_id"], src["id"], resolver=public, transport=mock_site(changed), sleep=nosleep)
    assert out["changed"] == 1 and out["gone"] == 1 and out["unchanged"] == 1, out
    docs = (await client.get(f"{base}/documents", headers=hb)).json()["items"]
    assert "https://help.acme-test.com/old" not in {d["original_filename"] for d in docs}
    # deleting the source removes its documents
    r = await client.delete(f"{base}/web-sources/{src['id']}", headers=hb)
    assert r.status_code == 200 and r.json()["documents_removed"] == 2
    assert not [d for d in (await client.get(f"{base}/documents", headers=hb)).json()["items"] if d["source_type"] == "web"]


# ------------------------------------------------------------------------------------------- blue/green
async def test_blue_green_rebuild_keeps_documents_and_switches_alias(client, ctx, world):
    a = world["A"]
    docs_before = [d for d in (await client.get(f"/v1/tenants/{a['tenant_id']}/documents", headers=bearer(a["token"])))
                   .json()["items"] if d["status"] == "ready"]
    r = await client.post(f"/v1/platform/tenants/{a['tenant_id']}/reindex", headers=bearer(world["admin"]))
    assert r.status_code == 202, r.text
    target = r.json()["target_generation"]
    await drain_background(ctx)
    alias = await ctx.search.indices.get_alias(name=alias_name(a["tenant_id"]))
    assert list(alias) == [index_name(a["tenant_id"], target)]
    assert not await ctx.search.indices.exists(index=index_name(a["tenant_id"], target - 1))
    for d in docs_before:
        assert await chunk_count(ctx, a["tenant_id"], d["id"]) > 0, d["title"]
    after = (await client.get(f"/v1/tenants/{a['tenant_id']}/documents", headers=bearer(a["token"]))).json()["items"]
    assert all(d["indexed_generation"] == target for d in after if d["status"] == "ready")
    jobs = (await client.get(f"/v1/tenants/{a['tenant_id']}/jobs", headers=bearer(a["token"]))).json()
    assert any(j["kind"] == "reindex_tenant" and j["status"] == "succeeded" for j in jobs)
    # a second request while nothing changed still works (rebuild with the same profile)
    assert (await client.post(f"/v1/platform/tenants/{a['tenant_id']}/reindex", headers=bearer(world["admin"]))).status_code == 202
    await drain_background(ctx)
