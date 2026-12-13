# Phase 5 — Tenant console and website widget

## Stack, as built

The approved stack (Preact widget, Tailwind + Radix console, visx, CodeMirror 6) could not be installed in the build environment (no package registry access). By decision on 2026-12-09 ("build with what's here") Phase 5 uses:

| Part | Approved | Built with | Swap cost |
|---|---|---|---|
| Widget | Preact | Plain TypeScript, DOM APIs, esbuild IIFE | Low: one `Widget` class; the markdown renderer already returns DOM nodes |
| Console UI | React + Tailwind + Radix | React 19 + hand-written CSS on the D0 tokens | Medium: components are small and token-based |
| Charts | visx | d3-scale / d3-shape / d3-array, React owns the SVG | Low: same primitives visx wraps |
| Prompt editor | CodeMirror 6 | `<textarea>` with live lint and grapheme counter | Low; IME tests already exist |

Tokens come from `design/styleguide/index.html` (copied to `frontend/src/shared/tokens.css`).

## Widget

- One script, `/widget/onechat.js`, 10.7 KB gzip (budget 40 KB; `build.mjs` fails above it, sizes in `dist/widget/size.json`).
- Shadow DOM (open), every class `oc-`, global `window.OneChat`. Only the launcher is painted before the first open; the panel, fonts and session are created on demand.
- Theming: `--oc-brand`, `--oc-on-brand` and `--oc-link` from the server. Text on the brand colour is white if it reaches 4.5:1, else near-black, else black, so every hex colour passes AA (tested on 2000 random colours). Links use the brand colour only if it reaches 4.5:1 on white.
- Markdown subset rendered straight to DOM nodes (no HTML strings, no `innerHTML`); links allowed only for `https:`, `http:`, `mailto:`, with `rel="noopener noreferrer nofollow"`. `[S1]` markers become buttons that highlight the matching source chip.
- Streaming over `fetch` + `ReadableStream` (POST with a bearer token), repainting once per animation frame. Stop button aborts. Expired token: one silent new session and retry.
- Accessibility: dialog with the bot's name, log region with streaming kept silent and the final answer announced once, Escape closes and returns focus to the launcher, focus trap only on phones (full-screen sheet with safe-area insets), 16 px input, reduced motion respected, IME-safe Enter (no send while composing).
- Conversation and messages survive page navigation (sessionStorage, 40 messages); visitor id in localStorage (random, hashed with a server key per workspace before storage).

## Public widget API

1. `GET /v1/widget/config?key` — public key + `Origin` must be on the key's allow-list; returns name, colours, greeting, suggestions and UI strings (bn, en). Topics and cache settings never leave the server. Cached 60 s per workspace in Redis; saving settings clears it.
2. `POST /v1/widget/session` — returns a 15-minute ES256 token (audience `onechat:widget`) bound to workspace, key, origin and visitor hash.
3. `POST /v1/widget/chat` — token + same `Origin`. Order of checks, cheapest refusal first: key still enabled and workspace active → per-IP limit (20/min, burst 6) → key limit (if set) → plan per-minute limit → monthly count (`INCR`; refused requests are given back) → concurrent-chat slot (Redis sorted set with a 120 s lease, so a crashed worker cannot leak a slot) → the cached answer path from Phase 4. Over-quota and busy replies are streamed as normal answers in the visitor's language and recorded with outcome `over_quota` / `busy`.
4. `POST /v1/widget/feedback` — only the visitor who owns the conversation can rate its messages.

Events reaching the browser are filtered: no debug payload, no document ids, no scores.

**CORS.** A dedicated middleware owns `/v1/widget/*`: it answers preflights for any well-formed origin (a preflight grants nothing) and adds `Access-Control-Allow-Origin` to real responses only after the route has checked that origin against the key. A 401 is always readable so the widget can renew its session. The console's CORS list is untouched.

Origin checks stop other websites from using a key in visitors' browsers. They do not stop a server that forges the header; the rate limits, concurrency cap and monthly quota are what bound that abuse.

## Data

Migration `0006_analytics` adds to `messages`: `latency_ms`, `first_token_ms`, `tokens_in`, `tokens_out`, `cost_micros`, `channel`, plus a partial index for assistant messages by channel and time. Reversible; tested up/down/up.

Settings are versioned rows in `tenant_settings` (one active). A save with a stale `expected_version` returns 409. Only answer-affecting keys (bot name, topics, default language, cache overrides) bump the config version, which retires cached answers; colour and texts do not.

Logos and avatars: raw upload ≤ 512 KB, decoded by Pillow (PNG, JPEG or WebP only, decompression-bomb guard), re-encoded as PNG without metadata, written under `/data/public/brand/<workspace>/` with a content hash in the name.

## Console

Hash-routed React app served by Caddy at `/` with a strict CSP (`script-src 'self'`). Access token in memory; refresh by the HttpOnly cookie with the `X-Requested-With: OneChat` header. Pages: Overview, Documents, Websites, FAQs, Vocabulary, Playground, Prompts, Branding, Website chat. Light and dark themes from the D0 tokens. Charts use the validated `--viz-1`/`--viz-2` pair, with legends, hover tooltips, and a table view of the daily numbers.

## Tests

- Backend: `tests/unit/test_widget.py` (contrast, settings validation, image re-encoding, public payload filtering, analytics series, concurrency and quota Lua on real Redis), `tests/sql` (new statements EXPLAINed per role; migration up/down), `tests/api/test_widget_api.py` (12 stack tests: origin checks and CORS, streaming and persistence, token binding to origin/visitor/tenant, revoked keys, over-quota and busy, IP rate limit readable by the widget, settings versions and conflicts, images, snippet, cross-tenant access, empty analytics).
- Front end: `frontend/tests/e2e.mjs` in Chromium against the mock API — markdown safety cases, widget behaviour (launcher-only first paint, lazy fonts, language toggle, streaming, sources, feedback, persistence, Escape and focus, over-quota, phone sheet, refusal on a site not on the allow-list) and console flows (login errors, overview charts and tooltip, Add FAQ from unanswered, upload to Ready, branding contrast and live preview, snippet, prompt lint, Bangla IME composition via CDP, grapheme counter, playground debug, dark theme, phone layout). Screenshots in `frontend/tests/screens/`.

Not covered yet: Firefox and WebKit runs, visual-regression baselines, Storybook, and IME tests on real Windows/Android keyboards.
