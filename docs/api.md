# OneChat API reference

109 routes.

Generated from the routers by `scripts/gen_api_reference.py`; CI fails if this file is out of date. Request and response schemas are in the live OpenAPI document at `/v1/docs` (`/v1/openapi.json`). Errors always use the envelope `{"error": {"code", "message", "request_id", "details"}}`.

## Accounts and sign-in

| Method | Path | Who | What |
|---|---|---|---|
| POST | `/v1/auth/register` | public | Create an account and a workspace awaiting approval by a platform admin. |
| POST | `/v1/auth/login` | public | Email and password in, a 15-minute access token out; the refresh token is set as an HttpOnly cookie. |
| POST | `/v1/auth/refresh` | public | Exchange the refresh cookie (rotated on every use) for a new access token. Needs X-Requested-With. |
| POST | `/v1/auth/logout` | public | Revoke the refresh token and clear the cookie. |
| GET | `/v1/me` | signed in | The signed-in user and their workspaces with role and status. |
| PATCH | `/v1/me` | signed in | Change your own name and language. |
| POST | `/v1/me/password` | signed in | Change your own password (required after an admin reset). Ends other sessions and returns a fresh one. |

## Workspace

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/v1/tenants/{tenant_id}` | workspace member | The workspace: name, status, plan and processing mode. |
| GET | `/v1/tenants/{tenant_id}/subscription` | workspace member | Plan, paid-until date, recorded payments and answers this month. |
| POST | `/v1/tenants/{tenant_id}/consents` | workspace admin | Accept the current data-processing notice (required for private processing changes). |
| GET | `/v1/tenants/{tenant_id}/widget-keys` | workspace member | Website keys with their allowed origins. |
| POST | `/v1/tenants/{tenant_id}/widget-keys` | workspace admin (approved workspace) | Create a website key (public, works only on the listed origins). |
| PATCH | `/v1/tenants/{tenant_id}/widget-keys/{key_id}` | workspace admin (approved workspace) | Rename a key, change its allowed origins or its per-minute limit. |
| DELETE | `/v1/tenants/{tenant_id}/widget-keys/{key_id}` | workspace admin | Revoke a key; existing widget sessions stop at their next request. |
| POST | `/v1/tenants/{tenant_id}/cache/purge` | workspace admin | Retire every cached answer of the workspace (new cache epoch). |
| GET | `/v1/tenants/{tenant_id}/audit` | workspace admin | The workspace's audit log, newest first (model details removed). |
| POST | `/v1/tenants/{tenant_id}/llm/test` | workspace admin (approved workspace) | Smoke test of this workspace's answering chain (no retrieval); usage is recorded. Returns the reply only: workspace users never see the model, tokens or cost. |
| GET | `/v1/tenants/{tenant_id}/usage` | workspace member | Answers in the period. Token counts and model cost are platform-only. |
| GET | `/v1/tenants/{tenant_id}/export` | workspace admin | Download everything this workspace stored as one zip: rows as JSON Lines and the original files. 3 per hour. |

## Documents and websites

| Method | Path | Who | What |
|---|---|---|---|
| POST | `/v1/tenants/{tenant_id}/documents` | workspace admin (approved workspace) | Upload one file as the raw request body (``Content-Type: application/octet-stream``), name in ``?filename=``. The body is streamed to storage; the 50 MB (or plan) limit is enforced while it arrives. Returns 202 with the queued document; processing status is at GET /documents/{id}. |
| GET | `/v1/tenants/{tenant_id}/documents` | workspace member | Documents with status, progress, size, pages, passages and languages. |
| GET | `/v1/tenants/{tenant_id}/documents/{document_id}` | workspace member | One document with its latest job. |
| GET | `/v1/tenants/{tenant_id}/documents/{document_id}/original` | workspace member | A short-lived signed link to download the original file. |
| DELETE | `/v1/tenants/{tenant_id}/documents/{document_id}` | workspace admin (approved workspace) | Delete a document, its passages and the cached answers that used it. |
| POST | `/v1/tenants/{tenant_id}/documents/{document_id}/reindex` | workspace admin (approved workspace) | Re-read and re-embed one document. |
| GET | `/v1/tenants/{tenant_id}/jobs` | workspace member | Recent ingestion, crawl and re-index jobs. |
| GET | `/v1/tenants/{tenant_id}/web-sources` | workspace member | Websites being crawled, with last crawl result and page counts. |
| POST | `/v1/tenants/{tenant_id}/web-sources` | workspace admin (approved workspace) | Add a website (same registered domain only) and start the first crawl. |
| PATCH | `/v1/tenants/{tenant_id}/web-sources/{source_id}` | workspace admin (approved workspace) | Change include/exclude patterns, depth, schedule, or pause crawling. |
| DELETE | `/v1/tenants/{tenant_id}/web-sources/{source_id}` | workspace admin (approved workspace) | Remove a website and the pages read from it. |
| POST | `/v1/tenants/{tenant_id}/web-sources/{source_id}/crawl` | workspace admin (approved workspace) | Crawl now (changed pages only, by content hash). |

## Knowledge, assistant style and playground

| Method | Path | Who | What |
|---|---|---|---|
| POST | `/v1/tenants/{tenant_id}/playground/chat` | workspace admin (approved workspace) | Server-sent events: meta, status, delta, sources, done (with the debug payload), or error. |
| POST | `/v1/tenants/{tenant_id}/playground/analyze` | workspace admin (approved workspace) | Language, intent, follow-up and query expansion for a question, without searching (cheap, no model calls). |
| POST | `/v1/tenants/{tenant_id}/playground/messages/{message_id}/feedback` | workspace admin (approved workspace) | Rate a playground answer (1, 0 or -1) with an optional note. |
| GET | `/v1/tenants/{tenant_id}/assistant-style` | workspace member | The labelled style choices (tone, length, form of address, ...), their options and the instructions they make. |
| PUT | `/v1/tenants/{tenant_id}/assistant-style` | workspace admin (approved workspace) | Save the style choices (a new settings version; cached answers retire). |
| GET | `/v1/tenants/{tenant_id}/glossary` | workspace member | Glossary terms with English, Banglish and Bangla spellings. |
| PUT | `/v1/tenants/{tenant_id}/glossary` | workspace admin (approved workspace) | Create or update a glossary term (by its canonical form). |
| DELETE | `/v1/tenants/{tenant_id}/glossary/{term_id}` | workspace admin (approved workspace) | Delete a glossary term. |
| GET | `/v1/tenants/{tenant_id}/entity-patterns` | workspace member | Exact-match patterns (codes, SKUs) and their boost or filter effect. |
| PUT | `/v1/tenants/{tenant_id}/entity-patterns` | workspace admin (approved workspace) | Create or update an exact-match pattern (regex is checked for safety). |
| DELETE | `/v1/tenants/{tenant_id}/entity-patterns/{pattern_id}` | workspace admin (approved workspace) | Delete a pattern. |
| GET | `/v1/tenants/{tenant_id}/eval/runs` | workspace member | Evaluation runs against the workspace's gold questions. |
| GET | `/v1/tenants/{tenant_id}/faqs` | workspace member | FAQs in Bangla and English, with aliases and translation source. |
| POST | `/v1/tenants/{tenant_id}/faqs` | workspace admin (approved workspace) | Add an FAQ; the missing language can be machine-translated on save. |
| PATCH | `/v1/tenants/{tenant_id}/faqs/{faq_id}` | workspace admin (approved workspace) | Edit an FAQ (cached answers retire). |
| DELETE | `/v1/tenants/{tenant_id}/faqs/{faq_id}` | workspace admin (approved workspace) | Delete an FAQ. |
| POST | `/v1/tenants/{tenant_id}/faqs/import` | workspace admin (approved workspace) | CSV as the raw body (max 2 MB): question_en, question_bn, answer_en, answer_bn, aliases (\| separated). |
| GET | `/v1/tenants/{tenant_id}/cache/stats` | workspace member | Per-day questions, hits per layer (L0 FAQ, L1 exact, L2 semantic, L3 retrieval), hit rate, saved tokens and cost. |

## Settings, branding and analytics

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/v1/tenants/{tenant_id}/settings` | workspace member | Active settings (full shape), the brand colour's contrast check and the last 20 versions. |
| PUT | `/v1/tenants/{tenant_id}/settings` | workspace admin | Save a new version. Send expected_version from GET to avoid overwriting someone else's change (409). |
| POST | `/v1/tenants/{tenant_id}/settings/images/{kind}` | workspace admin | Raw body (PNG, JPG or WebP, ≤ 512 KB). Re-encoded as PNG and served from /assets/brand/…; put the returned url in settings.widget.logo_url or avatar_url and save the settings. |
| GET | `/v1/tenants/{tenant_id}/widget-keys/{key_id}/snippet` | workspace member | The script tag to paste into the site, for one widget key. |
| GET | `/v1/tenants/{tenant_id}/analytics` | workspace member | Daily series (zero-filled), totals, latency percentiles (live vs cached), top and unanswered questions. |

## Website widget (public)

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/v1/widget/config` | public key + allowed Origin | Name, colours, texts and UI strings (bn and en) for the widget. Cached for 60 s per workspace. |
| POST | `/v1/widget/session` | public key + allowed Origin | Exchange the public key (checked with the page's Origin) for a 15-minute widget token plus the config. |
| POST | `/v1/widget/chat` | widget token + Origin | Server-sent events: meta, status, delta, sources, done (or error). Limits answer inside the stream. |
| POST | `/v1/widget/feedback` | widget token + Origin | Rate an answer from the widget; only the visitor who owns the conversation can. |

## Platform administration

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/v1/platform/tenants` | platform admin | Pending workspaces first, then newest. q matches name, slug or a member's email. counts are per status. |
| GET | `/v1/platform/tenants/{tenant_id}/export` | platform admin | Download a workspace's data (rows as JSON Lines and original files) as one zip, e.g. before a hard delete. |
| POST | `/v1/platform/tenants/bulk` | platform admin | approve, reject, suspend or reactivate up to 50 workspaces; each succeeds or fails on its own. |
| GET | `/v1/platform/tenants/{tenant_id}` | platform admin | Workspace detail: owners, recent jobs, subscription and usage this month. |
| POST | `/v1/platform/tenants/{tenant_id}/approve` | platform admin | Approve a pending workspace: provision index, storage and a website key; the owner can start at the next sign-in. |
| POST | `/v1/platform/tenants/{tenant_id}/reject` | platform admin | Reject a pending workspace with a reason (shown to its owner in the console). |
| POST | `/v1/platform/tenants/{tenant_id}/suspend` | platform admin | Suspend a workspace with a reason: the widget stops answering, the console becomes read-only. |
| POST | `/v1/platform/tenants/{tenant_id}/reactivate` | platform admin | Reactivate a suspended workspace. |
| POST | `/v1/platform/tenants/{tenant_id}/provision` | platform admin | Re-run provisioning (idempotent), e.g. after adding OpenSearch capacity. |
| POST | `/v1/platform/tenants/{tenant_id}/reindex` | platform admin | Blue/green rebuild of the workspace index with its assigned embedding profile. Answers keep working from the current index until the new one is complete. |
| DELETE | `/v1/platform/tenants/{tenant_id}` | platform admin | Hard-delete a workspace: index, files, cache and rows (irreversible). |
| PUT | `/v1/platform/tenants/{tenant_id}/processing-policy` | platform admin | Switch standard/private processing; a profile change re-indexes in the background. |
| PUT | `/v1/platform/tenants/{tenant_id}/models` | platform admin | Set the workspace's model chain (overrides the plan's). |
| GET | `/v1/platform/tenants/{tenant_id}/subscription` | platform admin | Subscription and payment records of one workspace. |
| PATCH | `/v1/platform/tenants/{tenant_id}/subscription` | platform admin | Change plan or subscription status. |
| POST | `/v1/platform/tenants/{tenant_id}/subscription/mark-paid` | platform admin | Record a manual payment and extend the paid period. |
| GET | `/v1/platform/users` | platform admin | Users with search (email, name), status and platform-admin filters, and their workspaces. |
| PATCH | `/v1/platform/users/{user_id}` | platform admin | Enable or disable a user, or grant or remove platform admin (not on yourself). |
| POST | `/v1/platform/users/{user_id}/reset-password` | platform admin | Issue a one-time temporary password (shown once, never stored). The user is signed out everywhere and must choose a new password at the next sign-in. This replaces password-reset email. |
| GET | `/v1/platform/plans` | platform admin | Plans with all quotas and prices. |
| POST | `/v1/platform/plans` | platform admin | Create a plan. |
| PATCH | `/v1/platform/plans/{plan_id}` | platform admin | Change a plan's quotas or price (applies immediately). |
| PUT | `/v1/platform/plans/{plan_id}/models` | platform admin | Set the default model chain for workspaces on this plan. |
| GET | `/v1/platform/providers` | platform admin | AI providers with privacy facts and their keys (last 4 characters only). |
| POST | `/v1/platform/providers` | platform admin | Add an AI provider. |
| PATCH | `/v1/platform/providers/{provider_id}` | platform admin | Change a provider's settings or turn it off. |
| POST | `/v1/platform/providers/{provider_id}/keys` | platform admin | Add an API key (encrypted at rest; never returned). |
| POST | `/v1/platform/providers/{provider_id}/keys/{key_id}/status` | platform admin | Enable, disable or retire a key. |
| DELETE | `/v1/platform/providers/{provider_id}/keys/{key_id}` | platform admin | Delete a disabled key (its fingerprint goes too, so the key can be added to another provider). History is kept. |
| DELETE | `/v1/platform/providers/{provider_id}` | platform admin | Delete a provider with no usage history that no plan, workspace or embedding profile uses; otherwise 409. |
| POST | `/v1/platform/providers/{provider_id}/keys/{key_id}/test` | platform admin | Send one tiny request with the key and report success and latency. |
| GET | `/v1/platform/providers/{provider_id}/balance` | platform admin | Per-key spend over N days with a daily sparkline; remaining credit when the provider reports it. |
| POST | `/v1/platform/keys/rotate-kek` | platform admin | Re-encrypt every stored key with the newest key-encryption key. |
| GET | `/v1/platform/models` | platform admin | Models with their current prices per million tokens. |
| POST | `/v1/platform/models` | platform admin | Register a model, optionally with its first price. |
| POST | `/v1/platform/models/{model_id}/prices` | platform admin | Add a price version from a date (past costs are not recalculated). |
| GET | `/v1/platform/embedding-profiles` | platform admin | Embedding profiles (hosted and private) and the defaults. |
| POST | `/v1/platform/embedding-profiles` | platform admin | Create an embedding profile. |
| POST | `/v1/platform/embedding-profiles/{profile_id}/default` | platform admin | Make a profile the default for new workspaces of its kind. |
| GET | `/v1/platform/processing-notices` | platform admin | Data-processing notice versions. |
| POST | `/v1/platform/processing-notices` | platform admin | Publish a new notice version (workspaces must accept it again). |
| GET | `/v1/platform/audit` | platform admin | Audit log across workspaces, filtered by workspace, action prefix and actor. |
| GET | `/v1/platform/health/components` | platform admin | Postgres, Redis and OpenSearch health, and the search shard budget. |
| GET | `/v1/platform/analytics` | platform admin | Across all workspaces: daily answers, cache share, latency, cost, LLM errors and sign-ups; per-provider totals; the ten workspaces with the highest cost; workspace counts by status. |
| GET | `/v1/platform/usage/overview` | platform admin | Usage-ledger totals per workspace for a period (model calls, tokens, cost). |

## System

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/healthz` | public | Liveness: the process answers. |
| GET | `/readyz` | public | Readiness: Postgres, Redis and OpenSearch answer (503 with details if not). |
| GET | `/v1/legal/processing-notice` | public | The current data-processing notice in Bangla or English. |
| GET | `/v1/public/plans` | public | Plans offered at sign-up, for the landing page and the sign-up form (limits and price only). |
| GET | `/v1/public/site` | public | Landing-page settings: the optional live-demo widget key (ONECHAT_DEMO_WIDGET_KEY). |
| GET | `/metrics` | public | Prometheus text format. Not routed by Caddy (internal network only); if ONECHAT_METRICS_TOKEN is set, a matching bearer token is also required. |
