# Phase 6: System admin dashboard

The platform admin screens live in the same console as the workspace screens (one build, one login). The console shows a **Platform** group in the sidebar only when `user.is_platform_admin` is true. An admin who belongs to no workspace sees only the platform screens. Every platform route is still enforced server-side by the `platform_admin` dependency; hiding the menu is a convenience, not the protection.

Stack, tokens and components are the Phase 5 substitutions (React + d3 + hand-written CSS on the D0 tokens).

## Screens

| Screen | What it does | API |
|---|---|---|
| Health and cost | Service status (Postgres, Redis, OpenSearch) and search-shard budget. Five totals with sparklines: questions, answer rate, cache share, model spend, model error rate. A questions-per-day chart, spend by provider (badged **Estimated**: ledger prices × tokens), and the ten workspaces with the highest spend, with cost per question. A banner links to the approval queue when sign-ups are waiting. | `GET /platform/analytics`, `GET /platform/health/components` |
| Workspaces | Approval queue (approve in one click; reject asks for a reason, which is emailed). Table with search across name, slug and **member email**, status (with counts), plan, and saved views (kept per browser). Bulk approve, reactivate, suspend and reject, with a result reported for each workspace. Clicking a row opens a detail drawer: owner, index, usage this month (answers against quota, estimated spend, documents and storage, websites, FAQs, members), plan change, payment recording and recent jobs. On phones the table becomes cards. | `GET /platform/tenants`, `POST /platform/tenants/bulk`, `GET /platform/tenants/{id}`, `PATCH …/subscription`, `POST …/subscription/mark-paid` |
| Users | Search, status and role filters, saved views, bulk enable and disable. Each user's workspaces are listed. Admins cannot disable or demote themselves (the server refuses this too). | `GET /platform/users`, `PATCH /platform/users/{id}` |
| Providers and keys | One card per provider: privacy facts (trains on data, zero retention, paid tier), an on/off switch, and keys shown only as `••••last4`. **Test** sends one tiny request with a chosen model and shows the result and latency live. Each key has a 30-day spend sparkline. Remaining credit is badged **From provider** when the provider reports it (OpenRouter) and **Estimated** when it comes from the usage ledger. Keys are entered in a password field and never come back from the API. There is also a key-encryption rotation button. | `/platform/providers…`, `/platform/keys/rotate-kek` |
| Models | Model registry with current prices per million tokens (input, cached input, output). New price versions apply from a date, so past costs are not recalculated. Embedding profiles and the default profile. | `/platform/models…`, `/platform/embedding-profiles…` |
| Plans | Quotas per plan (answers per month, documents, storage, file size, websites, per-minute rate, concurrent chats, retention, private processing, price, shown at sign-up). Edits apply immediately. | `/platform/plans…` |
| Audit log | Newest first, filtered by action family and workspace, loaded 50 entries at a time. Each row can show a before/after JSON view and the request ID. | `GET /platform/audit` |

## Backend additions

- `db/queries_platform.py` holds 10 statements, all run as `onechat_platform`, the only role that bypasses RLS. Each one is EXPLAINed in the SQL test suite.
  - `TENANTS_SEARCH`: pending first; searches member emails; 30-day answers and last activity per workspace.
  - `TENANT_STATUS_COUNTS`.
  - `TENANT_USAGE_SUMMARY`.
  - `USERS_SEARCH`: includes each user's workspaces as JSON.
  - `PLATFORM_MESSAGES_DAILY`.
  - `PLATFORM_COST_DAILY`.
  - `PLATFORM_BY_PROVIDER`.
  - `PLATFORM_TOP_TENANTS`.
  - `PLATFORM_SIGNUPS_DAILY`.
- `services/platform_admin.py`:
  - `analytics()`: zero-filled daily series merged from messages, usage events and sign-ups.
  - `bulk()`: removes duplicate IDs, caps a request at 50 workspaces, requires a reason for reject and suspend, and reuses the single-workspace service functions, so each workspace gets the same checks, emails and audit entries as a one-off action. Expected refusals (wrong state, not found) are reported per ID. Unexpected errors still fail the request.
- Request schema `BulkTenantsIn`.

At the target scale (20+ workspaces, tens of thousands of messages a month) the per-row subqueries in `TENANTS_SEARCH` are cheap because they use the `(tenant_id, channel, created_at)` index from migration 0006. Past a few hundred workspaces, move `messages_30d` into `usage_daily`.

## Tests

- **Unit tests** (`tests/unit/test_platform_admin.py`, 6 tests): day merging and totals, empty windows, per-ID bulk results, required reasons, limits.
- **SQL tests**: the 10 new statements are EXPLAINed per role (282 SQL tests in total).
- **API tests** (`tests/api/test_platform_admin_api.py`, 5 stack tests): tenant admins are refused on every new route; search by member email; counts; the detail usage block; pending-first ordering; bulk reject and approve with a per-ID failure and audit entries; user filters; the analytics response shape and validation.
- **Browser tests** (`frontend/tests/e2e.mjs`, which now has 188 checks):
  - the admin flows end to end against the mock;
  - phone layouts at 375 px;
  - a workspace owner refused on admin pages;
  - an accessibility sweep of all 16 console screens in light and dark themes, plus the widget. Each screen is checked for named controls, unique IDs, image alt text, and text contrast of at least 4.5:1 (3:1 for large text), measured from computed colours.

## Not done

- axe-core and Lighthouse audits; neither could be installed here.
- Server-side saved views.
- A bulk endpoint for users.
- Screens for team members, account settings, processing notices, the email outbox and a per-workspace model chain. (Embedding-profile creation and plan model chains were added after Phase 7.)
- Admin drill-down into a workspace's conversations. This is deliberately absent: reading visitors' messages would need a support-access and consent design first.
