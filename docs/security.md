# Security controls

Each control below names where it is enforced and which test checks it. "Stack" tests need the services from `make test-stack`. All other tests run anywhere.

## Who can reach what

| Control | Enforced in | Checked by |
|---|---|---|
| Workspace isolation: every workspace query runs as `onechat_app` under row-level security keyed by `app.tenant_id`, and only platform routes use the RLS-bypassing role | `db/schema_0001.py` policies, `db/engine.py` | `tests/sql/test_schema.py` (forced RLS on every tenant table, reads and writes in both directions), `tests/api/test_tenancy.py` |
| Roles: workspace viewer < workspace admin < platform admin. Platform routes have a router-level guard. | `api/deps.py`, `routers/platform.py` | `tests/api/test_platform_admin_api.py`, `tests/api/test_tenancy.py` |
| Token types cannot be swapped: console and widget tokens each have their own audience | `core/tokens.py` | `tests/api/test_security_api.py` (widget token on console/admin routes, console token on widget) |
| Passwords without email: a platform admin issues a one-time temporary password (never stored in plain text, never returned again, all sessions revoked); until the user sets a new one, their token carries a flag that blocks every route except `/v1/me` and the password change | `services/auth.py`, `core/tokens.py`, `api/deps.py` | `tests/api/test_auth.py`, `tests/unit/test_core.py`, browser test "temporary password" |
| The widget on OneChat's own landing page: a same-origin request has no Origin header, so `Sec-Fetch-Site: same-origin` maps it to the public base URL, which still has to be on the key's allow-list | `routers/widget.py` | `tests/api/test_widget_api.py::test_same_origin_page_without_origin_header` |
| Assistant style: no free-text system prompt. Labelled choices compile to a fixed instruction block placed after the platform rules; "Additional information" is limited to 300 words / 3000 characters, refuses rule-changing and reveal-the-prompt phrases, sentinels and excerpt-boundary markers, is fenced and marked as guidance (not a fact source), and is inserted as plain text (no template rendering) | `rag/style.py`, `services/knowledge.py` | `tests/unit/test_style.py`, `tests/api/test_knowledge.py` |
| Tampered or unsigned JWTs (`alg: none`, edited claims, truncated signature) are rejected | `core/tokens.py` (ES256 only) | `tests/api/test_security_api.py`, `tests/unit/test_core.py` |
| Widget keys work only from their allowed origins; CORS is decided per key, with no wildcard | `services/widget.py`, `routers/widget.py` | `tests/api/test_widget_api.py`, browser test "disallowed origin" |
| Workspace users never see models, token counts, token prices or model cost | `core/redact.py` on every workspace route that could carry them | `tests/unit/test_redact.py`, `tests/api/test_widget_api.py::test_workspace_routes_hide_model_tokens_and_cost`, browser checks |

## Abuse limits

| Control | Where | Checked by |
|---|---|---|
| Login: 30/min per IP and 10/15 min per email. Registration and password-change limits. | `routers/auth.py` | `tests/api/test_auth.py` |
| Widget limits, in order: per IP (20/min), per key, plan per-minute, concurrent chats (a lease of 120 s means a dead worker cannot leak a slot), monthly messages. Every refusal is a localised reply. | `services/widget.py`, `core/widgetlimits.py` | `tests/unit/test_widget.py` (Lua scripts on a real Redis), `tests/api/test_widget_api.py` |
| Uploads: 50 MB streamed cap (52 MB at Caddy), type allow-list by content, optional ClamAV | `ingest/filetypes.py`, `Caddyfile` | `tests/unit/test_ingest_files.py`, `tests/api/test_ingest.py` |
| Crawler: same registered domain only; private and metadata IP ranges blocked after DNS resolution and on every redirect; robots.txt; depth, page and size limits | `ingest/crawler.py` | `tests/unit/test_crawler.py`, `tests/unit/test_crawler_fetch.py` |
| The answering runtime never fetches URLs found in a question | `rag/pipeline.py` (no fetch path exists) | Architecture: no HTTP client in the answer path |

## Data protection

| Control | Where | Checked by |
|---|---|---|
| Provider keys: AES-GCM under a key-encryption key, never returned by any API (`last4` only), KEK rotation | `core/crypto.py`, `services/providers.py` | `tests/unit/test_core.py`, browser test "keys are masked" |
| Passwords: Argon2id; refresh tokens are rotated, stored hashed and revoked as a family on reuse | `core/passwords.py`, `services/auth.py` | `tests/api/test_auth.py` |
| No secrets in logs (pattern scrubber on every log line) | `core/logging.py` | `tests/unit/test_core.py` (`test_log_scrubber_removes_secrets`) |
| Errors use one envelope and never carry exception text, SQL or stack traces | `api/app.py` handlers | `tests/api/test_security_api.py`, static rule `exc-to-client` |
| Model output is rendered as DOM nodes and never as HTML; links are limited to http, https and mailto | `frontend/src/widget/md.ts` | 14 browser checks including script, onerror and `javascript:` links; static rule `html-sink` |
| Brand images are decoded and re-encoded as PNG (no SVG, no metadata) | `services/branding.py` | `tests/unit/test_widget.py` |
| Workspace export (`GET /v1/tenants/{id}/export`, 3/hour; platform: `GET /v1/platform/tenants/{id}/export`) as one zip of JSON Lines plus original files, read under RLS | `services/export.py` | `tests/unit/test_export.py`, `tests/api/test_security_api.py` |
| Hard delete (index, files, cache, rows) | `services/tenants.py` | `tests/api/test_tenancy.py` |
| Backups are encrypted with age when a recipient is set; `infra/.env` (the KEKs) is only ever included in encrypted archives | `scripts/backup.sh` | `tests/sql/test_backup_restore.py` |
| `/metrics` has no workspace or user identifiers, is not routed publicly, and can be token-protected | `core/metrics.py`, `routers/system.py` | `tests/unit/test_metrics.py`, `tests/api/test_security_api.py` |

## Edge and headers

- **Caddy** handles HTTPS automatically and sets:
  - HSTS;
  - `X-Content-Type-Options`;
  - `Referrer-Policy`;
  - `Permissions-Policy`;
  - `Cross-Origin-Opener-Policy`.
- **The console** (`/app/`) and **the landing page and guide** (`/`) have a strict CSP (`script-src 'self'`, `connect-src 'self'`, `frame-ancestors 'none'`). The landing page's only dynamic HTML comes from its own fixed translation table; plans and the demo key are inserted as text.
- **The API** adds `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `Cache-Control: no-store` unless a route sets its own caching.
- **Client IPs:** Caddy replaces any client-supplied `X-Forwarded-For` (it trusts no upstream proxies), so the IP the API sees cannot be spoofed. uvicorn trusts forwarded headers from any address (`--forwarded-allow-ips '*'`), which is safe only because the API port is not published; only Caddy can reach it.
- **Ports:** only Caddy publishes ports. Grafana binds to 127.0.0.1. The static scan checks this (`published-port`).

## Static checks in CI

- `scripts/security_scan.py`. Its rules:
  - `exc-to-client`;
  - `raw-sql` (SQL only from literals or UPPER_CASE column constants);
  - `dangerous-call`: eval/exec, pickle, unsafe yaml, `shell=True`, `verify=False`;
  - `html-sink`;
  - `secret` (key-shaped strings);
  - `published-port`;
  - `root-container`.

  Each rule has a test in `scripts/test_security_scan.py`.
- `pip-audit --strict` and `npm audit --omit=dev --audit-level=high` check dependencies for known vulnerabilities. They need network access, so they run in CI only.
- The legacy-branding gate.
- The API reference drift check.

## Not covered

- No external penetration test, and no DAST scanner (for example OWASP ZAP) has been run against a live deployment. Run one before taking paying customers.
- No WAF. Rate limits and quotas bound abuse. Volumetric DDoS needs an upstream service (for example a CDN in front of Caddy).
- A server with a forged Origin header can use a public widget key from outside a browser, within that key's limits. This is inherent to public widget keys.
