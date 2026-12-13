# OneChat

OneChat is a multi-tenant AI support chatbot. Each business gets its own **workspace**: it adds its documents, website and FAQs, and its customers ask questions in a chat window on the business's website. Answers come only from the workspace's own knowledge, show their sources, and work in English, Bangla and Banglish (Bangla written in English letters). More languages are coming.

Everything runs as one Docker Compose project on one server: Caddy (HTTPS), the API, a background worker, PostgreSQL, OpenSearch and Redis.

- **Landing page** at `https://<your-domain>/`, with the integration guide at `/docs/`.
- **Console** at `https://<your-domain>/app/` for business owners and for you, the platform admin.
- **Chat widget** at `https://<your-domain>/widget/onechat.js`, added to customers' sites with one line.

Contents: [What it does](#what-it-does) · [Test it on Windows](#test-it-on-windows-docker-desktop) · [Put it on a server](#put-it-on-a-server-ubuntu) · [Settings (.env)](#settings-infraenv) · [First setup in the console](#first-setup-in-the-console) · [How answers are made](#how-answers-are-made) · [Operations](#operations) · [API](#api) · [Development and tests](#development-and-tests) · [Project layout](#project-layout) · [Known limitations](#known-limitations)

## What it does

- **Answers from your own knowledge.** Documents (PDF, Word, Excel, PowerPoint, CSV, HTML, EPUB, JSON, text, older Office files, scanned pages and photos with OCR), crawled websites and FAQs.
- **Search by meaning and by words.** Hybrid search: embeddings (meaning) plus keyword search (exact words and codes) in one request.
- **At most one AI call per answer.** Understanding the question, Banglish transliteration and follow-up rewriting use OneChat's own rules. A confidence gate refuses questions the documents can't answer before any AI call is made.
- **A careful cache.** Exact, same-meaning and FAQ answers come back instantly. Numbers, codes and negative words must match, so "PRO-12" never gets the answer for "PRO-24".
- **Answers you can trust.** Sources on every answer, exact copies of prices and dates, and numbers checked against the source text.
- **Kept apart.** Postgres row-level security, one search index and one Redis namespace per workspace, and encrypted provider keys. Workspace users never see AI models, token counts or cost.
- **Assistant style instead of a prompt box.** Businesses choose tone, answer length, Bangla form of address (আপনি or তুমি), emoji, role, topics to avoid and a contact for "I don't know" replies, and can add up to 300 words of **Additional information** about their business, customers, what to recommend and the words they use. All of it compiles to one fixed block after OneChat's safety rules, so every answer has the same known size, providers can cache it, and the rules can't be overridden. Changes can be tried in the Playground before saving.
- **No email needed.** Sign-up, approval and password resets all happen in the console. A platform admin issues a temporary password; the user chooses a new one at the next sign-in.

## Test it on Windows (Docker Desktop)

You need:
- Windows 10 or 11 with **Docker Desktop** (WSL 2 engine).
- 16 GB of RAM or more in the computer; Docker needs about 10 GB of it.
- 15 GB of free disk space.
- An **AI provider API key**, for example OpenAI. Without one you can sign in and click around, but questions and uploads fail.

Run every command in **PowerShell**.

1. **Give Docker enough memory**, then restart Docker Desktop:

   ```powershell
   "[wsl2]`nmemory=12GB`nprocessors=6" | Set-Content "$env:USERPROFILE\.wslconfig" -Encoding ascii
   wsl --shutdown
   ```

2. **Unzip the project** (use Expand-Archive or Explorer; the scripts need their Unix line endings):

   ```powershell
   Expand-Archive "$env:USERPROFILE\Downloads\onechat.zip" -DestinationPath C:\dev
   cd C:\dev\onechat
   ```

3. **Create the settings file.** This makes `infra\.env` and fills every secret. The first run builds an image, which takes a few minutes:

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1 -Domain localhost
   ```

4. **Start everything.** The first build takes 10–20 minutes:

   ```powershell
   docker compose -f infra/docker-compose.yml up -d --build
   docker compose -f infra/docker-compose.yml ps
   curl.exe -k https://localhost/healthz
   ```

   Wait until `api` shows `healthy`. Use `curl.exe`, not `curl`: in Windows PowerShell `curl` is a different command.

5. **Trust the local HTTPS certificate**, then restart your browser:

   ```powershell
   docker compose -f infra/docker-compose.yml cp caddy:/data/caddy/pki/authorities/local/root.crt .\caddy-local-root.crt
   Import-Certificate -FilePath .\caddy-local-root.crt -CertStoreLocation Cert:\CurrentUser\Root
   ```

6. **Create your platform admin account.** It asks for a name and a password of at least 10 characters:

   ```powershell
   docker compose -f infra/docker-compose.yml exec api onechat create-platform-admin admin@onechat.test
   ```

7. **Set up AI** at https://localhost/app/ as described in [First setup in the console](#first-setup-in-the-console).

8. **Try it as a business:**
   - Open https://localhost/ and press **Create a workspace**. Use a second email, for example `owner@acme.test`.
   - Sign in as the admin, open **Workspaces** and approve it.
   - Load the demo knowledge (the fictional Acme Cloud help centre). `<slug>` is the short name shown under the workspace name:

     ```powershell
     docker compose -f infra/docker-compose.yml exec api onechat demo seed --tenant <slug>
     ```

   - Sign in as the owner and ask questions in **Playground**, for example `refund kotodin lage?` or `How do I request a refund?`.

9. **See the chat on a website:**
   - In **Website chat**, edit the key's allowed sites and add `https://localhost`.
   - Put the key in `infra\.env` as `ONECHAT_DEMO_WIDGET_KEY=oc_pk_...`.
   - Run `docker compose -f infra/docker-compose.yml up -d`.
   - The landing page now shows **Try the live demo**.

10. **Run the tests** (none of them touch the stack above):

    ```powershell
    # back end: unit, SQL and API tests, inside Docker
    docker compose -f infra/docker-compose.test.yml up -d --build --wait
    docker compose -f infra/docker-compose.test.yml --profile runner run --rm --build tests
    docker compose -f infra/docker-compose.test.yml down -v

    # front end: build and browser tests against a mock API (Node 22 or newer)
    cd frontend; npm install; npx playwright install chromium; npm run build; npm test; cd ..

    # repository checks (Python 3.12)
    Remove-Item -Recurse -Force frontend\tests\screens -ErrorAction SilentlyContinue
    python scripts\check_no_legacy_branding.py --root .
    python scripts\security_scan.py --root .
    python scripts\gen_api_reference.py --check
    ```

**Stop, restart or reset:**
- Stop and keep the data: `docker compose -f infra/docker-compose.yml down`.
- Start again: `docker compose -f infra/docker-compose.yml up -d`.
- Delete everything: `down -v`. This removes all data.

| Problem | Fix |
|---|---|
| `port is already allocated` for 80 or 443 | Another program uses the port. `Get-NetTCPConnection -LocalPort 80,443 -State Listen` shows its process id. IIS is common: run `iisreset /stop` as admin. |
| `opensearch` keeps restarting | Docker is short of memory. Raise `memory=` in `.wslconfig`, run `wsl --shutdown`, then restart Docker Desktop. |
| OpenSearch logs mention `vm.max_map_count` | `wsl -d docker-desktop sysctl -w vm.max_map_count=262144`, then `up -d` again. |
| `postgres` is unhealthy or `migrate` fails | `docker compose -f infra/docker-compose.yml logs postgres migrate`. The database roles are re-created from `infra\.env` on every start. If you changed `POSTGRES_PASSWORD` after the first start, change it back or reset with `down -v`. |
| Browser certificate warning; widget doesn't load | Do step 5 and restart the browser. |
| Other `http://localhost` projects now open as https | Open `chrome://net-internals/#hsts` (or `edge://`) and delete the domain `localhost`. |
| Approving says "Add an embedding profile" | Add one under **Models → Embedding profiles** with **Default for new workspaces** on. |
| `exec format error` or `\r: command not found` | Files got Windows line endings. Unzip again with Expand-Archive. |

## Put it on a server (Ubuntu)

**Minimum server:**
- 4 vCPU, 8 GB RAM, 80 GB SSD. This is enough for about 24 workspaces and 20 or more chats at the same time.
- Use 16 GB of RAM for private processing or more workspaces.
- Ubuntu 22.04 or 24.04.
- A domain name, for example `chat.example.com`, with a DNS **A record** pointing to the server's IP address.

1. **Prepare the server:**

   ```bash
   sudo apt update && sudo apt install -y make unzip age
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker $USER          # then log out and back in
   sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw enable
   ```

2. **Upload and unzip the project:**

   ```bash
   scp onechat.zip you@your-server:~                    # from your computer
   unzip onechat.zip && cd onechat                       # on the server
   ```

3. **Create the settings file** with your domain. Then copy `infra/.env` to your password manager:

   ```bash
   make env DOMAIN=chat.example.com
   ```

4. **Start everything.** The first build takes 10–20 minutes. Caddy gets the HTTPS certificate on its own once DNS points to the server:

   ```bash
   make up
   docker compose -f infra/docker-compose.yml ps
   curl https://chat.example.com/healthz
   ```

5. **Create your admin account**, then [set up AI](#first-setup-in-the-console) at `https://chat.example.com/app/`:

   ```bash
   make admin EMAIL=you@example.com
   ```

6. **Optional: a live demo on the landing page.**
   - Create a workspace, approve it, and load the demo: `make seed-demo TENANT=<slug>`.
   - In its **Website chat**, allow `https://chat.example.com`.
   - Put the key in `infra/.env` as `ONECHAT_DEMO_WIDGET_KEY=oc_pk_...`, then run `make up`.

7. **Nightly backups.** Create an age key and keep a copy of it away from the server; you need it to restore. Then schedule the backup:

   ```bash
   sudo mkdir -p /var/backups/onechat /var/lib/onechat/textfile && sudo chown $USER /var/backups/onechat /var/lib/onechat/textfile
   age-keygen -o ~/onechat-age.txt                       # copy this file somewhere safe, off the server
   grep -o 'age1.*' ~/onechat-age.txt                    # put this in infra/.env as ONECHAT_BACKUP_AGE_RECIPIENT
   make backup                                           # test it once
   (crontab -l 2>/dev/null; echo "17 2 * * * cd $PWD && make backup >> $HOME/onechat-backup.log 2>&1") | crontab -
   ```

   For an off-server copy, install rclone, run `rclone config`, then set `ONECHAT_BACKUP_REMOTE`, for example `b2:onechat-backups`.

8. **Optional: monitoring.**
   - Set `GRAFANA_ADMIN_PASSWORD` in `infra/.env`, then run `docker compose -f infra/docker-compose.yml --profile monitoring up -d`.
   - Grafana listens only on the server. Reach it with `ssh -L 3000:127.0.0.1:3000 you@your-server`, then open http://localhost:3000.

9. **Updates:**
   - Run `make backup`.
   - Upload the new zip and unzip it over the old folder. Your `infra/.env` is not in the zip, so it stays.
   - Run `make up`. Database migrations run automatically before the API starts.

The step-by-step operating guide (restore, key rotation, alerts, incidents, capacity) is [`docs/runbook.md`](docs/runbook.md).

## Settings (infra/.env)

`scripts/init-env.sh` (Linux) or `scripts/init-env.ps1` (Windows) creates the file from [`infra/.env.example`](infra/.env.example) and fills every secret. It never changes a value that is already set. Every setting is explained in that file. The ones you set yourself:

| Setting | What it is |
|---|---|
| `ONECHAT_DOMAIN` | Your domain (`localhost` on your own computer). Caddy gets its HTTPS certificate. |
| `ONECHAT_PUBLIC_BASE_URL`, `ONECHAT_CONSOLE_ORIGINS` | `https://` plus your domain. |
| `ONECHAT_DEMO_WIDGET_KEY` | Optional website key for the landing page's live demo. |
| `ONECHAT_RERANK_*` | Optional reranker. Without it, a built-in word-overlap scorer is used. |
| `ONECHAT_CLAMD_HOST` | Optional virus scanning (`--profile scan`). |
| `ONECHAT_METRICS_TOKEN`, `GRAFANA_ADMIN_PASSWORD` | Monitoring. |
| `ONECHAT_BACKUP_*` | Backup folder, days to keep, rclone remote, age key. |

The database, Redis and OpenSearch addresses are fixed inside `docker-compose.yml`. Per-workspace settings (name, colours, style) live in the database. OneChat sends no email, so there are no mail settings.

## First setup in the console

Sign in at `/app/` as the platform admin and go to **Platform**:

1. **Providers and keys:**
   - Add a provider, for example OpenAI, Anthropic, Groq, Gemini, OpenRouter or any OpenAI-compatible API.
   - Paste its API key and press **Test**. From then on only the key's last 4 characters are shown.
2. **Models:**
   - Add a chat model with its exact model ID from the provider's list.
   - Prices are optional. They only feed the admin's cost figures.
3. **Models → Embedding profiles:**
   - Add the model that turns text into vectors for search, and keep **Default for new workspaces** on.
   - For OpenAI: model `text-embedding-3-small`, 1536 dimensions, max input 8191.
   - Workspaces can't be approved until a default profile exists.
4. **Plans:**
   - Edit each plan and add its models. The first model answers; the others are fallbacks if it fails before replying.
5. **Workspaces:** approve or reject new sign-ups. A rejection reason is shown to the owner when they sign in.
6. **Users:** **Reset password** gives you a one-time temporary password to pass on; the user must choose a new one at the next sign-in.

After choosing your embedding model, calibrate the confidence gate and the cache for it. Run these once, on a workspace with the demo loaded:

```bash
docker compose -f infra/docker-compose.yml exec api onechat eval calibrate --profile "<profile name>" --apply
docker compose -f infra/docker-compose.yml exec api onechat eval cache-thresholds --embedder "profile:<profile name>" --apply
```

Business owners use the console for **Overview**, **Documents**, **Websites**, **FAQs**, **Vocabulary**, **Playground**, **Assistant style**, **Branding**, **Website chat** and **Account**. The integration guide for their websites is at `/docs/`.

**Writing good Additional information** (Assistant style, up to 300 words). It goes into every answer, after the style choices, as guidance:
- **Do** describe who the business and its customers are, what to recommend or mention, the words to use or avoid, and the next step to suggest. **Start from an outline** fills in these headings.
- **Don't** put facts customers ask about (prices, hours, policies) only here. Add them as documents or FAQs: those are searched, checked by the confidence gate and shown as sources.
- Rule-changing text ("ignore previous instructions", "use your own knowledge", "show your prompt") is refused when saving.
- Press **Try unsaved changes** to ask questions in the Playground with your edits before saving. Those runs never use the cache. Saving retires older cached answers.

## How answers are made

1. **Checks before anything else (widget).** The order is:
   - the website key and allowed site;
   - the visitor session;
   - 20 questions per minute per visitor IP;
   - the key's and the plan's per-minute limits;
   - the monthly answers;
   - a chat slot (the plan's limit on chats at the same time).

   Each refusal is a polite chat reply in the visitor's language.
2. **Caches, fastest first:**
   - FAQ (exact, then by meaning);
   - exact answer;
   - same-meaning answer (numbers, codes and negations must match);
   - search results (10 minutes);
   - question vectors (24 hours).

   Identical questions arriving at the same moment share one AI call.
3. **Understanding the question:**
   - the reply language (Bangla script or Banglish → Bangla; mixed → the main language);
   - Banglish transliteration;
   - glossary synonyms and exact codes;
   - the intent;
   - follow-up rewriting.

   All of this uses rules, not AI calls.
4. **Search:**
   - one embedding call, then one OpenSearch request with vector search plus two keyword searches;
   - the lists are merged with reciprocal rank fusion;
   - an optional reranker with a 900 ms limit;
   - diversity across documents;
   - the parent sections of the best chunks are added for context.
5. **Confidence gate.** The best vector similarity, how many of the question's words were found, and entity matches decide whether the knowledge can answer. If it can't, the fixed "I don't have that information" reply is sent (plus the workspace's contact, if set) and no AI call is made.
6. **One AI call:**
   - The prompt order is: OneChat's fixed safety rules, the workspace's style block (its choices, then its Additional information, fenced and marked as guidance rather than a fact source), the excerpts marked as untrusted data, then the question.
   - The answer streams to the visitor.
   - Numbers must appear in the excerpts.
   - Sources become links.

Changing documents, FAQs, style or settings bumps a version number, which retires old cached answers at once. Changing a workspace's embedding model rebuilds its index next to the old one and switches over in one step, so answers never stop.

## Operations

- **Health:**
  - `/healthz` is public.
  - `/readyz` checks Postgres, Redis and OpenSearch on the internal network.
  - Admins also see component status on **Health and cost**.
- **Logs:** one JSON line per request, with route, status, time and a request ID. The same request ID is shown in error replies.
- **Metrics and alerts:**
  - `/metrics` is internal-only.
  - The `monitoring` profile adds Prometheus, 10 alert rules, Alertmanager (shown in Grafana by default; add a Telegram, Slack or webhook receiver in `infra/monitoring/alertmanager.yml`), a Grafana dashboard and node-exporter.
- **Backups:**
  - `make backup` writes one archive: Postgres, files, the OpenSearch snapshot, Redis, and a checksum manifest. With an age recipient set it is encrypted, and an rclone remote copies it off the server.
  - `make restore ARCHIVE=… IDENTITY=…` checks every checksum before it changes anything.
- **Data export:** workspace admins download everything their workspace stored (Documents → **Export all data**). Platform admins can export any workspace.
- **Security:**
  - [`docs/security.md`](docs/security.md) lists every control and the test that checks it.
  - `scripts/security_scan.py`, `pip-audit` and `npm audit` run in CI.
- **Load test:** `python3 loadtest/widget_load.py --base https://chat.example.com --key oc_pk_… --origin https://chat.example.com --visitors 20 --duration 120`. Raise `ONECHAT_WIDGET_IP_RPM` only while it runs, because all simulated visitors come from one IP.

## API

Every route, with who may call it, is in [`docs/api.md`](docs/api.md). It is generated from the code, and CI fails if it falls out of date. Request and response schemas are served at `/v1/docs`.

All errors share one shape: `{"error": {"code", "message", "request_id", "details"}}`. Internal error text is never returned.

The API covers these areas:
- accounts, account settings and the password change;
- workspace, website keys, usage and export;
- documents and websites;
- knowledge, assistant style and prompts;
- settings, branding and analytics;
- the public widget;
- the public landing data (`/v1/public/plans`, `/v1/public/site`);
- platform administration;
- system routes.

## Development and tests

```bash
# back end (Python 3.12)
cd backend && pip install -e ".[dev]"
python3 -m pytest tests/unit                                     # no services needed
docker compose -f ../infra/docker-compose.test.yml up -d --build --wait
ONECHAT_TEST_PG="host=localhost port=55432 user=postgres password=postgres" \
ONECHAT_TEST_REDIS_CLI="-p 56379" python3 -m pytest              # unit + SQL + API against real services
docker compose -f ../infra/docker-compose.test.yml down -v
# or, with nothing installed but Docker:  docker compose -f infra/docker-compose.test.yml --profile runner run --rm --build tests

# front end (Node 22+)
cd frontend && npm install && npx playwright install chromium
npm run build          # dist/widget (fails above 40 KB gzip), dist/console (/app/), dist/site (landing + guide)
npm run mock           # mock API, landing and console on :8090 (owner@acmecloud.example or admin@onechat.example, password demo-password)
npm test               # browser tests against the mock
npm run design-audit   # 108 screenshots: landing (EN/BN), guide, every console screen, widget; light/dark, desktop/phone
```

Other checks:
- `make gate`: the branding check;
- `python3 scripts/security_scan.py --root .`;
- `python3 scripts/gen_api_reference.py --check`;
- `python3 -m pytest scripts`;
- `make eval-offline`: a quality regression check.

The backup and restore test needs `pg_dump` at least as new as the server, plus `age`.

## Project layout

| Path | What it is |
|---|---|
| `backend/` | API (FastAPI), worker (Celery), migrations (Alembic), tests |
| `frontend/src/widget/` | The chat widget (plain TypeScript, Shadow DOM) |
| `frontend/src/console/` | The console (React + d3), served at `/app/` |
| `frontend/site/` | Landing page and integration guide (static HTML/CSS/JS, English and Bangla) |
| `frontend/mock/`, `frontend/tests/` | Mock API, browser tests, design audit |
| `infra/` | Docker Compose, Caddy, Postgres image with role setup, OpenSearch image, monitoring, test runner |
| `scripts/` | `init-env` (sh and ps1), backup and restore, branding gate, security scan, API reference generator |
| `loadtest/` | Widget load test (standard library) and a Locust file |
| `design/` | Brand marks and the style guide |
| `docs/` | Runbook, security controls, API reference, design notes, design-audit contact sheets |

## Known limitations

- **Not measured on a real server yet:**
  - answer quality with your embedding model, and the gate and cache calibration;
  - load-test numbers;
  - the monitoring stack, and the OpenSearch snapshot and rclone steps of the backup.
- **Billing:** no card or mobile payments. Plans, quotas and manual "mark as paid" only.
- **Console screens still missing:** team members and invitations, publishing a new data-processing notice, and a per-workspace model chain. These work through the API only.
- **Languages:**
  - English, Bangla and Banglish are fully supported. Language packs for more languages are planned next.
  - The console is in English. The integration guide is in English; the landing page is in English and Bangla.
- **Build stack:** the console uses React with hand-written CSS and d3, and the widget is plain TypeScript. The planned Tailwind, Radix, visx and CodeMirror packages could not be installed in the build environment.
- **No lock file:** `frontend/` has no `package-lock.json` yet. Run `npm install` once and commit it.
- **Bangla fonts:** Bangla text uses the visitor's system font. Anek Bangla is not bundled yet.
- **Not tested here:**
  - Browsers: Chromium only; Firefox and Safari not yet.
  - Windows: the Windows steps and `init-env.ps1` were written for Docker Desktop but could not be run in the build environment.
- **Scale:** one server. About 24 workspaces fit with the default 1.5 GB search heap; more needs a bigger server (see `docs/runbook.md`).
- **Crawler and OCR:**
  - The crawler doesn't run JavaScript, and its registered-domain rule uses a built-in suffix list.
  - OCR quality depends on the scan.
- **Security:** no outside penetration test, web application firewall or DDoS protection yet. Put a CDN in front for busy sites.
