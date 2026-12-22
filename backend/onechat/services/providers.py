"""AI providers, keys, models, prices, embedding profiles, the tenant model chain, balances and the usage ledger."""
from __future__ import annotations

import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from ..core import crypto
from ..core.errors import Conflict, NotFound, ProvidersExhausted, ValidationFailed
from ..core.ids import request_id as new_request_id
from ..core.ids import uuid7
from ..core.urls import is_local_host
from ..db import queries as Q
from ..db.engine import jdump, jload
from ..llm.privacy import PrivacyPolicyViolation, check_provider_usable
from ..llm.types import Candidate, Prices, UsageRecord
from . import audit
from .audit import Actor

KINDS = ("openai", "anthropic", "groq", "gemini", "openrouter", "openai_compatible")
DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openrouter": "https://openrouter.ai/api/v1",
}
DEFAULT_TRAINS = {"openai": "no", "anthropic": "no", "openrouter": "unknown", "groq": "unknown", "gemini": "unknown",
                  "openai_compatible": "unknown"}
BALANCE_CAPABLE = {"openrouter"}


def _uuid(value: str, what: str = "Item") -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise NotFound(f"{what} not found.") from None


def _check_url(url: str) -> str:
    """Base URLs are set by platform admins only. Remote providers must use https; plain http is accepted for a
    model server on this machine or the private network (Ollama, vLLM, LM Studio, llama.cpp)."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValidationFailed("Enter a full URL such as https://api.example.com/v1", details={"field": "base_url"})
    if parts.username or parts.password:
        raise ValidationFailed("Put the key in the provider's keys, not in the URL.", details={"field": "base_url"})
    if parts.scheme == "http" and not is_local_host(parts.hostname):
        raise ValidationFailed("Use https:// for remote providers (http is allowed only for a server on your own "
                               "machine or network).", details={"field": "base_url"})
    return url.strip().rstrip("/")


def _public_provider(row: dict) -> dict:
    out = dict(row)
    out["id"] = str(out["id"])
    out["request_privacy_options"] = jload(out.get("request_privacy_options")) or {}
    out["balance_supported"] = out["kind"] in BALANCE_CAPABLE
    return out


# ------------------------------------------------------------------------------------------- providers
async def create_provider(ctx, data: dict[str, Any], actor: Actor) -> dict:
    kind = data.get("kind")
    if kind not in KINDS:
        raise ValidationFailed("Choose a provider type.", details={"field": "kind"})
    base_url = _check_url(data.get("base_url") or DEFAULT_BASE_URLS.get(kind, ""))
    trains = data.get("trains_on_api_data") or DEFAULT_TRAINS[kind]
    row_id = uuid7()
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.PROVIDER_INSERT, id=row_id, kind=kind, name=data["name"].strip(), base_url=base_url,
                           balance_mode="provider" if kind in BALANCE_CAPABLE else "ledger",
                           trains_on_api_data=trains, retention_summary=data.get("retention_summary", ""),
                           zdr_mode=data.get("zdr_mode", "none"),
                           request_privacy_options=jdump(data.get("request_privacy_options") or {}),
                           paid_tier_confirmed=bool(data.get("paid_tier_confirmed", False)),
                           connect_timeout_ms=int(data.get("connect_timeout_ms", 2000)),
                           first_token_timeout_ms=int(data.get("first_token_timeout_ms", 4000)),
                           total_timeout_ms=int(data.get("total_timeout_ms", 30000)))
        await audit.platform_event(tx, actor, "provider.created", target_type="provider", target_id=str(row_id),
                                   after={"kind": kind, "name": data["name"], "base_url": base_url})
    return _public_provider(row)


async def update_provider(ctx, provider_id: str, data: dict[str, Any], actor: Actor) -> dict:
    pid = _uuid(provider_id, "Provider")
    if data.get("base_url"):
        data["base_url"] = _check_url(data["base_url"])
    fields = ("name", "base_url", "balance_mode", "trains_on_api_data", "retention_summary", "zdr_mode",
              "paid_tier_confirmed", "is_enabled", "connect_timeout_ms", "first_token_timeout_ms", "total_timeout_ms")
    params = {f: data.get(f) for f in fields}
    params["request_privacy_options"] = jdump(data["request_privacy_options"]) if "request_privacy_options" in data else None
    async with ctx.db.platform() as tx:
        before = await tx.one(Q.PROVIDER_GET, id=pid)
        if not before:
            raise NotFound("Provider not found.")
        row = await tx.one(Q.PROVIDER_UPDATE, id=pid, **params)
        await audit.platform_event(tx, actor, "provider.updated", target_type="provider", target_id=str(pid),
                                   before=_public_provider(before), after=_public_provider(row))
    return _public_provider(row)


async def list_providers(ctx) -> list[dict]:
    async with ctx.db.platform() as tx:
        rows = await tx.all(Q.PROVIDERS_LIST)
        out = []
        for r in rows:
            p = _public_provider(r)
            p["keys"] = [_key_meta(k) for k in await tx.all(Q.KEYS_LIST, provider_id=r["id"])]
            out.append(p)
    return out


def _key_meta(row: dict) -> dict:
    out = {k: row[k] for k in ("label", "kek_id", "key_last4", "status", "last_used_at", "last_test_at", "last_test_ok",
                               "last_test_detail", "created_at", "rotated_at")}
    out["id"], out["provider_id"] = str(row["id"]), str(row["provider_id"])
    out["masked"] = "••••" + row["key_last4"]
    return out


# ------------------------------------------------------------------------------------------- keys
async def add_key(ctx, provider_id: str, label: str, secret: str, actor: Actor) -> dict:
    pid = _uuid(provider_id, "Provider")
    secret = (secret or "").strip()
    if len(secret) < 8 or len(secret) > 500 or any(c.isspace() for c in secret):
        raise ValidationFailed("Paste the full API key.", details={"field": "secret"})
    fp = crypto.fingerprint(secret, ctx.fingerprint_pepper)
    key_id = uuid7()
    sealed = crypto.seal(secret, row_id=str(key_id), provider_id=str(pid), keys=ctx.keys)
    async with ctx.db.platform() as tx:
        if not await tx.one(Q.PROVIDER_GET, id=pid):
            raise NotFound("Provider not found.")
        if await tx.scalar(Q.KEY_FINGERPRINT_EXISTS, fingerprint=fp):
            raise Conflict("This key is already registered.", code="duplicate_key")
        await tx.run(Q.KEY_INSERT, id=key_id, provider_id=pid, label=(label or "Key").strip()[:80], ciphertext=sealed.ciphertext,
                     nonce=sealed.nonce, wrapped_dek=sealed.wrapped_dek, kek_id=sealed.kek_id,
                     key_last4=crypto.last4(secret), fingerprint=fp, created_by=actor.user_id)
        await audit.platform_event(tx, actor, "provider_key.created", target_type="provider_key", target_id=str(key_id),
                                   after={"provider_id": str(pid), "label": label, "last4": crypto.last4(secret)})
        row = await tx.one(Q.KEY_META, id=key_id, provider_id=pid)
    return _key_meta(row)


async def set_key_status(ctx, provider_id: str, key_id: str, status: str, actor: Actor) -> None:
    if status not in ("active", "disabled"):
        raise ValidationFailed("Status must be active or disabled.")
    pid, kid = _uuid(provider_id, "Provider"), _uuid(key_id, "Key")
    async with ctx.db.platform() as tx:
        if not await tx.run(Q.KEY_SET_STATUS, id=kid, provider_id=pid, status=status):
            raise NotFound("Key not found.")
        await audit.platform_event(tx, actor, f"provider_key.{status}", target_type="provider_key", target_id=str(kid))


async def delete_key(ctx, provider_id: str, key_id: str, actor: Actor) -> None:
    """Delete a disabled key: the encrypted secret and its fingerprint are removed, so the same key can be added again
    (for example to a corrected provider). Usage history keeps the key's id."""
    pid, kid = _uuid(provider_id, "Provider"), _uuid(key_id, "Key")
    async with ctx.db.platform() as tx:
        status = await tx.scalar(Q.KEY_STATUS, id=kid, provider_id=pid)
        if status is None:
            raise NotFound("Key not found.")
        if status == "active":
            raise Conflict("Disable the key first, then delete it.", code="key_active")
        last4 = await tx.scalar(Q.KEY_DELETE, id=kid, provider_id=pid)
        await audit.platform_event(tx, actor, "provider_key.deleted", target_type="provider_key", target_id=str(kid),
                                   before={"provider_id": str(pid), "last4": last4})


async def delete_provider(ctx, provider_id: str, actor: Actor) -> None:
    """Delete a provider that was never used and is not referenced by a plan, a workspace or an embedding profile.
    Its keys, models and prices go with it. A provider with history can only be turned off."""
    pid = _uuid(provider_id, "Provider")
    async with ctx.db.platform() as tx:
        provider = await tx.one(Q.PROVIDER_GET, id=pid)
        if not provider:
            raise NotFound("Provider not found.")
        use = await tx.one(Q.PROVIDER_USE, id=pid)
        blockers = []
        if use["plans"]:
            blockers.append("remove its models from every plan")
        if use["workspaces"]:
            blockers.append("remove its models from workspace model lists")
        if use["profiles"]:
            blockers.append("it is used by an embedding profile")
        if use["usage"]:
            blockers.append("it has usage history, so it can only be turned off")
        if blockers:
            raise Conflict("This provider can't be deleted: " + "; ".join(blockers) + ".", code="provider_in_use",
                           details={k: int(use[k]) for k in ("usage", "plans", "workspaces", "profiles")})
        await tx.run(Q.PROVIDER_DELETE, id=pid)
        await audit.platform_event(tx, actor, "provider.deleted", target_type="provider", target_id=str(pid),
                                   before={"name": provider["name"], "kind": provider["kind"]})


async def _decrypt(ctx, row: dict) -> str:
    sealed = crypto.SealedSecret(bytes(row["ciphertext"]), bytes(row["nonce"]), bytes(row["wrapped_dek"]), row["kek_id"])
    return crypto.open_sealed(sealed, row_id=str(row["id"]), provider_id=str(row["provider_id"]), keys=ctx.keys)


async def test_key(ctx, provider_id: str, key_id: str, model_name: str | None, actor: Actor) -> dict:
    """Make the smallest real call with this key. Returns ok/latency; never the provider's raw error text."""
    pid, kid = _uuid(provider_id, "Provider"), _uuid(key_id, "Key")
    async with ctx.db.platform() as tx:
        provider = await tx.one(Q.PROVIDER_GET, id=pid)
        if not provider:
            raise NotFound("Provider not found.")
    async with ctx.db.gateway() as gtx:
        row = await gtx.one(Q.GW_KEY_BY_ID, id=kid)
    if not row or row["provider_id"] != pid:
        raise NotFound("Key not found.")
    if not model_name:
        raise ValidationFailed("Choose a model to test with.", details={"field": "model_name"})
    from ..llm.adapters.anthropic import AnthropicAdapter
    from ..llm.adapters.openai_compat import OpenAICompatAdapter
    cand = Candidate(model_id="test", provider_id=str(pid), provider_kind=provider["kind"], base_url=provider["base_url"],
                     model_name=model_name, key_id=str(kid), api_key=await _decrypt(ctx, row),
                     connect_timeout_s=provider["connect_timeout_ms"] / 1000, first_token_timeout_s=15, total_timeout_s=20,
                     privacy_options=jload(provider["request_privacy_options"]) or {})
    adapter = AnthropicAdapter(ctx.http) if provider["kind"] == "anthropic" else OpenAICompatAdapter(ctx.http)
    t0 = time.perf_counter()
    ok, detail = True, "Connected"
    try:
        await adapter.test_key(cand)
    except Exception as exc:
        status = getattr(exc, "status", None)
        ok = False
        detail = {401: "The provider rejected the key (401).", 403: "The key has no access to this model (403).",
                  404: "Model not found at this provider (404).", 429: "Rate limited or out of credit (429)."}.get(
            status, f"Could not connect ({'HTTP ' + str(status) if status else type(exc).__name__}).")
    latency = int((time.perf_counter() - t0) * 1000)
    async with ctx.db.platform() as tx:
        await tx.run(Q.KEY_TEST_RESULT, id=kid, ok=ok, detail=detail)
        await audit.platform_event(tx, actor, "provider_key.tested", target_type="provider_key", target_id=str(kid),
                                   after={"ok": ok, "latency_ms": latency})
    return {"ok": ok, "detail": detail, "latency_ms": latency}


async def rewrap_all_keys(ctx, actor: Actor) -> dict:
    """KEK rotation: re-wrap every data key under the active KEK. Ciphertexts are not touched."""
    async with ctx.db.gateway() as gtx:
        rows = await gtx.all(Q.GW_KEYS_ALL)
    changed = 0
    async with ctx.db.platform() as tx:
        for row in rows:
            sealed = crypto.SealedSecret(bytes(row["ciphertext"]), bytes(row["nonce"]), bytes(row["wrapped_dek"]), row["kek_id"])
            new = crypto.rewrap(sealed, ctx.keys)
            if new.kek_id != sealed.kek_id:
                changed += await tx.run(Q.KEY_REWRAP, id=row["id"], wrapped_dek=new.wrapped_dek, kek_id=new.kek_id,
                                        old_kek_id=sealed.kek_id)
        await audit.platform_event(tx, actor, "provider_key.kek_rotated", after={"rewrapped": changed,
                                                                                 "active_kek": ctx.keys.active_kek_id})
    return {"rewrapped": changed, "active_kek_id": ctx.keys.active_kek_id}


# ------------------------------------------------------------------------------------------- models & prices
async def create_model(ctx, data: dict[str, Any], actor: Actor) -> dict:
    mid = uuid7()
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.MODEL_INSERT, id=mid, provider_id=_uuid(data["provider_id"], "Provider"),
                           model_name=data["model_name"].strip(), display_name=data.get("display_name") or data["model_name"],
                           context_window=int(data.get("context_window", 128000)),
                           max_output_tokens=int(data.get("max_output_tokens", 4096)),
                           supports_prompt_cache=bool(data.get("supports_prompt_cache", False)))
        if data.get("price"):
            await _insert_price(tx, mid, data["price"])
        await audit.platform_event(tx, actor, "model.created", target_type="model", target_id=str(mid), after=data)
    return {**row, "id": str(row["id"]), "provider_id": str(row["provider_id"])}


async def _insert_price(tx, model_id, price: dict) -> None:
    await tx.run(Q.PRICE_INSERT, model_id=model_id,
                 effective_from=price.get("effective_from") or datetime.now(UTC),
                 input_micros_per_mtok=int(price["input_micros_per_mtok"]),
                 cached_input_micros_per_mtok=price.get("cached_input_micros_per_mtok"),
                 output_micros_per_mtok=int(price["output_micros_per_mtok"]))


async def add_price(ctx, model_id: str, price: dict, actor: Actor) -> None:
    mid = _uuid(model_id, "Model")
    async with ctx.db.platform() as tx:
        await _insert_price(tx, mid, price)
        await audit.platform_event(tx, actor, "model.price_added", target_type="model", target_id=str(mid), after=price)


async def set_plan_models(ctx, plan_id: str, model_ids: list[str], actor: Actor) -> None:
    pid = _uuid(plan_id, "Plan")
    async with ctx.db.platform() as tx:
        await tx.run(Q.PLAN_MODELS_CLEAR, plan_id=pid)
        for pos, mid in enumerate(model_ids):
            await tx.run(Q.PLAN_MODEL_INSERT, plan_id=pid, model_id=_uuid(mid, "Model"), position=pos)
        await audit.platform_event(tx, actor, "plan.models_set", target_type="plan", target_id=str(pid), after={"models": model_ids})


async def set_tenant_models(ctx, tenant_id: str, model_ids: list[str], actor: Actor) -> None:
    tid = _uuid(tenant_id, "Workspace")
    async with ctx.db.platform() as tx:
        await tx.run(Q.TENANT_MODELS_CLEAR, tenant_id=tid)
        try:
            for pos, mid in enumerate(model_ids):
                await tx.run(Q.TENANT_MODEL_INSERT, tenant_id=tid, model_id=_uuid(mid, "Model"), position=pos,
                             assigned_by=actor.user_id)
        except Exception as exc:
            if "not allowed by the tenant's plan" in str(exc):
                raise Conflict("One of these models is not allowed by the workspace's plan.", code="model_not_allowed") from None
            raise
        await audit.platform_event(tx, actor, "tenant.models_set", tenant_id=str(tid), target_type="tenant",
                                   target_id=str(tid), after={"models": model_ids})


# ------------------------------------------------------------------------------------------- embedding profiles
async def create_profile(ctx, data: dict[str, Any], actor: Actor) -> dict:
    backend = data.get("backend")
    if backend not in ("hosted", "local_tei"):
        raise ValidationFailed("Backend must be hosted or local_tei.", details={"field": "backend"})
    pid = uuid7()
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.PROFILE_INSERT, id=pid, name=data["name"], backend=backend,
                           provider_id=_uuid(data["provider_id"], "Provider") if backend == "hosted" else None,
                           base_url=_check_url(data["base_url"]) if backend == "local_tei" else None,
                           model_name=data["model_name"], dimension=int(data["dimension"]),
                           max_input_tokens=int(data["max_input_tokens"]), query_prefix=data.get("query_prefix", ""),
                           passage_prefix=data.get("passage_prefix", ""), normalize=bool(data.get("normalize", True)),
                           is_private=(backend == "local_tei"))
        if data.get("make_default"):
            await tx.run(Q.PROFILE_CLEAR_DEFAULT, is_private=row["is_private"])
            row = await tx.one(Q.PROFILE_SET_DEFAULT, id=pid)
        await audit.platform_event(tx, actor, "embedding_profile.created", target_type="embedding_profile",
                                   target_id=str(pid), after=data)
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in row.items()}


async def set_default_profile(ctx, profile_id: str, actor: Actor) -> dict:
    pid = _uuid(profile_id, "Profile")
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.PROFILE_GET, id=pid)
        if not row:
            raise NotFound("Profile not found.")
        await tx.run(Q.PROFILE_CLEAR_DEFAULT, is_private=row["is_private"])
        row = await tx.one(Q.PROFILE_SET_DEFAULT, id=pid)
        await audit.platform_event(tx, actor, "embedding_profile.default_set", target_type="embedding_profile", target_id=str(pid))
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in row.items()}


# ------------------------------------------------------------------------------------------- tenant chain + usage
async def chain_for_tenant(ctx, tenant_id: str) -> list[Candidate]:
    """Ordered candidates for a tenant: its own assignment if any, else the plan default. Keys decrypted in memory only."""
    async with ctx.db.tenant(tenant_id) as tx:
        model_ids = [r["model_id"] for r in await tx.all(Q.CHAIN_MODEL_IDS_APP)]
    if not model_ids:
        return []
    async with ctx.db.gateway() as gtx:
        models = {r["model_id"]: r for r in await gtx.all(Q.GW_MODELS, model_ids=model_ids)}
        provider_ids = list({m["provider_id"] for m in models.values()})
        keys: dict[uuid.UUID, dict] = {}
        for k in await gtx.all(Q.GW_KEYS, provider_ids=provider_ids):
            keys.setdefault(k["provider_id"], k)
        prices = {p["model_id"]: p for p in await gtx.all(Q.GW_PRICES, model_ids=model_ids)}
    chain: list[Candidate] = []
    for mid in model_ids:
        m = models.get(mid)
        if not m or not m["model_enabled"] or not m["provider_enabled"] or m["provider_id"] not in keys:
            continue
        try:
            check_provider_usable(kind=m["kind"], trains_on_api_data=m["trains_on_api_data"],
                                  paid_tier_confirmed=m["paid_tier_confirmed"])
        except PrivacyPolicyViolation:
            continue
        key = keys[m["provider_id"]]
        price = prices.get(mid)
        chain.append(Candidate(
            model_id=str(mid), provider_id=str(m["provider_id"]), provider_kind=m["kind"], base_url=m["base_url"],
            model_name=m["model_name"], key_id=str(key["id"]), api_key=await _decrypt(ctx, key),
            prices=Prices(price["input_micros_per_mtok"], price["output_micros_per_mtok"], price["cached_input_micros_per_mtok"])
            if price else None,
            connect_timeout_s=m["connect_timeout_ms"] / 1000, first_token_timeout_s=m["first_token_timeout_ms"] / 1000,
            total_timeout_s=m["total_timeout_ms"] / 1000, privacy_options=jload(m["request_privacy_options"]) or {}))
    return chain


def usage_sink(ctx, *, kind: str = "chat", channel: str | None = None):
    async def write(record: UsageRecord) -> None:
        async with ctx.db.tenant(record.tenant_id) as tx:
            await tx.run(Q.USAGE_INSERT_APP, request_id=record.request_id, kind=kind, channel=channel, outcome=record.outcome,
                         cache_layer=None, model_id=record.model_id, provider_id=record.provider_id,
                         provider_key_id=record.provider_key_id, tokens_in=record.tokens_in,
                         tokens_cached_in=record.tokens_cached_in, tokens_out=record.tokens_out,
                         cost_micros=record.cost_micros, latency_ms=record.latency_ms, ttft_ms=record.ttft_ms,
                         timings=jdump({"attempts": record.attempts}), reply_lang=None)
        if record.provider_key_id:
            async with ctx.db.gateway() as gtx:
                await gtx.run(Q.GW_KEY_TOUCH, id=uuid.UUID(record.provider_key_id))
    return write


async def complete_for_tenant(ctx, tenant_id: str, request, *, channel: str = "playground") -> dict:
    """Non-streaming helper over the gateway (used by the Phase 1 smoke endpoint and tests)."""
    from ..llm.types import Finished, StreamError, TextDelta
    chain = await chain_for_tenant(ctx, tenant_id)
    if not chain:
        raise ProvidersExhausted("No AI model is configured for this workspace.", code="no_model")
    parts: list[str] = []
    finish = None
    async for ev in ctx.gateway.stream(chain, request, request_id=new_request_id(), tenant_id=str(tenant_id),
                                       on_usage=usage_sink(ctx, channel=channel)):
        if isinstance(ev, TextDelta):
            parts.append(ev.text)
        elif isinstance(ev, Finished):
            finish = ev.reason
        elif isinstance(ev, StreamError):
            raise ProvidersExhausted()
    return {"text": "".join(parts), "finish_reason": finish}


# ------------------------------------------------------------------------------------------- balance
async def balance(ctx, provider_id: str, days: int = 30) -> dict:
    """Real remaining credit where the provider exposes it (OpenRouter); otherwise the ledger, labelled estimated."""
    pid = _uuid(provider_id, "Provider")
    since = datetime.now(UTC) - timedelta(days=days)
    async with ctx.db.platform() as tx:
        provider = await tx.one(Q.PROVIDER_GET, id=pid)
        if not provider:
            raise NotFound("Provider not found.")
        key_rows = await tx.all(Q.KEYS_LIST, provider_id=pid)
        result = {"provider_id": str(pid), "window_days": days, "keys": []}
        for k in key_rows:
            spend = await tx.one(Q.LEDGER_SPEND, key_id=k["id"], since=since)
            daily = await tx.all(Q.LEDGER_DAILY, key_id=k["id"], since=since)
            entry = {"key_id": str(k["id"]), "masked": "••••" + k["key_last4"], "source": "ledger", "estimated": True,
                     "spend_micros": int(spend["spend_micros"]), "requests": int(spend["requests"]),
                     "sparkline": _fill_days(daily, days), "balance_micros": None}
            if provider["kind"] in BALANCE_CAPABLE and k["status"] == "active":
                remaining = await _openrouter_credits(ctx, provider, k)
                if remaining is not None:
                    entry.update(source="provider", estimated=False, balance_micros=remaining)
            await tx.run(Q.BALANCE_SNAPSHOT_INSERT, provider_key_id=k["id"], source=entry["source"],
                         balance_micros=entry["balance_micros"], spend_micros=entry["spend_micros"])
            result["keys"].append(entry)
    return result


def _fill_days(rows: list[dict], days: int) -> list[int]:
    by_day = {r["day"]: int(r["spend_micros"]) for r in rows}
    today = date.today()
    return [by_day.get(today - timedelta(days=d), 0) for d in range(days - 1, -1, -1)]


async def _openrouter_credits(ctx, provider: dict, key_row: dict) -> int | None:
    """GET /credits returns total credits purchased and used (needs a management key; otherwise we fall back to the ledger)."""
    async with ctx.db.gateway() as gtx:
        row = await gtx.one(Q.GW_KEY_BY_ID, id=key_row["id"])
    try:
        resp = await ctx.http.get(provider["base_url"].rstrip("/") + "/credits",
                                  headers={"Authorization": f"Bearer {await _decrypt(ctx, row)}"}, timeout=8)
        if resp.status_code != 200:
            return None
        data = resp.json().get("data") or {}
        return int(round((float(data["total_credits"]) - float(data["total_usage"])) * 1_000_000))
    except Exception:
        return None
