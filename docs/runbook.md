# OneChat runbook

This is the operating guide for one server. It assumes 4 vCPU, 8 GB RAM and an 80 GB SSD, with Docker Compose and the repository at `/opt/onechat`. Commands run from the repository root unless a step says otherwise.
`C` below means `docker compose -f infra/docker-compose.yml --env-file infra/.env`.

## Contents
- [First deploy](#first-deploy)
- [Upgrades and rollback](#upgrades-and-rollback)
- [Backups](#backups) and [Restore](#restore)
- [Secrets and key rotation](#secrets-and-key-rotation)
- [Monitoring](#monitoring)
- [Incidents](#incidents):
  - [API down](#api-down)
  - [A component is down](#a-component-is-down)
  - [Errors or slow answers](#errors-or-slow-answers)
  - [Model provider failing](#model-provider-failing)
  - [Jobs stuck or queue growing](#jobs-stuck-or-queue-growing)
  - [Database roles or migration](#database-roles-or-migration)
  - [Disk almost full](#disk-almost-full)
  - [Memory pressure](#memory-pressure)
  - [TLS](#tls)
  - [A workspace is abusing the service](#a-workspace-is-abusing-the-service)
- [Capacity](#capacity)
- [Load testing](#load-testing)
- [Routine checks](#routine-checks)

## First deploy

1. Point a DNS A record at the server, and open ports 80 and 443 only.
2. Create the environment file and its secrets (fills only empty values, so it is safe to run again):
   ```bash
   make env DOMAIN=your-domain
   ```
   This sets `ONECHAT_DOMAIN`, `ONECHAT_PUBLIC_BASE_URL` and `ONECHAT_CONSOLE_ORIGINS`, and fills the database
   passwords and application secrets. OneChat sends no email, so there are no mail settings.
3. **Copy `infra/.env` into your password manager now.** It holds the key-encryption keys (KEKs). Without them, the provider API keys stored in the database cannot be decrypted, and no backup can recover them.
4. Start everything and create the first admin:
   ```bash
   make up
   make admin EMAIL=you@example.com
   ```
5. Sign in at `https://your-domain/app/` and set up AI under Platform, in this order:
   - **Providers:** add a provider and its key, then press **Test**.
   - **Models:** add the chat models. Under **Embedding profiles**, add a profile and keep **Default for new workspaces** on. Workspaces can't be approved without a default profile.
   - **Plans:** edit each plan and add its models. The first model answers; the others are fallbacks.
   
   Then approve your own workspace.
6. Set up [backups](#backups) and [monitoring](#monitoring) before inviting anyone.
7. Optional: `make seed-demo TENANT=<slug>` loads the Acme Cloud demo corpus into an approved workspace. To show it as
   the landing page's live demo, allow `https://your-domain` on its website key and set `ONECHAT_DEMO_WIDGET_KEY`.
8. After choosing the embedding model, calibrate it once on the demo workspace (see the README, "First setup").

## Upgrades and rollback

```bash
make backup                                   # always, before an upgrade
unzip -o onechat-<new>.zip -d ..                # or: git fetch && git checkout <release-tag>; infra/.env is kept
make up                                       # rebuilds images; "migrate" runs alembic upgrade head first
C ps && curl -fsS https://your-domain/healthz  # all services up
```

- Migrations run before the API starts. If one fails, the API stays on the old containers and `C logs migrate` shows why.
- Every migration is reversible. To roll back, find the revision the old release expects (`backend/migrations/versions/`), downgrade the database while the new code is still checked out, then check out the old release:
  ```bash
  C run --rm migrate alembic downgrade <revision>
  git checkout <previous-tag> && make up
  ```
- If data looks wrong after an upgrade, [restore](#restore) the backup you took first. That is the rollback of last resort.
- The widget script `/widget/onechat.js` is cached for 5 minutes, so customers' sites pick up a new widget within minutes.

## Backups

`scripts/backup.sh` (also `make backup`) writes one archive containing:

| Part | What | Why |
|---|---|---|
| `postgres.dump` | `pg_dump` custom format, plus `postgres-globals.sql` (roles, no passwords) | All accounts, workspaces, documents' metadata, FAQs, prompts, messages, audit |
| `files.tar.gz` | `/data/files` (uploaded originals, crawled pages) and `/data/public` (logos) | Originals are needed to re-index |
| `opensearch.tar.gz` | A snapshot of every `onechat_*` index | Restoring an index is minutes; re-embedding everything costs time and API money |
| `redis.rdb` | Rate limits, monthly message counters, sessions | Keeps quotas correct across a restore |
| `env` | `infra/.env`, **only when the archive is encrypted** | The KEKs and signing keys |
| `manifest.json` | Time, schema revision, snapshot name and a sha256 for every file | `restore.sh` refuses archives that don't match |

**Encrypt and copy off the server.** Generate an [age](https://age-encryption.org) key once, on your laptop rather than the server:
```bash
age-keygen -o onechat-backup.key      # keep this file in your password manager; its public key starts with age1…
```
Then put the following in `infra/.env`:
- `ONECHAT_BACKUP_AGE_RECIPIENT=age1…`, the public key;
- `ONECHAT_BACKUP_REMOTE=<rclone remote:bucket>`, after running `rclone config` on the server. Any S3-compatible or B2 bucket works.

Unencrypted archives never include `infra/.env`, and the script prints a reminder to keep `.env` elsewhere.

**Schedule.** Run it nightly at 02:30 from root's crontab (`crontab -e`). Local archives older than `ONECHAT_BACKUP_KEEP_DAYS` (default 14) are deleted.
```cron
30 2 * * * cd /opt/onechat && scripts/backup.sh >> /var/log/onechat-backup.log 2>&1
```

**Is it working?**
- The `BackupMissing` alert fires if there is no successful run in 26 hours. It reads `onechat_backup.prom`, which the script writes to `ONECHAT_BACKUP_METRICS_DIR`.
- `ls -lh /var/backups/onechat` shows the archives.
- A failed run exits non-zero, keeps no partial file and never deletes good archives.

**Restore drill, once a month:**
1. Copy last night's archive to a spare machine.
2. Run `make up`, then `scripts/restore.sh <archive> --identity onechat-backup.key`.
3. Sign in and ask a question in the playground.

A backup you have never restored is a hope, not a backup.

## Restore

```bash
scripts/restore.sh /var/backups/onechat/onechat-20261210T023000Z.tar.age --identity onechat-backup.key
```
What the script does:
1. Checks every checksum.
2. Asks you to type `restore`.
3. Stops caddy, api and worker.
4. Replaces the database in one transaction and verifies the schema revision.
5. Replaces the files.
6. Restores the indexes and their aliases from the snapshot.
7. Loads Redis (skip this with `--skip-redis`).
8. Starts everything and waits for `/readyz`.

On a **new server**:
1. Install Docker and clone the repo.
2. Put back `infra/.env`. It is `env` inside an encrypted archive: `age -d -i key archive | tar -xO ./env > infra/.env`.
3. Run `make up` once.
4. Restore.
5. Change DNS.

If the snapshot is missing or damaged, restore without it and rebuild each workspace's index from the stored originals with `POST /v1/platform/tenants/{id}/reindex`. This re-embeds every document, which costs time and embedding fees.

## Secrets and key rotation

| Secret | Rotate how | Effect |
|---|---|---|
| Provider API key | Platform → Providers → Add key, test it, then disable the old one | No downtime |
| KEK (`ONECHAT_KEKS`, first = active) | Prepend a new `id:key` (from `onechat generate-secrets`), restart api and worker, press **Rotate encryption** (`POST /v1/platform/keys/rotate-kek`), then remove the old KEK and restart | Stored keys are re-encrypted. Keep the old KEK until rotation reports success. |
| JWT signing keys (`ONECHAT_JWT_SIGNING_KEYS`, first = active) | Prepend a new key, restart, remove the old one after 15 minutes | Tokens signed with the old key keep working until they expire (15 min); refresh cookies are unaffected |
| `ONECHAT_URL_SIGNING_KEY` | Replace and restart | Outstanding download links stop working |
| `ONECHAT_IP_HASH_KEY` | Replace and restart | Rate-limit buckets and visitor hashes start fresh |
| Database passwords | `ALTER ROLE … PASSWORD` in psql, update `.env`, restart | — |

After any rotation, update the copy of `infra/.env` in your password manager.

## Monitoring

```bash
docker compose -f infra/docker-compose.yml --env-file infra/.env --profile monitoring up -d
ssh -L 3000:127.0.0.1:3000 you@server     # then open http://localhost:3000, dashboard "OneChat"
```
Before starting, configure:
- `GRAFANA_ADMIN_PASSWORD` in `infra/.env`;
- `infra/monitoring/alertmanager.yml`: by default alerts are only shown in Grafana (Alerting → Alert rules); add a
  Telegram, Slack or webhook receiver there to be notified;
- optionally, `ONECHAT_METRICS_TOKEN`, with the same value in `infra/monitoring/metrics_token`.

The profile adds about 400 MB of RAM.

- **API `/metrics`.** Requests by route template and status, answer time (widget and playground, cached or live), answers by outcome, model calls by outcome, limits hit, worker queue depth, stuck jobs and component health. The two API processes flush their counters to Redis every 5 s, so the numbers are totals across both. Worker jobs are measured from the database instead. Labels never contain workspace or user IDs.
- **Logs.** One JSON line per request (`onechat.access`: request_id, method, route, status, ms), plus application logs with request_id and tenant_id. Secrets are scrubbed by pattern. Commands:
  - `C logs -f api | grep '"status": 5'`
  - `C logs api | grep <request_id>`. Every API response carries its request ID in the `X-Request-ID` header, and error bodies include it.
- **Alerts** are in `infra/monitoring/alerts.yml`. Each one links to a section below.

## Incidents

Start every incident the same way:
- `C ps` shows what is down;
- `C exec api python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/readyz').read().decode())"` shows which component (`/readyz` is not routed publicly);
- the Grafana dashboard covers the last hour.

### API down
- Run `C ps api` and `C logs --tail 200 api`.
- An out-of-memory kill shows as `Exit 137`: see [Memory pressure](#memory-pressure).
- A crash on start usually means a configuration error: run `C run --rm api onechat check-config`.
- Restart with `C restart api`. The widget shows "Something went wrong. Try again." while the API is down; nothing is lost.

### A component is down
Check `/readyz`, which lists postgres, redis and opensearch.

- **postgres:** run `C logs postgres`. If it reports a full disk, see [Disk almost full](#disk-almost-full). Then `C restart postgres`. A corrupt database (rare) is a [restore](#restore).
- **redis:** `C restart redis`. AOF persistence keeps quotas and rate limits. If the AOF is damaged, run `C run --rm redis redis-check-aof --fix /data/appendonlydir/*.aof`. Losing Redis only resets limits, sessions and caches.
- **opensearch:** run `C logs opensearch` and `C exec opensearch curl -s localhost:9200/_cluster/health?pretty`.
  - "yellow" is normal on one node.
  - "red": check disk first, because OpenSearch stops writing above its 95% flood stage. After freeing space, clear the read-only block:
    ```bash
    C exec opensearch curl -s -XPUT localhost:9200/_all/_settings -H 'Content-Type: application/json' -d '{"index.blocks.read_only_allow_delete":null}'
    ```
  - A lost index can be restored from the last snapshot, or rebuilt with re-index.

### Errors or slow answers
- Find the slow or failing route on the dashboard ("Slowest routes", "Requests by status"), then grep the logs for 5xx lines and follow a `request_id`.
- Slow answers with a normal model latency point at retrieval. Check OpenSearch heap and disk. A sudden rise in cache misses after a prompt or FAQ change is expected: publishing retires cached answers.
- Slow answers that follow model latency mean a [model provider problem](#model-provider-failing).

### Model provider failing
- The gateway falls back down each workspace's model chain on its own; the circuit breaker stops calling a failing model for a short time.
- To see which model or key fails: Platform → Health and cost → Spend by provider (errors column), then Providers → **Test** each key.
- A 401/403 means a revoked key or a billing problem: add a new key and disable the old one.
- 429s mean the provider's rate limit: add a second key or a fallback model to the plan's chain.
- Workspace users see the generic retry message and never the provider's error text.

### Jobs stuck or queue growing
- Run `C logs --tail 200 worker`.
- Queue depth per queue is on the dashboard. Large scanned PDFs (OCR) are slow on CPU; a backlog that drains is fine.
- A job "running" for more than 2 hours (`JobsStuck`) means its worker died. Run `C restart worker`, then re-run it with **Reprocess** on the document, or `POST /v1/platform/tenants/{id}/reindex` for a re-index.
- The re-index lock expires on its own; the live index is never touched until the new one is complete.

### Database roles or migration
- The Postgres container creates or updates OneChat's four database roles from `infra/.env` on every start
  (`infra/postgres/ensure-roles.sh`), so a changed role password in `.env` takes effect after `make up`.
- `C logs postgres` shows "onechat: database roles are in place" once that has run; the health check waits for it.
- `C logs migrate` shows a failed migration. The API keeps running on the old containers until it succeeds.
- If `POSTGRES_PASSWORD` was changed after the first start, the superuser password inside the existing volume is
  updated on the next start as well.

### Disk almost full
- See what is using it: `df -h` and `docker system df -v`.
- Usual causes, in order:
  - old backups in `/var/backups/onechat`: lower `ONECHAT_BACKUP_KEEP_DAYS`;
  - Docker build cache: `docker builder prune -f`;
  - unused images: `docker image prune -f`;
  - Prometheus data: capped at 2 GB / 30 days;
  - uploads.
- Never delete files inside the `pgdata`, `osdata` or `files` volumes by hand.

### Memory pressure
On 8 GB the budget is roughly:

| Service | Memory |
|---|---|
| OpenSearch | 3 GB (1.5 GB heap) |
| Postgres | 1.5 GB |
| Worker | 1.5 GB |
| API | 1 GB |
| Redis | 0.5 GB |
| Caddy | small |
| Monitoring (optional) | 0.4 GB |

- If `MemoryPressure` fires, stop optional profiles first (eval, scan).
- The worker restarts its child processes after 1.2 GB (`--max-memory-per-child`).
- Private processing (`--profile private`) needs about 5 GB more: use a 16 GB server for it.

### TLS
Caddy obtains and renews certificates by itself, 30 days before expiry. If HTTPS fails:
- `C logs caddy | grep -i acme` shows the certificate requests;
- check that DNS points at the server and that ports 80 and 443 are reachable from the internet.

### A workspace is abusing the service
- Check spend and volume on Platform → Health and cost → Workspaces by spend.
- Tighten the workspace's plan, or the key's per-minute limit under Website chat.
- Suspend it under Platform → Workspaces. The widget stops answering immediately and the owner sees the reason in the console.
- A leaked website key can be revoked by the owner (Website chat → revoke). It also only ever works from the allowed origins.

## Capacity

The target is at least 20 workspaces with modest traffic on 4 vCPU / 8 GB.

| Limit | Comes from | What to do |
|---|---|---|
| Concurrent live answers | Plan `max_concurrent_chats` per workspace; the model provider's rate limits | Raise the plan limits; add keys |
| Search shards | `ONECHAT_OPENSEARCH_HEAP_GB` (shard budget shown on Health and cost) | Each workspace uses 1 shard (2 during a re-index). More heap allows more workspaces. |
| Disk | Uploads + indexes + backups | About 4× the size of uploaded originals, plus backups |
| CPU | OCR and re-index jobs | `--concurrency 2` on the worker; jobs queue rather than overload |

Measure before growing (see [Load testing](#load-testing)). The first upgrade is usually 16 GB RAM, which allows more OpenSearch heap and private processing.

## Load testing

Two tools are included; neither needs anything installed on the server.

- **Widget path:** `loadtest/widget_load.py`. It uses only the Python standard library and simulates visitors through the public widget: session, then 2–4 questions with think time. It reports time to first text and to the complete answer for cached and live answers, plus errors. One test machine is one IP, so raise the per-IP widget limit for the test only:
  ```bash
  ONECHAT_WIDGET_IP_RPM=10000 make up           # temporary
  python3 loadtest/widget_load.py --base https://your-domain --key oc_pk_… --origin https://allowed-site \
      --visitors 20 --duration 300 --think 8 --json /tmp/widget-load.json
  # then remove ONECHAT_WIDGET_IP_RPM and run make up again
  ```
- **Answer path with per-cache-layer tables:** `loadtest/locustfile.py` (Locust).
- **Offline answer path, no services:** `C run --rm api onechat bench offline`.

Every cache miss is a real model call: use a cheap model or a mock provider for long runs. Watch the dashboard while the test runs. Healthy means:
- no 5xx;
- widget p95 time to first text under 3 s for live answers, and complete answers under 10 s;
- queue depth flat.

## Routine checks

- **Weekly:**
  - Health and cost: error rate, spend per workspace, pending approvals;
  - Users: anyone still on a temporary password;
  - disk usage under 70%.
- **Monthly:**
  - [restore drill](#backups);
  - `git pull` of security fixes and rebuild (`make up`);
  - review the platform admins under Users.
- **Every release:**
  - CI green, which includes the branding gate, security scan, API reference drift check, dependency audits, unit/SQL/API tests and browser tests;
  - take a backup before deploying.
