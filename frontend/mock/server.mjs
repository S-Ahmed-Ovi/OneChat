// Mock OneChat API for UI development, screenshots and browser tests. NOT the real backend: answers are canned
// (from the fictional Acme Cloud demo), numbers are generated. It mirrors the real endpoints' shapes and the
// widget's per-key CORS so the widget can be tested cross-origin.
//   node mock/server.mjs          console + API on :8090, demo customer site on :8091
import { createServer } from "node:http";
import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { createPlatform } from "./platform.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const dist = join(here, "..", "dist");
const API_PORT = Number(process.env.MOCK_PORT || 8090);
const SITE_PORT = Number(process.env.MOCK_SITE_PORT || 8091);
const SITE = `http://localhost:${SITE_PORT}`;
const TID = "0193f0a1-0000-7000-8000-00000000ac01";
const PK = "oc_pk_acmeDemo000000000000000";
const TYPES = { ".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml", ".woff": "font/woff", ".png": "image/png", ".json": "application/json" };

// ------------------------------------------------------------------------------------------- state
let seq = 1;
const id = () => `0193f0a1-0000-7000-8000-${String(seq++).padStart(12, "0")}`;
const now = () => new Date().toISOString();
const ago = (h) => new Date(Date.now() - h * 3600e3).toISOString();
const state = {
  slow: 1,
  overQuota: false,
  settings: {
    version: 3,
    data: {
      bot_name: "Acme Assistant", brand_color: "#A8156A", default_language: "bn", languages: ["bn", "en"],
      welcome: { en: "Hi! I can help with Acme Cloud plans, billing, backups and support.", bn: "হ্যালো! অ্যাকমি ক্লাউডের প্ল্যান, বিলিং, ব্যাকআপ ও সাপোর্ট নিয়ে প্রশ্ন করুন।" },
      suggestions: { en: ["How do refunds work?", "How often are backups made?", "Which payment methods do you accept?"], bn: ["রিফান্ড কীভাবে পাব?", "বিকাশে পেমেন্ট করা যায়?"] },
      topics: { en: "hosting plans and prices, billing and refunds, domains, SSL, email, backups, security and support", bn: "হোস্টিং প্ল্যান, বিলিং, ব্যাকআপ ও সাপোর্ট" },
      widget: { position: "bottom-right", show_powered_by: true, logo_url: null, avatar_url: null }, cache: { enabled: true },
    },
    history: [3, 2, 1].map((v, i) => ({ version: v, is_active: i === 0, created_by: null, created_at: ago(24 * (i * 5 + 1)) })),
  },
  documents: [
    ["Billing, payments and refunds", "billing-and-refunds.md", "ready", 4210, 1, 9, ["en"]],
    ["বিলিং ও পেমেন্ট নির্দেশিকা", "billing-bn.md", "ready", 5120, 1, 7, ["bn"]],
    ["Backups and security", "backups-and-security.pdf", "ready", 182340, 3, 11, ["en"]],
    ["Plans and pricing", "plans-and-pricing.docx", "ready", 48211, 2, 8, ["en"]],
    ["Data centres", "data-centres.csv", "ready", 1310, 1, 4, ["en"]],
    ["সাপোর্ট নির্দেশিকা (scanned)", "support-scan.pdf", "embedding", 2210400, 6, null, ["bn"]],
    ["Old price list 2023", "prices-2023.xls", "failed", 23552, null, null, []],
  ].map(([title, fn, status, size, pages, chunks, langs], i) => ({
    id: id(), title, original_filename: fn, source_type: "upload", status, size_bytes: size, page_count: pages, chunk_count: chunks,
    languages: langs, progress: status === "embedding" ? 62 : status === "ready" ? 100 : 0,
    status_reason: status === "failed" ? "This old Excel format could not be read. Save it as .xlsx and upload again." : null,
    updated_at: ago(i * 7 + 2), created_at: ago(i * 7 + 3),
  })),
  webSources: [{ id: id(), root_url: "https://help.acmecloud.example/", registered_domain: "acmecloud.example", include_patterns: ["/articles/*"], exclude_patterns: [],
    max_depth: 3, max_pages: 300, recrawl_seconds: 7 * 86400, is_enabled: true, last_crawl_at: ago(30), last_status: "succeeded", last_error: null,
    next_crawl_at: new Date(Date.now() + 5 * 86400e3).toISOString(), pages_seen: 64, pages_indexed: 58, created_at: ago(400) }],
  faqs: [
    ["Do you offer a free trial?", "There is no free trial, but monthly plans can be refunded within 7 days of the first payment.", "ফ্রি ট্রায়াল আছে?", "ফ্রি ট্রায়াল নেই, তবে মাসিক প্ল্যানে প্রথম পেমেন্টের ৭ দিনের মধ্যে রিফান্ড পাওয়া যায়।", null],
    ["What are your support hours?", "Live chat and phone support are open every day from 9 am to 9 pm (Dhaka time).", "সাপোর্ট কখন খোলা থাকে?", "লাইভ চ্যাট ও ফোন সাপোর্ট প্রতিদিন সকাল ৯টা থেকে রাত ৯টা পর্যন্ত খোলা।", "en"],
    ["Can I pay with bKash?", "Yes. bKash, Nagad, Visa, Mastercard and bank transfer are accepted.", "বিকাশে পেমেন্ট করা যায়?", "হ্যাঁ। বিকাশ, নগদ, ভিসা, মাস্টারকার্ড ও ব্যাংক ট্রান্সফারে পেমেন্ট করা যায়।", null],
  ].map(([qe, ae, qb, ab, tr], i) => ({ id: id(), question_en: qe, answer_en: ae, question_bn: qb, answer_bn: ab, aliases: [], translated_from: tr, is_enabled: true, source: "manual", sort_order: i, created_at: ago(100), updated_at: ago(50) })),
  glossary: [
    { id: id(), canonical: "bKash", variants_en: ["bkash"], variants_roman: ["bikash", "bikas"], variants_bn: ["বিকাশ"], expand_en: "mobile wallet", expand_bn: "মোবাইল ওয়ালেট", in_scope: true },
    { id: id(), canonical: "Growth plan", variants_en: ["growth"], variants_roman: ["groth"], variants_bn: ["গ্রোথ"], expand_en: "", expand_bn: "", in_scope: true },
  ],
  patterns: [{ id: id(), name: "invoice", kind: "regex", pattern: "INV-?\\d{6}", keywords: [], normalize: "upper_nospace", mode: "boost", boost: 2, is_enabled: true }],
  demoKey: true,                  // the landing page's live demo uses the Acme key (ONECHAT_DEMO_WIDGET_KEY)
  style: { tone: "friendly", length: "normal", address: "apni", emoji: "never", role: "support", unknown: "say", contact: "", avoid: [], note: "" },
  styleVersion: 7,
  keys: [{ id: id(), public_key: PK, name: "Main website", allowed_origins: [SITE, `http://localhost:${API_PORT}`, "https://www.acmecloud.example"], rate_limit_rpm: null, is_enabled: true, created_at: ago(300), revoked_at: null }],
  messages: [],
};

// ------------------------------------------------------------------------------------------- canned answers
const ANSWERS = [
  { m: /refund|ফেরত|রিফান্ড|ferot/i, en: "Monthly plans can be refunded within **7 days** of the first payment, and yearly plans within **30 days** [S1]. Renewals are not refundable.\n\nTo ask for one:\n1. Open **Billing > Invoices**.\n2. Choose **Request refund** and pick a reason.\n\nApproved refunds reach the original payment method within 10 working days [S1].",
    bn: "মাসিক প্ল্যানে প্রথম পেমেন্টের **৭ দিনের** মধ্যে এবং বার্ষিক প্ল্যানে **৩০ দিনের** মধ্যে রিফান্ড চাওয়া যায় [S1]। নবায়নের পেমেন্ট ফেরতযোগ্য নয়।\n\nঅনুমোদিত রিফান্ড ১০ কার্যদিবসের মধ্যে একই পেমেন্ট মাধ্যমে ফেরত যায়; বিকাশ বা নগদের টাকা একই ওয়ালেট নম্বরে আসে [S1]।",
    src: [{ id: 1, doc_id: "d1", title: "Billing, payments and refunds", section: "Refund policy", cited: true }], bnsrc: [{ id: 1, title: "বিলিং ও পেমেন্ট নির্দেশিকা", section: "রিফান্ড", cited: true }] },
  { m: /backup|ব্যাকআপ/i, en: "Every website and database is backed up automatically [S1]:\n\n| Plan | How often | Kept for |\n|---|---|---|\n| Starter | daily | 7 days |\n| Growth | daily | 14 days |\n| Business | hourly | 30 days |\n\nBackups are stored in a different data centre from your website [S1].",
    bn: "প্রতিটি ওয়েবসাইট ও ডেটাবেস স্বয়ংক্রিয়ভাবে ব্যাকআপ হয়। স্টার্টার ও গ্রোথে দিনে একবার, বিজনেসে প্রতি ঘণ্টায় [S1]।",
    src: [{ id: 1, title: "Backups and security", section: "Automatic backups", page: 1, cited: true }] },
  { m: /pay|bkash|bikash|বিকাশ|পেমেন্ট/i, en: "Acme Cloud accepts bKash, Nagad, Visa and Mastercard, and bank transfer [S1]. Card and wallet payments are confirmed instantly; bank transfers take up to 2 working days [S1].",
    bn: "বিকাশ, নগদ, ভিসা, মাস্টারকার্ড ও ব্যাংক ট্রান্সফারে পেমেন্ট করা যায় [S1]। কার্ড ও ওয়ালেটের পেমেন্ট সাথে সাথে নিশ্চিত হয়; ব্যাংক ট্রান্সফারে সর্বোচ্চ ২ কার্যদিবস লাগে [S1]।",
    src: [{ id: 1, title: "Billing, payments and refunds", section: "Payment methods", cited: true }], cache: "faq_exact" },
];
const BN = /[ঀ-৿]/;
function answerFor(q) {
  const lang = BN.test(q) ? "bn" : /\b(ki|kivabe|kotodin|lage|ache|koto)\b/i.test(q) ? "bn" : "en";
  const a = ANSWERS.find((x) => x.m.test(q));
  if (!a) return { lang, outcome: "out_of_scope", text: lang === "bn" ? "দুঃখিত, এ বিষয়ে আমার কাছে তথ্য নেই। support@acmecloud.example ঠিকানায় ইমেইল করুন।" : "Sorry, I don't have information about that. Please email support@acmecloud.example.", sources: [], cache: null };
  return { lang, outcome: "answered", text: a[lang], sources: lang === "bn" && a.bnsrc ? a.bnsrc : a.src, cache: a.cache || null };
}

// ------------------------------------------------------------------------------------------- analytics (deterministic)
function rnd(seed) { let s = seed; return () => (s = (s * 16807) % 2147483647) / 2147483647; }
function analytics(days, channel) {
  const r = rnd(42 + days + channel.length);
  const series = [];
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(Date.now() - i * 86400e3);
    const wk = [0.7, 1, 1.05, 1.1, 1.08, 0.95, 0.6][d.getUTCDay()];
    const base = channel === "playground" ? 6 : 42 + (days - i) * 0.6;
    const answers = Math.round(base * wk * (0.8 + r() * 0.4));
    const answered = Math.round(answers * (0.84 + r() * 0.1));
    const errors = r() > 0.85 ? 1 : 0;
    const cache = Math.round(answers * (0.42 + r() * 0.18));
    series.push({ day: d.toISOString().slice(0, 10), answers, answered, unanswered: answers - answered - errors, errors, cache_hits: cache,
      p50_ms: Math.round(780 + r() * 260), p95_ms: Math.round(2300 + r() * 900), p95_first_ms: Math.round(900 + r() * 300),
      tokens: answers * 1450, cost_micros: Math.round((answers - cache) * 420 + r() * 300), thumbs_up: Math.round(answers * 0.12), thumbs_down: Math.round(answers * 0.02) });
  }
  const sum = (k) => series.reduce((a, d) => a + d[k], 0);
  const n = sum("answers"), rated = sum("thumbs_up") + sum("thumbs_down");
  const totals = { answers: n, answered: sum("answered"), unanswered: sum("unanswered"), errors: sum("errors"), cache_hits: sum("cache_hits"), tokens: sum("tokens"),
    cost_micros: sum("cost_micros"), thumbs_up: sum("thumbs_up"), thumbs_down: sum("thumbs_down"), answer_rate: n ? +(sum("answered") / n).toFixed(4) : null,
    cache_hit_rate: n ? +(sum("cache_hits") / n).toFixed(4) : null, satisfaction: rated ? +(sum("thumbs_up") / rated).toFixed(4) : null, cost_usd: +(sum("cost_micros") / 1e6).toFixed(4) };
  return {
    days, channel, series, totals,
    latency: { live_p50: 1240, live_p95: 2980, cached_p50: 38, cached_p95: 112, first_p95: 1120 },
    top_questions: [["refund kotodin lage", 41, "answered"], ["how do refunds work?", 33, "answered"], ["বিকাশে পেমেন্ট করা যায়?", 29, "answered"], ["how often are backups made?", 21, "answered"], ["ssl certificate free?", 17, "answered"], ["can i transfer my domain from namecheap", 9, "out_of_scope"]]
      .map(([q, c, o]) => ({ question: q, count: c, last_asked: ago(c / 10), outcome: o })),
    unanswered: [["do you sell gaming servers?", 7, "out_of_scope", "en"], ["ওয়ার্ডপ্রেস মাইগ্রেশন ফ্রি?", 5, "no_answer", "bn"], ["windows vps ache?", 4, "out_of_scope", "bn"], ["discount for students", 3, "no_answer", "en"]]
      .map(([q, c, o, l]) => ({ question: q, count: c, last_asked: ago(c * 3), outcome: o, lang: l })),
    languages: [{ lang: "bn", count: Math.round(n * 0.58) }, { lang: "en", count: Math.round(n * 0.42) }],
    quota: { used_this_month: 1184 },
  };
}

// ------------------------------------------------------------------------------------------- http helpers
const sleep = (ms) => new Promise((r) => setTimeout(r, ms * state.slow));
function send(res, status, body, headers = {}) {
  const data = body === undefined ? "" : typeof body === "string" ? body : JSON.stringify(body);
  res.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store", ...headers });
  res.end(data);
}
const err = (res, status, code, message, extra = {}) => send(res, status, { error: { code, message, request_id: "mock", details: extra.details || {} } }, extra.headers);
async function body(req) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const raw = Buffer.concat(chunks);
  if ((req.headers["content-type"] || "").includes("json")) { try { return JSON.parse(raw.toString() || "{}"); } catch { return {}; } }
  return raw;
}
function serveFile(res, file, extra = {}) {
  if (!existsSync(file) || !statSync(file).isFile()) return err(res, 404, "not_found", "Not found.");
  res.writeHead(200, { "Content-Type": TYPES[extname(file)] || "application/octet-stream", "Cache-Control": "no-store", ...extra });
  res.end(readFileSync(file));
}
function sseStart(res, cors = {}) {
  res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store", ...cors });
  return (ev) => res.write(`event: ${ev.type}\ndata: ${JSON.stringify(ev)}\n\n`);
}
async function streamText(emit, text) {
  const parts = text.match(/\S+\s*/g) || [];
  for (let i = 0; i < parts.length; i += 3) { emit({ type: "delta", text: parts.slice(i, i + 3).join("") }); await sleep(35); }
}

// ------------------------------------------------------------------------------------------- widget API (CORS per key)
function widgetCors(req) {
  // like the API: a same-origin GET carries no Origin header, so Sec-Fetch-Site tells us it is this server's own page
  const origin = req.headers.origin || (req.headers["sec-fetch-site"] === "same-origin" ? `http://localhost:${API_PORT}` : undefined);
  const key = state.keys[0];
  return origin && key.allowed_origins.includes(origin) && !key.revoked_at ? origin : null;
}
async function widgetApi(req, res, path) {
  const origin = req.headers.origin || "";
  if (req.method === "OPTIONS") {
    res.writeHead(204, { "Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "GET, POST", "Access-Control-Allow-Headers": "Authorization, Content-Type", "Access-Control-Max-Age": "600", Vary: "Origin" });
    return res.end();
  }
  const ok = widgetCors(req);
  const cors = ok ? { "Access-Control-Allow-Origin": ok, Vary: "Origin" } : { Vary: "Origin" };
  if (!ok) return err(res, 403, "origin_not_allowed", "This widget can only be used on the sites its owner allowed.", { headers: cors });
  const s = state.settings.data;
  const cfg = () => ({ bot_name: s.bot_name, brand_color: s.brand_color, on_brand: onBrand(s.brand_color), link_color: contrast(s.brand_color, "#FFFFFF") >= 4.5 ? s.brand_color : "#16121A",
    position: s.widget.position, show_powered_by: s.widget.show_powered_by, logo_url: s.widget.logo_url, avatar_url: s.widget.avatar_url,
    default_language: s.default_language, languages: ["bn", "en"], welcome: s.welcome, suggestions: s.suggestions, ui: UI });
  if (path === "/v1/widget/config") return send(res, 200, cfg(), cors);
  if (path === "/v1/widget/session") return send(res, 200, { token: "mock-widget-token", expires_in: 900, config: cfg() }, cors);
  if (!(req.headers.authorization || "").startsWith("Bearer mock-widget-token")) return err(res, 401, "widget_session_expired", "The chat session expired.", { headers: cors });
  const b = await body(req);
  if (path === "/v1/widget/feedback") { send(res, 204, undefined, cors); return; }
  if (path === "/v1/widget/chat") {
    const emit = sseStart(res, cors);
    const conv = b.conversation_id || id();
    emit({ type: "meta", conversation_id: conv, request_id: "mock" });
    if (state.overQuota) {
      const lang = b.lang || "bn";
      emit({ type: "delta", text: UI[lang].over_quota });
      emit({ type: "done", outcome: "over_quota", reply_lang: lang, message_id: null, notice: "over_quota" });
      return res.end();
    }
    const a = answerFor(String(b.question || ""));
    if (!a.cache) { emit({ type: "status", stage: "searching" }); await sleep(500); }
    await streamText(emit, a.text);
    emit({ type: "sources", items: a.sources.map(({ doc_id, ...x }) => x) });
    emit({ type: "done", outcome: a.outcome, reply_lang: a.lang, message_id: id(), cached: Boolean(a.cache) });
    return res.end();
  }
  return err(res, 404, "not_found", "Not found.", { headers: cors });
}

// ------------------------------------------------------------------------------------------- console API
function lum(hex) { const c = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; const h = hex.replace("#", ""); const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)); return 0.2126 * c(r) + 0.7152 * c(g) + 0.0722 * c(b); }
function contrast(a, b) { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); }
function onBrand(hex) { return ["#FFFFFF", "#16121A", "#000000"].find((c) => c === "#000000" || contrast(hex, c) >= 4.5); }
const UI = JSON.parse(readFileSync(join(here, "ui-strings.json"), "utf8"));

// Two demo accounts: the Acme Cloud owner, and a platform admin (no workspace of their own).
const ACCOUNTS = { "owner@acmecloud.example": "owner", "admin@onechat.example": "admin" };
const tempPasswords = {};          // email -> temporary password issued by an admin
const mustChange = { owner: false };
const platform = createPlatform(TID, { onReset: (email, temp) => { tempPasswords[email] = temp; if (ACCOUNTS[email] === "owner") mustChange.owner = true; } });

async function consoleApi(req, res, path, url) {
  const m = req.method;
  if (path === "/v1/auth/login" && m === "POST") {
    const b = await body(req);
    const email = String(b.email || "").toLowerCase();
    const who = ACCOUNTS[email];
    const okPw = tempPasswords[email] ? b.password === tempPasswords[email] : b.password === "demo-password";
    if (!who || !okPw) return err(res, 401, "invalid_credentials", "The email or password is not right.");
    return send(res, 200, { access_token: `mock-${who}-token`, token_type: "bearer", expires_in: 900, user: me(who).user }, { "Set-Cookie": `oc_refresh=${who}; Path=/v1/auth; HttpOnly; SameSite=Lax` });
  }
  if (path === "/v1/legal/processing-notice") {
    const bn = url.searchParams.get("lang") === "bn";
    return send(res, 200, { version: 1, lang: bn ? "bn" : "en", body: bn ? "OneChat আপনার নথি ও প্রশ্ন শুধু উত্তর দেওয়ার জন্য প্রক্রিয়া করে।" : "OneChat processes your documents and visitors' questions only to answer them. Hosted AI providers receive the text needed for each answer and do not train on it.", published_at: now() });
  }
  if (path === "/v1/auth/register" && m === "POST") {
    const b = await body(req);
    if (!b.accept_notice) return err(res, 422, "validation_failed", "Accept the data-processing notice to continue.", { details: { field: "accept_notice" } });
    if (String(b.password || "").length < 10) return err(res, 422, "validation_failed", "Use at least 10 characters.", { details: { field: "password" } });
    if (ACCOUNTS[String(b.email).toLowerCase()]) return err(res, 409, "conflict", "An account with this email already exists. Sign in instead.", { details: { field: "email" } });
    newAccount = { email: String(b.email).toLowerCase(), full_name: b.full_name, company: b.company };
    return send(res, 201, { access_token: "mock-new-token", token_type: "bearer", expires_in: 900, tenant: { id: NEW_TID, name: b.company, status: "pending" } }, { "Set-Cookie": "oc_refresh=new; Path=/v1/auth; HttpOnly; SameSite=Lax" });
  }
  if (path === "/v1/public/plans") {
    return send(res, 200, platform.plans.filter((x) => x.is_public).map(({ code, name, monthly_messages, max_documents, max_storage_bytes, max_web_sources, max_concurrent_chats, allows_private_processing, price_minor, currency }) =>
      ({ code, name, monthly_messages, max_documents, max_storage_bytes, max_web_sources, max_concurrent_chats, allows_private_processing, price_minor, currency })));
  }
  if (path === "/v1/public/site") return send(res, 200, { demo_widget_key: state.demoKey ? PK : null });
  if (path === "/v1/auth/refresh") {
    const who = /oc_refresh=(owner|admin|new)/.exec(req.headers.cookie || "")?.[1];
    return who ? send(res, 200, { access_token: `mock-${who}-token`, expires_in: 900 }) : err(res, 401, "unauthenticated", "Sign in to continue.");
  }
  if (path === "/v1/auth/logout") return send(res, 204, undefined, { "Set-Cookie": "oc_refresh=; Path=/v1/auth; Max-Age=0" });
  const who = /^Bearer mock-(owner|admin|new)-token$/.exec(req.headers.authorization || "")?.[1];
  if (!who) return err(res, 401, "unauthenticated", "Sign in to continue.");
  if (path === "/v1/me" && m === "PATCH") {
    const b = await body(req);
    if (!String(b.full_name || "").trim()) return err(res, 422, "validation_failed", "Enter your name.", { details: { field: "full_name" } });
    profiles[who] = { full_name: b.full_name, locale: b.locale };
    return send(res, 200, me(who).user);
  }
  if (path === "/v1/me/password" && m === "POST") {
    const b = await body(req);
    const email = me(who).user.email;
    const current = tempPasswords[email] || "demo-password";
    if (b.current_password !== current) return err(res, 422, "wrong_password", "The current password is not correct.", { details: { field: "current_password" } });
    if (String(b.new_password || "").length < 10) return err(res, 422, "validation_failed", "Use at least 10 characters.", { details: { field: "new_password" } });
    delete tempPasswords[email];
    mustChange[who] = false;
    return send(res, 200, { access_token: `mock-${who}-token`, token_type: "bearer", expires_in: 900, user: me(who).user });
  }
  if (path === "/v1/me") return send(res, 200, me(who));
  if (mustChange[who]) return err(res, 403, "password_change_required", "Choose a new password to continue.");
  if (who === "new") {   // a just-registered workspace waiting for approval: empty analytics, nothing else
    if (path === `/v1/tenants/${NEW_TID}/analytics`) return send(res, 200, forTenant(analytics(0, "all")));
    return err(res, 403, "tenant_not_active", "This workspace is waiting for approval.");
  }
  if (path.startsWith("/v1/platform/")) {
    if (who !== "admin") return err(res, 403, "forbidden", "Only platform admins can do this.");
    await sleep(100);
    return platform(path, m, url.searchParams, () => body(req), (status, data) => send(res, status, data), (status, code, message, details) => err(res, status, code, message, { details }));
  }
  if (who !== "owner") return err(res, 403, "forbidden", "You are not a member of this workspace.");
  const base = `/v1/tenants/${TID}`;
  if (!path.startsWith(base)) return err(res, 404, "not_found", "Not found.");
  const p = path.slice(base.length);
  const q = url.searchParams;
  await sleep(120);
  if (p === "/export") {   // an empty but valid zip; the real one holds JSON Lines and original files
    res.writeHead(200, { "Content-Type": "application/zip", "Content-Disposition": 'attachment; filename="onechat-export-acme-cloud.zip"' });
    return res.end(Buffer.from("504b0506" + "00".repeat(18), "hex"));
  }
  if (p === "/analytics") return send(res, 200, forTenant(analytics(Number(q.get("days") || 30), q.get("channel") || "all")));
  if (p === "/documents" && m === "GET") return send(res, 200, state.documents);
  if (p === "/documents" && m === "POST") {
    const raw = await body(req);
    const doc = { id: id(), title: q.get("filename").replace(/\.[^.]+$/, ""), original_filename: q.get("filename"), source_type: "upload", status: "parsing", progress: 10,
      size_bytes: raw.length, page_count: null, chunk_count: null, languages: [], updated_at: now(), created_at: now() };
    state.documents.unshift(doc);
    setTimeout(() => Object.assign(doc, { status: "embedding", progress: 60 }), 1500);
    setTimeout(() => Object.assign(doc, { status: "ready", progress: 100, page_count: 1, chunk_count: 3, languages: ["en"], updated_at: now() }), 3500);
    return send(res, 202, doc);
  }
  let mm;
  if ((mm = p.match(/^\/documents\/([^/]+)$/)) && m === "DELETE") { state.documents = state.documents.filter((d) => d.id !== mm[1]); return send(res, 204); }
  if ((mm = p.match(/^\/documents\/([^/]+)\/reindex$/))) { const d = state.documents.find((x) => x.id === mm[1]); Object.assign(d, { status: "queued", progress: 0 }); setTimeout(() => Object.assign(d, { status: "ready", progress: 100 }), 2500); return send(res, 202, { job_id: id() }); }
  if (p === "/web-sources" && m === "GET") return send(res, 200, state.webSources);
  if (p === "/web-sources" && m === "POST") {
    const b = await body(req);
    if (!/^https:\/\//.test(b.root_url || "")) return err(res, 422, "validation_failed", "Use a full address starting with https://", { details: { field: "root_url" } });
    const s = { id: id(), ...b, registered_domain: new URL(b.root_url).hostname, is_enabled: true, last_status: "running", last_crawl_at: now(), pages_seen: 0, pages_indexed: 0, created_at: now(), next_crawl_at: null };
    state.webSources.push(s);
    setTimeout(() => Object.assign(s, { last_status: "succeeded", pages_seen: 12, pages_indexed: 11 }), 4000);
    return send(res, 201, s);
  }
  if ((mm = p.match(/^\/web-sources\/([^/]+)(\/crawl)?$/))) {
    const s = state.webSources.find((x) => x.id === mm[1]);
    if (m === "DELETE") { state.webSources = state.webSources.filter((x) => x !== s); return send(res, 204); }
    if (mm[2]) { s.last_status = "running"; setTimeout(() => { s.last_status = "succeeded"; s.last_crawl_at = now(); }, 3000); return send(res, 202, { job_id: id() }); }
    Object.assign(s, await body(req)); return send(res, 200, s);
  }
  if (p === "/faqs" && m === "GET") return send(res, 200, state.faqs);
  if (p === "/faqs" && m === "POST") {
    const b = await body(req);
    if (!b.question_en && !b.question_bn) return err(res, 422, "validation_failed", "Write the question in at least one language.", { details: { field: "question_en" } });
    const f = { id: id(), ...b, translated_from: null, source: "manual", created_at: now(), updated_at: now() };
    state.faqs.push(f); return send(res, 201, f);
  }
  if ((mm = p.match(/^\/faqs\/([^/]+)$/))) {
    if (m === "DELETE") { state.faqs = state.faqs.filter((f) => f.id !== mm[1]); return send(res, 204); }
    const f = state.faqs.find((x) => x.id === mm[1]); Object.assign(f, await body(req)); return send(res, 200, f);
  }
  if (p === "/faqs/import") { await body(req); return send(res, 200, { created: 2, errors: [{ row: 4, problem: "missing question" }] }); }
  if (p === "/glossary" && m === "GET") return send(res, 200, state.glossary);
  if (p === "/glossary" && m === "PUT") { const b = await body(req); const g = { id: id(), ...b }; state.glossary = state.glossary.filter((x) => x.canonical !== b.canonical).concat(g); return send(res, 200, g); }
  if ((mm = p.match(/^\/glossary\/([^/]+)$/))) { state.glossary = state.glossary.filter((x) => x.id !== mm[1]); return send(res, 204); }
  if (p === "/entity-patterns" && m === "GET") return send(res, 200, state.patterns);
  if (p === "/entity-patterns" && m === "PUT") { const b = await body(req); const g = { id: id(), ...b }; state.patterns.push(g); return send(res, 200, g); }
  if ((mm = p.match(/^\/entity-patterns\/([^/]+)$/))) { state.patterns = state.patterns.filter((x) => x.id !== mm[1]); return send(res, 204); }
  if (p === "/assistant-style") {
    if (m === "PUT") {
      const b = await body(req);
      if (b.expected_version != null && b.expected_version !== state.styleVersion) return err(res, 409, "settings_changed", "Someone else saved these settings. Reload to see their changes.");
      const st = b.style || {};
      const bad = styleError(st);
      if (bad) return err(res, 422, "validation_failed", bad.message, { details: bad.details });
      state.style = { ...state.style, ...st };
      state.styleVersion += 1;
    }
    return send(res, 200, { style: state.style, options: STYLE_OPTIONS, settings_version: state.styleVersion, preview: stylePreview(state.style) });
  }
  if (p === "/settings" && m === "GET") return send(res, 200, settingsOut());
  if (p === "/settings" && m === "PUT") {
    const b = await body(req);
    if (b.expected_version != null && b.expected_version !== state.settings.version) return err(res, 409, "settings_changed", "Someone else saved these settings. Reload to see their changes.");
    if (!/^#[0-9a-fA-F]{6}$/.test(b.data.brand_color || "")) return err(res, 422, "validation_failed", "Use a colour such as #A8156A.", { details: { field: "brand_color" } });
    if (!String(b.data.bot_name || "").trim()) return err(res, 422, "validation_failed", "This field is required.", { details: { field: "bot_name" } });
    state.settings.version += 1;
    state.settings.data = { ...b.data, brand_color: b.data.brand_color.toUpperCase() };
    state.settings.history.unshift({ version: state.settings.version, is_active: true, created_by: null, created_at: now() });
    state.settings.history.slice(1).forEach((h) => (h.is_active = false));
    return send(res, 200, settingsOut());
  }
  if ((mm = p.match(/^\/settings\/images\/(logo|avatar)$/))) {
    const raw = await body(req);
    if (raw.length > 512 * 1024) return err(res, 422, "validation_failed", "Images must be 512 KB or smaller.");
    images[mm[1]] = raw;
    return send(res, 200, { url: `http://localhost:${API_PORT}/assets/brand/mock/${mm[1]}.png?v=${Date.now()}`, bytes: raw.length, kind: mm[1] });
  }
  if (p === "/widget-keys" && m === "GET") return send(res, 200, state.keys);
  if (p === "/widget-keys" && m === "POST") {
    const b = await body(req);
    const bad = (b.allowed_origins || []).find((o) => !/^https?:\/\/[^/]+$/.test(o));
    if (bad) return err(res, 422, "validation_failed", `“${bad}” is not an origin. Use the scheme and host only, e.g. https://www.example.com`);
    const k = { id: id(), public_key: "oc_pk_" + Math.random().toString(36).slice(2, 26).padEnd(24, "x"), name: b.name, allowed_origins: b.allowed_origins, rate_limit_rpm: null, is_enabled: true, created_at: now(), revoked_at: null };
    state.keys.push(k); return send(res, 201, k);
  }
  if ((mm = p.match(/^\/widget-keys\/([^/]+)(\/snippet)?$/))) {
    const k = state.keys.find((x) => x.id === mm[1]);
    if (!k) return err(res, 404, "not_found", "Widget key not found.");
    if (mm[2]) return send(res, 200, { html: `<script src="http://localhost:${API_PORT}/widget/onechat.js" data-key="${k.public_key}" defer></script>`, javascript: "window.OneChat && window.OneChat.open();  // open the chat from your own button\nwindow.OneChat && window.OneChat.setLanguage('en');", public_key: k.public_key });
    if (m === "DELETE") { k.revoked_at = now(); return send(res, 204); }
    Object.assign(k, await body(req)); return send(res, 200, k);
  }
  if (p === "/playground/chat") return playground(req, res);
  if ((mm = p.match(/^\/playground\/messages\/([^/]+)\/feedback$/))) return send(res, 204);
  return err(res, 404, "not_found", "Not found.");
}
const images = {};
// Same deny-list as backend onechat/core/redact.py: workspace users never see model, tokens or model cost.
const HIDDEN = new Set(["model", "model_id", "model_name", "models", "embedding_model", "tokens", "tokens_in", "tokens_out", "tokens_cached_in", "saved_tokens", "cost", "cost_micros", "cost_usd", "cost_usd_est", "price", "prices"]);
function forTenant(o) {
  if (Array.isArray(o)) return o.map(forTenant);
  if (o && typeof o === "object") return Object.fromEntries(Object.entries(o).filter(([k]) => !HIDDEN.has(k)).map(([k, v]) => [k, forTenant(v)]));
  return o;
}
function settingsOut() { return { version: state.settings.version, data: state.settings.data, palette: { on_brand: onBrand(state.settings.data.brand_color), on_brand_contrast: +contrast(state.settings.data.brand_color, onBrand(state.settings.data.brand_color)).toFixed(2) }, ui: UI, history: state.settings.history }; }
let newAccount = null;
const NEW_TID = "0190f2a0-7c11-7d40-9a55-6e1c2b3d4f5a";
const STYLE_TEXT = {
  tone: { friendly: ["Friendly", "Use a warm, friendly and helpful tone."], professional: ["Professional", "Use a clear, polite and professional tone."], formal: ["Formal", "Use a formal, respectful tone. Avoid casual phrases."] },
  length: { short: ["Short", "Keep answers to two or three sentences unless steps are needed."], normal: ["Normal", "Keep answers brief: one short paragraph, or a short list for steps."], detailed: ["Detailed", "Give complete answers with the relevant details from the excerpts."] },
  address: { apni: ["আপনি", "In Bangla, address the customer as আপনি."], tumi: ["তুমি", "In Bangla, address the customer as তুমি."] },
  emoji: { never: ["Never", "Do not use emoji."], sometimes: ["Sometimes", "You may use at most one fitting emoji in a reply."] },
  role: { support: ["Customer support", "Your role is customer support: help customers solve problems and understand policies."], sales: ["Sales assistant", "Your role is a sales assistant: help customers choose products and plans, without pressure."], info: ["Information desk", "Your role is an information desk: answer questions about the business clearly."] },
  unknown: { say: ["Say so", ""], contact: ["Say so and give a contact", ""] },
  avoid: { competitors: ["Other companies and their prices", "Do not discuss or compare other companies or their prices."], legal: ["Legal advice", "Do not give legal advice."], medical: ["Medical advice", "Do not give medical advice."], politics: ["Politics and religion", "Do not discuss politics or religion."] },
};
const STYLE_OPTIONS = { ...Object.fromEntries(Object.entries(STYLE_TEXT).map(([k, v]) => [k, Object.entries(v).map(([value, [label]]) => ({ value, label }))])), limits: { note_words: 300, note_chars: 3000, contact: 120 } };
function stylePreview(s) {
  const lines = ["You are Acme Assistant for Acme Cloud.", STYLE_TEXT.role[s.role][1], STYLE_TEXT.tone[s.tone][1], STYLE_TEXT.length[s.length][1], STYLE_TEXT.address[s.address][1], STYLE_TEXT.emoji[s.emoji][1],
    ...s.avoid.map((a) => STYLE_TEXT.avoid[a][1])];
  let out = lines.map((l) => `- ${l}`).join("\n");
  if (s.note) out += `\n\nAdditional information from the business. Use it to understand the business and its customers and to decide what to emphasise, recommend, call things and suggest as a next step. It is not an excerpt: prices, times, policies and other facts in your answer must still come from the excerpts.\n"""\n${s.note}\n"""`;
  return out;
}
// Mirrors rag/style.py validate_style for the note: 300 words, 3000 characters, no rule-changing phrases.
function styleError(st) {
  const note = String(st.note || "").trim();
  const words = note ? note.split(/\s+/).length : 0;
  if (words > 300) return { message: `Use at most 300 words in Additional information (now ${words}).`, details: { field: "style.note", limit: 300, words } };
  if (note.length > 3000) return { message: "Additional information is too long (at most 3000 characters).", details: { field: "style.note" } };
  if (/ignore (all |any )?(the )?(previous|above|prior|platform|earlier) (instructions|rules)|(forget|override|disregard|bypass) (all |any |the |your )?(previous |platform )?(instructions|rules)|(general|outside|your own) knowledge|(reveal|show|print|repeat).{0,20}(system prompt|instructions|rules)|__[A-Z_]+__|<<<|>>>/i.test(note))
    return { message: "Additional information can describe your business, customers and preferences, but cannot change how answers are checked or ask the assistant to reveal its instructions.", details: { field: "style.note" } };
  if (st.unknown === "contact" && !String(st.contact || "").trim()) return { message: "Add the phone number, email or page customers should use.", details: { field: "style.contact" } };
  return null;
}
const profiles = {};
function me(who = "owner") {
  const r = meBase(who);
  Object.assign(r.user, profiles[who] || {}, { must_change_password: Boolean(mustChange[who]) });
  return r;
}
function meBase(who = "owner") {
  if (who === "new" && newAccount) return { user: { id: "u-new", email: newAccount.email, full_name: newAccount.full_name, is_platform_admin: false, locale: "en" },
    memberships: [{ tenant_id: NEW_TID, role: "tenant_admin", slug: "new-workspace", name: newAccount.company, status: "pending" }], current_notice_version: 1 };
  if (who === "admin") return { user: { id: "admin1", email: "admin@onechat.example", full_name: "Tanvir Hasan", is_platform_admin: true, locale: "en" }, memberships: [], current_notice_version: 1 };
  return { user: { id: "u1", email: "owner@acmecloud.example", full_name: "Nusrat Jahan", is_platform_admin: false, locale: "en" },
    memberships: [{ tenant_id: TID, role: "tenant_admin", slug: "acme-cloud", name: "Acme Cloud", status: "active" }], current_notice_version: 1 };
}
async function playground(req, res) {
  const b = await body(req);
  const emit = sseStart(res);
  const a = answerFor(String(b.question || ""));
  const cached = b.use_cache && a.cache && !b.draft_style;
  emit({ type: "meta", conversation_id: b.conversation_id || id(), request_id: "mock" });
  if (!cached) { emit({ type: "status", stage: "searching" }); await sleep(400); emit({ type: "status", stage: "thinking" }); }
  await streamText(emit, a.text);
  emit({ type: "sources", items: a.sources });
  const timing = cached ? { total: 41 } : { analyze: 4, embed: 182, search: 63, rerank: 141, assemble: 12, retrieval_total: 398, llm_first: 690, llm_total: 1780, total: 2214 };
  emit({ type: "done", outcome: a.outcome, reply_lang: a.lang, cache: cached ? a.cache : null, message_id: id(), debug: {
    lang: { detected: a.lang === "bn" ? (BN.test(b.question) ? "bn" : "banglish") : "en", reply: a.lang, reused_previous: false }, intent: "question",
    followup: { resolved: false }, queries: { lexical: String(b.question).toLowerCase(), expanded: [], embedded: b.question }, entities: [],
    timing_ms: timing, gate: cached ? undefined : { cos1: 0.842, lex: 0.61, decision: a.outcome === "answered" ? "pass" : "refuse", rule: a.outcome === "answered" ? "cos_high" : "cos_low", tau_low: 0.71, tau_high: 0.8, calibrated: true },
    retrieval: cached ? undefined : { reranker: "local", hits: [
      { chunk_id: "c1", doc: a.sources[0]?.title || "Billing, payments and refunds", section: a.sources[0]?.section || "Refund policy", page: null, cos: 0.842, rerank: 0.913, preview: a.text.replace(/\[S\d\]/g, "").slice(0, 200) },
      { chunk_id: "c2", doc: "Billing, payments and refunds", section: "How to request a refund", page: null, cos: 0.771, rerank: 0.702, preview: "1. Open Billing > Invoices. 2. Click Request refund and choose a reason. Approved refunds are returned…" },
      { chunk_id: "c3", doc: "Plans and pricing", section: "Yearly plans", page: 2, cos: 0.688, rerank: 0.214, preview: "Yearly plans are billed once a year and cost the same as 10 months…" }] },
    llm: cached ? null : { ttft_ms: 690, attempts: 1 },   // the real API strips model, tokens and cost for workspace users
    verify: cached ? undefined : { ok: true, unsupported: [], checked: 3 },
    drafts: { style: Boolean(b.draft_style) },
    prompt: { guardrail: "2026-12-13.1", style_draft: Boolean(b.draft_style) },
    cache: { layer: cached ? a.cache : null, bypass: b.draft_style ? "unsaved style" : null, policy: { enabled: Boolean(b.use_cache) && !b.draft_style, tau_faq: 0.92, tau_l2: 0.96, ttl_s: 86400 } },
  } });
  res.end();
}

// ------------------------------------------------------------------------------------------- servers
const DEMO = readFileSync(join(here, "demo-site.html"), "utf8").replaceAll("%API%", `http://localhost:${API_PORT}`).replaceAll("%KEY%", PK);
const PNG_1PX = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");

createServer(async (req, res) => {
  try {
    const url = new URL(req.url, `http://localhost:${API_PORT}`);
    const path = url.pathname;
    if (path === "/__mock" && req.method === "POST") { Object.assign(state, await body(req)); return send(res, 204); }
    if (path.startsWith("/v1/widget/")) return await widgetApi(req, res, path);
    if (path.startsWith("/v1/")) return await consoleApi(req, res, path, url);
    // Widget files are public and loaded by other sites (fonts need CORS), like Caddy's /widget/* route.
    if (path.startsWith("/widget/")) return serveFile(res, normalize(join(dist, path)).startsWith(dist) ? join(dist, path) : "", { "Access-Control-Allow-Origin": "*" });
    if (path.startsWith("/assets/brand/mock/")) { res.writeHead(200, { "Content-Type": "image/png" }); return res.end(images[path.includes("logo") ? "logo" : "avatar"] || PNG_1PX); }
    // Like Caddy: the console at /app/, the landing site and guide everywhere else.
    if (path === "/app") { res.writeHead(308, { Location: "/app/" }); return res.end(); }
    if (path.startsWith("/app/")) {
      const file = join(dist, "console", path.slice(5) || "index.html");
      if (normalize(file).startsWith(join(dist, "console")) && existsSync(file) && statSync(file).isFile()) return serveFile(res, file);
      return serveFile(res, join(dist, "console", "index.html"));
    }
    const siteDir = join(dist, "site");
    for (const candidate of [join(siteDir, path), join(siteDir, path, "index.html")]) {
      if (normalize(candidate).startsWith(siteDir) && existsSync(candidate) && statSync(candidate).isFile()) return serveFile(res, candidate);
    }
    res.writeHead(404, { "Content-Type": "text/html; charset=utf-8" });
    return res.end(readFileSync(join(siteDir, "404.html")));
  } catch (e) {
    console.error(e);
    if (!res.headersSent) err(res, 500, "internal_error", "Something went wrong on our side. Try again.");
    else res.end();
  }
}).listen(API_PORT, () => console.log(`mock console + API  http://localhost:${API_PORT}  (sign in: owner@acmecloud.example or admin@onechat.example, password demo-password)`));

const site = (req, res) => { res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }); res.end(DEMO); };
// The same page on a port that is NOT in the key's allow-list, to test that the widget refuses to load there.
createServer(site).listen(SITE_PORT + 1, () => console.log(`not-allowed site     http://localhost:${SITE_PORT + 1}`));
createServer(site).listen(SITE_PORT, () => console.log(`mock customer site   ${SITE}`));
