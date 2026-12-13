"""End-to-end API tests against real Postgres and Redis (and real OpenSearch unless ONECHAT_TEST_FAKE_SEARCH=1).

Run with the test stack:   make test-stack   (or: docker compose -f infra/docker-compose.test.yml up -d)
Environment:
  ONECHAT_TEST_PG_ADMIN    superuser DSN, default postgresql://postgres:postgres@localhost:55432/postgres
  ONECHAT_TEST_REDIS       default redis://localhost:56379/15 (this database is flushed)
  ONECHAT_TEST_OPENSEARCH  default http://localhost:59200
  ONECHAT_TEST_FAKE_SEARCH=1   use an in-memory OpenSearch stand-in instead
Each session creates a scratch database, migrates it with Alembic, and drops it at the end.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
import pytest_asyncio

pytestmark = pytest.mark.stack

ADMIN_DSN = os.environ.get("ONECHAT_TEST_PG_ADMIN", "postgresql://postgres:postgres@localhost:55432/postgres")
REDIS_URL = os.environ.get("ONECHAT_TEST_REDIS", "redis://localhost:56379/15")
SEARCH_URL = os.environ.get("ONECHAT_TEST_OPENSEARCH", "http://localhost:59200")
FAKE_SEARCH = os.environ.get("ONECHAT_TEST_FAKE_SEARCH") == "1"
BACKEND = Path(__file__).resolve().parents[2]
PASSWORD = "Correct-Horse-42"


def _psql(dsn: str, sql: str) -> None:
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql)


@pytest.fixture(scope="session")
def database():
    """Scratch database migrated to head; yields asyncpg URLs per role."""
    name = "onechat_apitest_" + uuid.uuid4().hex[:8]
    try:
        _psql(ADMIN_DSN, "SELECT 1")
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"test Postgres not reachable ({type(exc).__name__}); start it with `make test-stack`")
    pw = "test-" + uuid.uuid4().hex[:12]
    for role, bypass in (("onechat_app", "NOBYPASSRLS"), ("onechat_platform", "BYPASSRLS"), ("onechat_gateway", "NOBYPASSRLS")):
        _psql(ADMIN_DSN, f"""DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN CREATE ROLE {role}; END IF;
          END $$; ALTER ROLE {role} LOGIN {bypass} PASSWORD '{pw}';""")
    _psql(ADMIN_DSN, f"CREATE DATABASE {name}")
    parts = urlsplit(ADMIN_DSN)
    host = f"{parts.hostname}:{parts.port or 5432}"
    owner = ADMIN_DSN.rsplit("/", 1)[0] + f"/{name}"
    env = {**os.environ, "ONECHAT_DB_OWNER_URL": owner.replace("postgresql://", "postgresql+psycopg://")}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env, check=True)
    urls = {r: f"postgresql+asyncpg://onechat_{r}:{pw}@{host}/{name}" for r in ("app", "platform", "gateway")}
    urls["owner"] = owner
    urls["name"] = name
    yield urls
    _psql(ADMIN_DSN, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def _secrets_env() -> dict:
    from onechat.core.crypto import LocalKeyProvider
    from onechat.core.tokens import TokenService
    b64 = lambda: base64.b64encode(os.urandom(32)).decode()  # noqa: E731
    return {"keks": LocalKeyProvider.generate_env_value("local-1"), "key_fingerprint_pepper": b64(),
            "jwt_signing_keys": TokenService.generate_env_value("k1"), "url_signing_key": b64(), "ip_hash_key": b64()}


class LlmMock:
    """Programmable fake provider behind httpx.MockTransport. Script per model name: list of SSE data dicts or ('status', code)."""

    def __init__(self):
        self.scripts: dict[str, object] = {}
        self.requests: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if not request.url.host.endswith("llm.test"):
            return httpx.Response(599)
        body = json.loads(request.content or b"{}")
        self.requests.append({"url": str(request.url), "headers": dict(request.headers), "body": body})
        if request.url.path.endswith("/credits"):
            return httpx.Response(200, json={"data": {"total_credits": 10.0, "total_usage": 2.5}})
        if request.url.path.endswith("/embeddings"):
            from onechat.rag.embedding import HashingEmbedder
            emb = HashingEmbedder(body.get("dimensions") or 1024)
            data = [{"index": i, "embedding": emb._vec(t)} for i, t in enumerate(body["input"])]
            return httpx.Response(200, json={"data": data, "usage": {"prompt_tokens": 10 * len(data)}})
        script = self.scripts.get(body.get("model"), [{"text": "Hello from mock."}])
        if isinstance(script, tuple) and script[0] == "status":
            return httpx.Response(script[1], json={"error": {"message": "mock failure"}})
        chunks = []
        for step in script:
            chunks.append({"choices": [{"delta": {"content": step["text"]}, "finish_reason": None}]})
        chunks.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        chunks.append({"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 8,
                                                "prompt_tokens_details": {"cached_tokens": 20}}})
        sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode())


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def ctx(database, tmp_path_factory):
    import redis.asyncio as aioredis

    from onechat.core.config import Settings
    from onechat.core.crypto import LocalKeyProvider
    from onechat.core.ratelimit import RateLimiter
    from onechat.core.tokens import TokenService
    from onechat.db.engine import Database
    from onechat.llm.adapters.anthropic import AnthropicAdapter
    from onechat.llm.adapters.openai_compat import OpenAICompatAdapter
    from onechat.llm.gateway import InMemoryCircuitBreaker, LLMGateway
    from onechat.services.context import AppContext, _b64key
    from onechat.storage.service import LocalBackend, StorageService
    from onechat.worker.dispatch import make_enqueue

    sec = _secrets_env()
    settings = Settings(env="test", tasks_eager=True, files_root=str(tmp_path_factory.mktemp("files")),
                        db_app_url=database["app"], db_platform_url=database["platform"], db_gateway_url=database["gateway"],
                        redis_core_url=REDIS_URL, redis_cache_url=REDIS_URL, opensearch_url=SEARCH_URL,
                        opensearch_heap_gb=4, public_base_url="http://testserver", **sec)
    redis = aioredis.from_url(REDIS_URL, decode_responses=True)
    try:
        await redis.flushdb()
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"test Redis not reachable ({type(exc).__name__})")
    if FAKE_SEARCH:
        from onechat.search.memory import MemorySearch
        search = MemorySearch()
    else:
        from opensearchpy import AsyncOpenSearch
        search = AsyncOpenSearch(hosts=[SEARCH_URL], timeout=10)
    mock = LlmMock()
    http = httpx.AsyncClient(transport=httpx.MockTransport(mock.handler))
    c = AppContext(
        settings=settings,
        db=Database(app_url=database["app"], platform_url=database["platform"], gateway_url=database["gateway"], pool_size=4),
        redis=redis, redis_cache=aioredis.from_url(REDIS_URL, decode_responses=False), search=search,
        storage=StorageService(LocalBackend(settings.files_root), _b64key(sec["url_signing_key"], "u")),
        tokens=TokenService.from_env_value(sec["jwt_signing_keys"]), keys=LocalKeyProvider.from_env_value(sec["keks"]),
        fingerprint_pepper=_b64key(sec["key_fingerprint_pepper"], "p"), url_key=_b64key(sec["url_signing_key"], "u"),
        ip_key=_b64key(sec["ip_hash_key"], "i"), limiter=RateLimiter(redis), http=http,
        gateway=LLMGateway({"openai_compat": OpenAICompatAdapter(http), "anthropic": AnthropicAdapter(http)},
                           breaker=InMemoryCircuitBreaker()),
    )
    c.enqueue = make_enqueue(c)
    c.llm_mock = mock  # type: ignore[attr-defined]
    yield c
    await c.db.dispose()
    await http.aclose()
    if not FAKE_SEARCH:
        await search.close()
    await redis.aclose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(ctx):
    from onechat.api.app import create_app
    app = create_app(ctx.settings, ctx=ctx)
    app.state.ctx = ctx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


@pytest_asyncio.fixture(loop_scope="session", autouse=True)
async def _reset_rate_limits(ctx):
    """Rate-limit state is per test (Redis is shared within the session)."""
    keys = [k async for k in ctx.redis.scan_iter("p:rl:*")]
    if keys:
        await ctx.redis.delete(*keys)
    yield


# ------------------------------------------------------------------------------------------- helpers for tests
async def reset_limits(ctx) -> None:
    """Every test request comes from one client IP; tests that register repeatedly clear the IP limits in between."""
    keys = [k async for k in ctx.redis.scan_iter("p:rl:*")]
    if keys:
        await ctx.redis.delete(*keys)


async def notice_version(client) -> int:
    return (await client.get("/v1/legal/processing-notice")).json()["version"]


async def register(client, email_addr: str, company: str, slug: str | None = None, locale: str = "en") -> dict:
    r = await client.post("/v1/auth/register", json={
        "email": email_addr, "password": PASSWORD, "full_name": "Test User", "company": company, "slug": slug,
        "locale": locale, "notice_version": await notice_version(client), "accept_notice": True})
    assert r.status_code == 201, r.text
    return r.json()


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def make_platform_admin(ctx, client, email_addr: str = "admin@onechat.test") -> str:
    from onechat.core import passwords
    from onechat.core.ids import uuid7
    from onechat.db import queries as Q
    async with ctx.db.platform() as tx:
        if not await tx.one(Q.USER_BY_EMAIL, email=email_addr):
            await tx.run(Q.USER_INSERT, id=uuid7(), email=email_addr, password_hash=passwords.hash_password(PASSWORD),
                         full_name="Platform Admin", locale="en", is_platform_admin=True, verified=True)
    r = await client.post("/v1/auth/login", json={"email": email_addr, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


async def setup_ai(client, admin_token: str) -> dict:
    """A mock OpenAI-compatible provider with two chat models and a hosted embedding profile set as default."""
    h = bearer(admin_token)
    r = await client.post("/v1/platform/providers", headers=h, json={
        "kind": "openai_compatible", "name": f"Mock {uuid.uuid4().hex[:6]}", "base_url": "https://api.llm.test/v1",
        "trains_on_api_data": "no"})
    assert r.status_code == 201, r.text
    provider = r.json()
    r = await client.post(f"/v1/platform/providers/{provider['id']}/keys", headers=h,
                          json={"label": "main", "secret": "sk-test-" + uuid.uuid4().hex})
    assert r.status_code == 201, r.text
    models = []
    for name in ("mock-primary", "mock-fallback"):
        r = await client.post("/v1/platform/models", headers=h, json={
            "provider_id": provider["id"], "model_name": f"{name}-{uuid.uuid4().hex[:4]}",
            "price": {"input_micros_per_mtok": 150_000, "cached_input_micros_per_mtok": 75_000, "output_micros_per_mtok": 600_000}})
        assert r.status_code == 201, r.text
        models.append(r.json())
    r = await client.post("/v1/platform/embedding-profiles", headers=h, json={
        "name": f"hosted-{uuid.uuid4().hex[:6]}", "backend": "hosted", "provider_id": provider["id"],
        "model_name": "embed-mock", "dimension": 1024, "max_input_tokens": 8000, "make_default": True})
    assert r.status_code == 201, r.text
    plans = (await client.get("/v1/platform/plans", headers=h)).json()
    for plan in plans:
        r = await client.put(f"/v1/platform/plans/{plan['id']}/models", headers=h,
                             json={"model_ids": [m["id"] for m in models]})
        assert r.status_code == 204, r.text
    listed = {p["id"]: p for p in (await client.get("/v1/platform/plans", headers=h)).json()}
    assert all(listed[p["id"]]["model_ids"] == [m["id"] for m in models] for p in plans), "plans list returns the chain in order"
    return {"provider": provider, "models": models}


async def approved_tenant(ctx, client, admin_token: str, company: str) -> dict:
    """Register, approve, run provisioning in-process; returns {'tenant_id', 'token', 'slug'}."""
    from onechat.worker.dispatch import drain_background
    slug = f"{company.lower().replace(' ', '-')}-{uuid.uuid4().hex[:6]}"
    reg = await register(client, f"owner-{uuid.uuid4().hex[:8]}@{slug}.example", company, slug=slug)
    tid = reg["tenant"]["id"]
    r = await client.post(f"/v1/platform/tenants/{tid}/approve", headers=bearer(admin_token))
    assert r.status_code == 202, r.text
    await drain_background(ctx)
    return {"tenant_id": tid, "token": reg["access_token"], "slug": slug, "job_id": r.json()["job_id"]}


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def world(ctx, client):
    """A platform admin, a mock AI provider, and two approved tenants (A, B) shared by the isolation tests."""
    admin = await make_platform_admin(ctx, client)
    ai = await setup_ai(client, admin)
    a = await approved_tenant(ctx, client, admin, "Alpha Shop")
    await reset_limits(ctx)
    b = await approved_tenant(ctx, client, admin, "Beta Bank")
    await reset_limits(ctx)
    return {"admin": admin, "ai": ai, "A": a, "B": b}
