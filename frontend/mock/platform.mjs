// Mock /v1/platform/* for the admin console (canned, fictional data; mirrors the real response shapes).
let n = 9000;
const id = () => `0193f0a1-0000-7000-9000-${String(n++).padStart(12, "0")}`;
const ago = (h) => new Date(Date.now() - h * 3600e3).toISOString();
const now = () => new Date().toISOString();
const MB = 1_000_000;   // decimal, matching how sizes are shown everywhere else

export function createPlatform(acmeId, hooks = {}) {
  const plans = [
    { id: id(), code: "starter", name: "Starter", monthly_messages: 1000, max_documents: 25, max_storage_bytes: 100 * MB, max_file_bytes: 20 * MB, max_web_sources: 1, max_pages_per_crawl: 100, index_replicas: 0, answer_cache_ttl_s: 86400, reranker_mode: "none", rate_limit_rpm: 20, max_concurrent_chats: 2, message_retention_days: 90, allows_private_processing: false, price_minor: 150000, currency: "BDT", is_public: true },
    { id: id(), code: "growth", name: "Growth", monthly_messages: 5000, max_documents: 150, max_storage_bytes: 1024 * MB, max_file_bytes: 50 * MB, max_web_sources: 3, max_pages_per_crawl: 500, index_replicas: 0, answer_cache_ttl_s: 86400, reranker_mode: "hosted", rate_limit_rpm: 60, max_concurrent_chats: 5, message_retention_days: 180, allows_private_processing: false, price_minor: 490000, currency: "BDT", is_public: true },
    { id: id(), code: "business", name: "Business", monthly_messages: 25000, max_documents: 1000, max_storage_bytes: 5120 * MB, max_file_bytes: 50 * MB, max_web_sources: 10, max_pages_per_crawl: 2000, index_replicas: 0, answer_cache_ttl_s: 86400, reranker_mode: "local", rate_limit_rpm: 120, max_concurrent_chats: 15, message_retention_days: 365, allows_private_processing: true, price_minor: 1490000, currency: "BDT", is_public: true },
  ];
  const planBy = (code) => plans.find((p) => p.code === code);
  const T = [
    ["Acme Cloud", "acme-cloud", "active", "growth", "owner@acmecloud.example", 1472, 900, acmeId],
    ["Padma Pharmacy", "padma-pharmacy", "pending", "starter", "rahim@padmapharma.example", 0, 3],
    ["Shapla Microfinance", "shapla-mfi", "pending", "growth", "it@shaplamfi.example", 0, 20],
    ["Nodi Travels", "nodi-travels", "pending", "starter", "hello@noditravels.example", 0, 46],
    ["Meghna Electronics", "meghna-electronics", "active", "business", "support@meghna.example", 3880, 2200],
    ["Kolpo Books", "kolpo-books", "active", "starter", "kolpo@books.example", 214, 1400],
    ["Dhaka Dental Care", "dhaka-dental", "active", "starter", "admin@dhakadental.example", 95, 800],
    ["Sundarban Couriers", "sundarban-couriers", "suspended", "growth", "ops@sundarban.example", 0, 3000, null, "Payment overdue by 21 days."],
    ["Test Signup 42", "test-signup-42", "rejected", "starter", "asdf@mailinator.example", 0, 600, null, "Looks like a test sign-up."],
    ["Bornomala School", "bornomala-school", "active", "growth", "office@bornomala.example", 1206, 1900],
    ["Rupsha Foods", "rupsha-foods", "active", "starter", "orders@rupsha.example", 488, 700],
    ["Jamuna Insurance", "jamuna-insurance", "active", "business", "cx@jamunains.example", 5120, 2600],
  ];
  const tenants = T.map(([name, slug, status, plan, owner, m30, ageH, fixedId, reason]) => ({
    id: fixedId || id(), slug, name, status, status_reason: reason || null, plan_code: plan, plan_name: planBy(plan).name, processing_mode: plan === "business" && slug.startsWith("jamuna") ? "private" : "standard",
    created_at: ago(ageH), approved_at: status === "active" || status === "suspended" ? ago(ageH - 2) : null, provisioned_at: status === "active" ? ago(ageH - 2) : null,
    subscription_status: status === "suspended" ? "past_due" : status === "active" ? "active" : null, current_period_end: new Date(Date.now() + 12 * 864e5).toISOString(),
    owner_email: owner, messages_30d: m30, last_message_at: m30 ? ago(Math.random() * 20) : null, index_generation: 1, index_tier: "dedicated",
  }));
  const users = [
    { id: "admin1", email: "admin@onechat.example", full_name: "Tanvir Hasan", is_platform_admin: true, status: "active", must_change_password: false, created_at: ago(5000), last_login_at: ago(0.2), workspaces: [] },
    ...tenants.map((t, i) => ({ id: `u-${i}`, email: t.owner_email, full_name: t.owner_email.split("@")[0].replace(/\W/g, " "), is_platform_admin: false,
      status: t.status === "rejected" ? "disabled" : "active", must_change_password: false, created_at: t.created_at,
      last_login_at: t.status === "active" ? ago(i * 3 + 1) : null, workspaces: [{ tenant_id: t.id, name: t.name, role: "tenant_admin" }] })),
    { id: "u-viewer", email: "farzana@acmecloud.example", full_name: "Farzana Akter", is_platform_admin: false, status: "active", must_change_password: false, created_at: ago(300), last_login_at: ago(30), workspaces: [{ tenant_id: acmeId, name: "Acme Cloud", role: "tenant_viewer" }] },
  ];
  const spark = (base) => Array.from({ length: 30 }, (_, i) => Math.round(base * (0.6 + ((i * 37) % 11) / 12)));
  const providers = [
    { id: id(), kind: "openrouter", name: "OpenRouter", base_url: "https://openrouter.ai/api/v1", balance_mode: "provider", trains_on_api_data: "no", retention_summary: "", zdr_mode: "request", request_privacy_options: {}, paid_tier_confirmed: true, is_enabled: true, created_at: ago(5000), balance_supported: true,
      keys: [{ id: id(), label: "Production", key_last4: "9f2c", masked: "••••9f2c", status: "active", last_used_at: ago(0.1), last_test_at: ago(30), last_test_ok: true, created_at: ago(4000) }] },
    { id: id(), kind: "openai", name: "OpenAI", base_url: null, balance_mode: "ledger", trains_on_api_data: "no", retention_summary: "30 days abuse monitoring", zdr_mode: "none", request_privacy_options: {}, paid_tier_confirmed: true, is_enabled: true, created_at: ago(4800), balance_supported: false,
      keys: [{ id: id(), label: "Embeddings", key_last4: "a11e", masked: "••••a11e", status: "active", last_used_at: ago(0.2), last_test_at: ago(200), last_test_ok: true, created_at: ago(4000) },
             { id: id(), label: "Old key", key_last4: "03b7", masked: "••••03b7", status: "disabled", last_used_at: ago(900), last_test_at: ago(950), last_test_ok: false, created_at: ago(4700) }] },
    { id: id(), kind: "groq", name: "Groq", base_url: null, balance_mode: "ledger", trains_on_api_data: "unknown", retention_summary: "", zdr_mode: "none", request_privacy_options: {}, paid_tier_confirmed: false, is_enabled: false, created_at: ago(900), balance_supported: false, keys: [] },
  ];
  const [PID_OR, PID_OAI, PID_GROQ] = providers.map((x) => x.id);   // stable ids for the sample analytics, even after a delete
  const models = [
    { id: id(), provider_id: providers[0].id, provider_name: "OpenRouter", model_name: "acme-llm/large-2", display_name: "Large 2 (primary)", context_window: 200000, max_output_tokens: 8192, supports_prompt_cache: true, is_enabled: true, current_price: { input_micros_per_mtok: 3000000, cached_input_micros_per_mtok: 300000, output_micros_per_mtok: 15000000 } },
    { id: id(), provider_id: providers[0].id, provider_name: "OpenRouter", model_name: "acme-llm/small-2", display_name: "Small 2 (fallback)", context_window: 128000, max_output_tokens: 4096, supports_prompt_cache: true, is_enabled: true, current_price: { input_micros_per_mtok: 250000, cached_input_micros_per_mtok: 25000, output_micros_per_mtok: 1250000 } },
    { id: id(), provider_id: providers[1].id, provider_name: "OpenAI", model_name: "text-embedding-3-large", display_name: "Embedding 3 large", context_window: 8191, max_output_tokens: 1, supports_prompt_cache: false, is_enabled: true, current_price: { input_micros_per_mtok: 130000, cached_input_micros_per_mtok: null, output_micros_per_mtok: 0 } },
  ];
  const profiles = [
    { id: id(), name: "Hosted multilingual", backend: "hosted", model_name: "text-embedding-3-large", dimension: 1024, is_private: false, is_default: true },
    { id: id(), name: "Private (self-hosted)", backend: "local_tei", model_name: "bge-m3", dimension: 1024, is_private: true, is_default: true },
  ];
  plans.forEach((pl, i) => (pl.model_ids = i === 0 ? [models[1].id] : [models[0].id, models[1].id]));
  const audit = [];
  let aid = 5000;
  const log = (action, tenant_id, target_type, target_id, before, after, hoursAgo = 0, actor = "admin@onechat.example") =>
    audit.unshift({ id: aid++, occurred_at: ago(hoursAgo), actor_user_id: actor ? "admin1" : null, actor_email: actor, actor_kind: actor ? "user" : "system", tenant_id, action, target_type, target_id, before, after, request_id: `req_${aid}` });
  log("plan.updated", null, "plan", plans[1].id, { monthly_messages: 4000 }, { monthly_messages: 5000 }, 300);
  log("tenant.approved", tenants[4].id, "tenant", tenants[4].id, null, null, 2190);
  log("provider_key.added", null, "provider_key", providers[1].keys[0].id, null, { label: "Embeddings", last4: "a11e" }, 4000);
  log("tenant.suspended", tenants[7].id, "tenant", tenants[7].id, { status: "active" }, { status: "suspended", reason: "Payment overdue by 21 days." }, 50);
  log("tenant.rejected", tenants[8].id, "tenant", tenants[8].id, { status: "pending" }, { status: "rejected" }, 590);
  log("settings.saved", acmeId, "settings", "3", null, { answers_changed: false }, 20, "owner@acmecloud.example");
  log("subscription.mark_paid", tenants[0].id, "subscription", tenants[0].id, null, { amount_minor: 490000, method: "mobile_wallet", reference: "BK8H2K1Q" }, 12);
  log("prompt.published", acmeId, "prompt", "system:2", null, { version: 2 }, 190, "owner@acmecloud.example");
  log("tenant.subscription_job", null, "job", "sweep", null, { past_due: 1, paused: 0 }, 6, null);

  function analytics(days) {
    const series = [];
    for (let i = days - 1; i >= 0; i--) {
      const d = new Date(Date.now() - i * 864e5);
      const wk = [0.7, 1, 1.06, 1.1, 1.08, 0.96, 0.62][d.getUTCDay()];
      const answers = Math.round((420 + (days - i) * 4) * wk * (0.9 + ((i * 7) % 5) / 20));
      const answered = Math.round(answers * (0.87 + ((i * 3) % 4) / 100));
      const cache = Math.round(answers * 0.47);
      const calls = answers - cache;
      series.push({ day: d.toISOString().slice(0, 10), answers, answered, errors: i % 9 === 0 ? 4 : 1, limited: i % 6 === 0 ? 7 : 0, cache_hits: cache, active_tenants: 6 + (i % 2),
        cost_micros: calls * 380 + 900, llm_calls: calls, llm_errors: i === 4 ? 31 : i % 9 === 0 ? 3 : 0, signups: i % 5 === 0 ? 1 : 0, p50_ms: 760 + (i % 4) * 40, p95_ms: 2400 + (i % 6) * 120 });
    }
    const sum = (k) => series.reduce((a, x) => a + x[k], 0);
    const N = sum("answers");
    const totals = { answers: N, answered: sum("answered"), errors: sum("errors"), limited: sum("limited"), cache_hits: sum("cache_hits"), cost_micros: sum("cost_micros"),
      llm_calls: sum("llm_calls"), llm_errors: sum("llm_errors"), signups: sum("signups"), answer_rate: +(sum("answered") / N).toFixed(4), cache_hit_rate: +(sum("cache_hits") / N).toFixed(4),
      llm_error_rate: +(sum("llm_errors") / sum("llm_calls")).toFixed(4), cost_usd: +(sum("cost_micros") / 1e6).toFixed(4), peak_active_tenants: 7 };
    const counts = {};
    tenants.forEach((t) => (counts[t.status] = (counts[t.status] || 0) + 1));
    const active = tenants.filter((t) => t.messages_30d).sort((a, b) => b.messages_30d - a.messages_30d);
    return { days, channel: "all", series, totals, tenants_by_status: counts,
      providers: [
        { provider_id: PID_OR, name: "OpenRouter", kind: "openrouter", calls: Math.round(totals.llm_calls * 0.96), errors: Math.round(totals.llm_errors * 0.9), cost_micros: Math.round(totals.cost_micros * 0.91), tokens_in: totals.llm_calls * 1500, tokens_out: totals.llm_calls * 110, p95_ms: 2840 },
        { provider_id: PID_OAI, name: "OpenAI", kind: "openai", calls: Math.round(totals.answers * 0.55), errors: 2, cost_micros: Math.round(totals.cost_micros * 0.09), tokens_in: totals.answers * 40, tokens_out: 0, p95_ms: 310 },
        { provider_id: PID_GROQ, name: "Groq", kind: "groq", calls: 0, errors: 0, cost_micros: 0, tokens_in: 0, tokens_out: 0, p95_ms: null },
      ],
      top_tenants: active.slice(0, 10).map((t) => ({ id: t.id, name: t.name, slug: t.slug, status: t.status, plan_code: t.plan_code, monthly_messages: planBy(t.plan_code).monthly_messages,
        answers: Math.round(t.messages_30d * days / 30), answered: Math.round(t.messages_30d * days / 30 * 0.89), cache_hits: Math.round(t.messages_30d * days / 30 * 0.46),
        cost_micros: Math.round(t.messages_30d * days / 30 * 210) })).sort((a, b) => b.cost_micros - a.cost_micros) };
  }

  function act(action, tid, reason) {
    const t = tenants.find((x) => x.id === tid);
    if (!t) return { code: "not_found", message: "Workspace not found." };
    const ok = { approve: t.status === "pending", reject: t.status === "pending", suspend: t.status === "active", reactivate: t.status === "suspended" }[action];
    if (!ok) return { code: "invalid_state", message: `${t.name} is ${t.status}; it cannot be ${action === "approve" ? "approved" : action === "reject" ? "rejected" : action === "suspend" ? "suspended" : "reactivated"}.` };
    const before = t.status;
    t.status = { approve: "active", reject: "rejected", suspend: "suspended", reactivate: "active" }[action];
    t.status_reason = reason || null;
    if (action === "approve") { t.approved_at = now(); t.provisioned_at = now(); t.subscription_status = "trialing"; }
    log(`tenant.${{ approve: "approved", reject: "rejected", suspend: "suspended", reactivate: "reactivated" }[action]}`, t.id, "tenant", t.id, { status: before }, { status: t.status, ...(reason ? { reason } : {}) });
    return null;
  }

  const handle = async function handle(path, m, q, body, send, err) {
    const p = path.slice("/v1/platform".length);
    let mm;
    if (p === "/analytics") return send(200, analytics(Number(q.get("days") || 30)));
    if (p === "/health/components") return send(200, { components: { postgres: { ok: true }, redis: { ok: true }, opensearch: { ok: true } }, shards: { used: 22, usable: 900, total: 1000 } });
    if (p === "/tenants" && m === "GET") {
      const s = q.get("status"), pl = q.get("plan"), qq = (q.get("q") || "").toLowerCase();
      let items = tenants.filter((t) => (!s || t.status === s) && (!pl || t.plan_code === pl) && (!qq || (t.name + t.slug + t.owner_email).toLowerCase().includes(qq)));
      items = items.sort((a, b) => (a.status === "pending" ? 0 : 1) - (b.status === "pending" ? 0 : 1) || b.created_at.localeCompare(a.created_at));
      const counts = {};
      tenants.forEach((t) => (counts[t.status] = (counts[t.status] || 0) + 1));
      return send(200, { items, counts, next_before: null });
    }
    if (p === "/tenants/bulk") {
      const b = await body();
      if ((b.action === "reject" || b.action === "suspend") && !String(b.reason || "").trim()) return err(422, "validation_failed", "Give a reason; it is sent to the workspace owner.", { field: "reason" });
      const out = { action: b.action, succeeded: [], failed: [] };
      for (const tid of b.ids) { const e = act(b.action, tid, b.reason); if (e) out.failed.push({ id: tid, ...e }); else out.succeeded.push(tid); }
      return send(200, out);
    }
    if ((mm = p.match(/^\/tenants\/([^/]+)\/export$/))) return send(200, "PK\u0005\u0006" + "\u0000".repeat(18));
    if ((mm = p.match(/^\/tenants\/([^/]+)$/)) && m === "GET") {
      const t = tenants.find((x) => x.id === mm[1]);
      if (!t) return err(404, "not_found", "Workspace not found.");
      const plan = planBy(t.plan_code);
      return send(200, { tenant: t, owners: [{ id: "o", email: t.owner_email, locale: "en" }],
        jobs: t.status === "active" ? [{ id: id(), kind: "ingest", status: "succeeded", stage: "done", created_at: ago(5) }, { id: id(), kind: "crawl", status: "failed", error_code: "robots_disallowed", created_at: ago(30) }] : [],
        subscription: t.subscription_status ? { status: t.subscription_status, current_period_end: t.current_period_end, monthly_messages: plan.monthly_messages, plan_code: t.plan_code } : null,
        usage: { documents: Math.round(t.messages_30d / 90), storage_bytes: t.messages_30d * 41000, web_sources: t.messages_30d ? 1 : 0, faqs: Math.round(t.messages_30d / 60), members: 1 + (t.messages_30d > 1000 ? 2 : 0),
          messages_this_month: Math.round(t.messages_30d * 0.3), last_message_at: t.last_message_at, cost_micros_this_month: Math.round(t.messages_30d * 0.3 * 210) } });
    }
    if ((mm = p.match(/^\/tenants\/([^/]+)\/subscription$/)) && m === "PATCH") {
      const b = await body(); const t = tenants.find((x) => x.id === mm[1]);
      const plan = planBy(b.plan_code); if (!plan) return err(422, "validation_failed", "Unknown plan.");
      log("subscription.updated", t.id, "subscription", t.id, { plan_code: t.plan_code }, { plan_code: plan.code });
      t.plan_code = plan.code; t.plan_name = plan.name; return send(200, { ok: true });
    }
    if ((mm = p.match(/^\/tenants\/([^/]+)\/subscription\/mark-paid$/))) {
      const b = await body(); const t = tenants.find((x) => x.id === mm[1]);
      if (b.period_end <= b.period_start) return err(422, "validation_failed", "The period must end after it starts.", { field: "period_end" });
      t.subscription_status = "active"; t.current_period_end = b.period_end;
      log("subscription.mark_paid", t.id, "subscription", t.id, null, { amount_minor: b.amount_minor, method: b.method, reference: b.reference });
      return send(201, { ok: true });
    }
    if (p === "/users" && m === "GET") {
      const qq = (q.get("q") || "").toLowerCase(), s = q.get("status"), a = q.get("admins");
      return send(200, { items: users.filter((u) => (!qq || (u.email + u.full_name).toLowerCase().includes(qq)) && (!s || u.status === s) && (a == null || String(u.is_platform_admin) === a)) });
    }
    if ((mm = p.match(/^\/users\/([^/]+)\/reset-password$/)) && m === "POST") {
      const u = users.find((x) => x.id === mm[1]);
      if (!u) return err(404, "not_found", "User not found.");
      if (u.id === "admin1") return err(409, "self_reset", "Change your own password under Account instead.");
      const temp = "Kp7d-Wm4x-Rt9q-Hb3n";
      u.must_change_password = true;
      hooks.onReset?.(u.email, temp);
      log("user.password_reset_by_admin", null, "user", u.id, null, null);
      return send(200, { temporary_password: temp });
    }
    if ((mm = p.match(/^\/users\/([^/]+)$/)) && m === "PATCH") {
      const b = await body(); const u = users.find((x) => x.id === mm[1]);
      if (u.id === "admin1" && (b.status === "disabled" || b.is_platform_admin === false)) return err(409, "self_lockout", "You cannot disable or demote your own account.");
      const before = { status: u.status, is_platform_admin: u.is_platform_admin };
      Object.assign(u, Object.fromEntries(Object.entries(b).filter(([, v]) => v != null)));
      log("user.updated", null, "user", u.id, before, b); return send(200, u);
    }
    if (p === "/plans" && m === "GET") return send(200, plans);
    if (p === "/plans" && m === "POST") {
      const b = await body();
      if (!/^[a-z0-9_-]{2,32}$/.test(b.code || "")) return err(422, "validation_failed", "Use 2–32 lowercase letters, digits, - or _ for the code.", { field: "code" });
      if (plans.some((x) => x.code === b.code)) return err(409, "conflict", "A plan with this code already exists.");
      const pl = { id: id(), index_replicas: 0, max_pages_per_crawl: 100, answer_cache_ttl_s: 86400, ...b }; plans.push(pl); log("plan.created", null, "plan", pl.id, null, b); return send(201, pl);
    }
    if ((mm = p.match(/^\/plans\/([^/]+)$/)) && m === "PATCH") {
      const b = await body(); const pl = plans.find((x) => x.id === mm[1]);
      if (b.rate_limit_rpm != null && b.rate_limit_rpm < 1) return err(422, "validation_failed", "Must be at least 1.", { field: "rate_limit_rpm" });
      const before = Object.fromEntries(Object.keys(b).map((k) => [k, pl[k]])); Object.assign(pl, b); log("plan.updated", null, "plan", pl.id, before, b); return send(200, pl);
    }
    if (p === "/providers" && m === "GET") return send(200, providers);
    if (p === "/providers" && m === "POST") {
      const b = await body(); if (!b.name) return err(422, "validation_failed", "Give the provider a name.", { field: "name" });
      const pr = { id: id(), balance_mode: "ledger", is_enabled: true, created_at: now(), balance_supported: b.kind === "openrouter", keys: [], ...b }; providers.push(pr); log("provider.created", null, "provider", pr.id, null, { name: b.name, kind: b.kind }); return send(201, pr);
    }
    // Mirrors services/providers.delete_provider: refused while any of its models exist (plans and history refer to them).
    if ((mm = p.match(/^\/providers\/([^/]+)$/)) && m === "DELETE") {
      const i = providers.findIndex((x) => x.id === mm[1]); if (i < 0) return err(404, "not_found", "Provider not found.");
      if (models.some((x) => x.provider_id === mm[1])) return err(409, "provider_in_use", "This provider can't be deleted: remove its models from every plan; it has usage history, so it can only be turned off.");
      const [gone] = providers.splice(i, 1); log("provider.deleted", null, "provider", gone.id, { name: gone.name, kind: gone.kind }, null); return send(204);
    }
    if ((mm = p.match(/^\/providers\/([^/]+)\/keys\/([^/]+)$/)) && m === "DELETE") {
      const pr = providers.find((x) => x.id === mm[1]); const k = pr && pr.keys.find((x) => x.id === mm[2]);
      if (!k) return err(404, "not_found", "Key not found.");
      if (k.status === "active") return err(409, "key_active", "Disable the key first, then delete it.");
      pr.keys = pr.keys.filter((x) => x.id !== k.id); log("provider_key.deleted", null, "provider_key", k.id, { last4: k.masked.slice(-4) }, null); return send(204);
    }
    if ((mm = p.match(/^\/providers\/([^/]+)$/)) && m === "PATCH") { const b = await body(); const pr = providers.find((x) => x.id === mm[1]); Object.assign(pr, b); log("provider.updated", null, "provider", pr.id, null, b); return send(200, pr); }
    if ((mm = p.match(/^\/providers\/([^/]+)\/keys$/))) {
      const b = await body(); const pr = providers.find((x) => x.id === mm[1]);
      if (!b.secret || b.secret.length < 8) return err(422, "validation_failed", "Paste the full API key.", { field: "secret" });
      const k = { id: id(), label: b.label, key_last4: b.secret.slice(-4), masked: "••••" + b.secret.slice(-4), status: "active", last_used_at: null, last_test_at: null, last_test_ok: null, created_at: now() };
      pr.keys.push(k); log("provider_key.added", null, "provider_key", k.id, null, { label: b.label, last4: k.key_last4 }); return send(201, k);
    }
    if ((mm = p.match(/^\/providers\/([^/]+)\/keys\/([^/]+)\/status$/))) { const b = await body(); const k = providers.find((x) => x.id === mm[1]).keys.find((x) => x.id === mm[2]); k.status = b.status; log("provider_key.status", null, "provider_key", k.id, null, b); return send(204); }
    if ((mm = p.match(/^\/providers\/([^/]+)\/keys\/([^/]+)\/test$/))) {
      const k = providers.find((x) => x.id === mm[1]).keys.find((x) => x.id === mm[2]);
      await new Promise((r) => setTimeout(r, 600));
      const ok = k.status === "active";
      k.last_test_at = now(); k.last_test_ok = ok;
      return send(200, ok ? { ok: true, detail: "ok", latency_ms: 412 } : { ok: false, detail: "The provider rejected the key (401).", latency_ms: 188 });
    }
    if ((mm = p.match(/^\/providers\/([^/]+)\/balance$/))) {
      const pr = providers.find((x) => x.id === mm[1]);
      return send(200, { provider_id: pr.id, window_days: 30, keys: pr.keys.map((k, i) => ({ key_id: k.id, masked: k.masked, source: pr.kind === "openrouter" ? "provider" : "ledger", estimated: pr.kind !== "openrouter",
        spend_micros: k.status === "active" ? 18420000 / (i + 1) : 0, requests: 9000, sparkline: k.status === "active" ? spark(600000 / (i + 1)) : Array(30).fill(0), balance_micros: pr.kind === "openrouter" ? 41250000 : null })) });
    }
    if (p === "/keys/rotate-kek") { log("keys.rewrapped", null, "kek", "k2", null, { rewrapped: 3 }); return send(200, { rewrapped: 3, active_kek_id: "k2" }); }
    if (p === "/models" && m === "GET") return send(200, models);
    if (p === "/models" && m === "POST") {
      const b = await body(); const pr = providers.find((x) => x.id === b.provider_id);
      const md = { id: id(), provider_name: pr.name, is_enabled: true, ...b, current_price: b.price ? { ...b.price } : null }; models.push(md); log("model.created", null, "model", md.id, null, { model_name: b.model_name }); return send(201, md);
    }
    if ((mm = p.match(/^\/models\/([^/]+)\/prices$/))) { const b = await body(); const md = models.find((x) => x.id === mm[1]); const before = md.current_price; md.current_price = b; log("model.price_added", null, "model", md.id, before, b); return send(204); }
    if (p === "/embedding-profiles" && m === "POST") {
      const b = await body();
      if (b.backend === "hosted" && !b.provider_id) return err(422, "validation_failed", "Choose the provider that serves this model.", { field: "provider_id" });
      const pf = { id: id(), name: b.name, backend: b.backend, model_name: b.model_name, dimension: b.dimension, is_private: b.backend === "local_tei", is_default: false };
      if (b.make_default) { profiles.filter((x) => x.is_private === pf.is_private).forEach((x) => (x.is_default = false)); pf.is_default = true; }
      profiles.push(pf); log("embedding_profile.created", null, "embedding_profile", pf.id, null, { name: b.name }); return send(201, pf);
    }
    if ((mm = p.match(/^\/plans\/([^/]+)\/models$/)) && m === "PUT") {
      const b = await body(); const pl = plans.find((x) => x.id === mm[1]); const before = pl.model_ids; pl.model_ids = b.model_ids;
      log("plan.models_set", null, "plan", pl.id, { models: before }, { models: b.model_ids }); return send(204);
    }
    if (p === "/embedding-profiles") return send(200, profiles);
    if ((mm = p.match(/^\/embedding-profiles\/([^/]+)\/default$/))) { const pf = profiles.find((x) => x.id === mm[1]); profiles.filter((x) => x.is_private === pf.is_private).forEach((x) => (x.is_default = false)); pf.is_default = true; return send(200, pf); }
    if (p === "/audit") {
      const a = q.get("action"), t = q.get("tenant_id"), before = Number(q.get("before_id") || 0), lim = Number(q.get("limit") || 50);
      return send(200, { items: audit.filter((x) => (!a || x.action.startsWith(a)) && (!t || x.tenant_id === t) && (!before || x.id < before)).slice(0, lim) });
    }
    return err(404, "not_found", "Not found.");
  };
  handle.plans = plans;
  return handle;
}
