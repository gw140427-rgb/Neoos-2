# NeoOS-2

MCP-compatible server and SQLite task manager for the NeoOS rebuild.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run tests to verify the setup:

```bash
python -m unittest discover -s tests -v
```

## Running the server

Run the MCP server over stdio for an MCP client:

```bash
python neoos_mcp.py
```

By default, the SQLite database is created at `data/neoos.sqlite3`. Set `NEOOS_DB_PATH` to choose an exact database file path, or set `NEOOS_DATA_DIR` to change the default data directory. Existing `tasks.json` and `journal.jsonl` files are imported once and left in place. SQLite uses WAL mode and a busy timeout.

## Tools exposed by MCP

- `neoos_status`: runtime and database status.
- `list_tasks`: list task records.
- `add_task`: add a queued task.
- `update_task_status`: update a task to `queued`, `in_progress`, `blocked`, or `done`.
- `read_journal`: read recent journal entries.

The worker is deliberately **non-executing**: it records a heartbeat and summarizes queued tasks. It does not run shell commands, deploy services, modify Render, or delete data.

## Scheduled worker

The workflow in `.github/workflows/neoos-heartbeat.yml` runs hourly on GitHub Actions and can also be started manually. GitHub-hosted workflow runners are ephemeral, so the workflow is a test/heartbeat only; it is not the durable database host.

## Persistent VPS deployment

On a Podroid node, store the database on a persistent path such as `/var/lib/neoos/neoos.sqlite3` by setting `NEOOS_DB_PATH`. A systemd unit template is in `deploy/systemd/neoos-mcp.service`; backend setup is documented in [docs/vps/README.md](docs/vps/README.md).

`vps_server.py` is a separate authenticated, read-only Docker status API: it does not create/delete containers or execute terminal commands.

`podroid_vps_server.py` is the writable panel behind the console. `python3 podroid_vps_server.py` alone connects the site: it creates and reuses a 0600 token file (`.neoos_api_token`), starts a cloudflared quick tunnel when the binary is present (`--no-tunnel` to skip), prints the backend URL, token, the two Vercel variables and the `/cloud` advanced values, and can upsert those variables with `VERCEL_TOKEN` + `VERCEL_PROJECT_ID`. It lists containers with live CPU/RAM and published ports, creates capped guest containers (`--cap-drop=ALL`, `--security-opt=no-new-privileges`, fixed memory/CPU/PID limits, one free port from 8101–8199), starts/stops/reboots/deletes them, serves a one-shot web terminal (`POST /api/instances/{id}/exec`), caps simultaneous guests (`MAX_CONTAINERS`, `429 capacity_full`), expires guests after 30 minutes, and never touches containers it did not create or anything named `box` / `user-vps-*`. Endpoints, environment variables and guardrails: [docs/vps/README.md](docs/vps/README.md).

## NeoOS apps

One portal, four apps (`docs/index.html`):

- **Neo AI 채팅** — [docs/ai/index.html](docs/ai/index.html), served at `/ai`. Selectable models: Neo-2.0, Neo-1 Plus and Neo-1 (the buttons are registered client-side; the backend maps each id with `AI_MODELS`). The Neo-2 series uses 2024 (GPT-4o era) knowledge as its baseline.
- **NeoOS Cloud** — [docs/cloud/index.html](docs/cloud/index.html), served at `/cloud`. Podroid-only guest console with a local engine: deploy, start/stop/reboot/delete and the web terminal work without any backend, with state kept in the browser. `MAX_INSTANCES=4`, Podroid guests are cleaned up after 30 minutes, `ask-cli` install guide, and the Railway free-sandbox quick start. An optional API mode forwards actions to the Podroid backend ([docs/vps/README.md](docs/vps/README.md)).
- **NeoOS CapCut Studio** — [docs/editor/index.html](docs/editor/index.html), served at `/editor`. Browser video editor: canvas preview, timeline, text overlays, filters, speed control, and MediaRecorder export.
- **콩밥 먹기: 감옥 생존기 v1.1** — [docs/bean-jail/index.html](docs/bean-jail/index.html), served at `/game`. Retro-sound survival mini game with new events and a hidden ending.

`/vps` and `docs/vps/index.html` redirect to `/cloud`; the Podroid dashboard is NeoOS Cloud. Routing lives in `vercel.json` (root and `docs/`).

The AI chat backend is [neo_ai_server.py](neo_ai_server.py): `GET /health` reports the upstream and `POST /chat` forwards a mapped model plus up to 12 messages to any **OpenAI-compatible** API. The upstream and its key live only in the server environment (`AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL`, optional `AI_MODELS` / `AI_FALLBACKS`), so the same code serves OpenRouter, Groq, Google AI Studio and a local Ollama (`http://127.0.0.1:11434/v1`) without a client-side key; abuse is capped by a per-IP rate limit and a single-generation lock. `models/*/Modelfile` still defines the local Ollama variants (Neo-2 = 1.5B, Neo-2 Plus = 3B, Neo-2 Mini = 0.5B base) for `./start_ai.sh`, and the port is `NEO_PORT`, then `PORT`, then 8091. The Vercel functions in `docs/api/` (`chat.js`, `health.js`, `billing.js`) need no separate backend: `/api/chat` uses `AI_BACKEND_URL` when it is set and otherwise calls a provider directly with `OPENROUTER_API_KEY`, `GROQ_API_KEY` or `GEMINI_API_KEY` (first one present wins). With none of them set it answers `503 ai_not_configured` — it never invents a reply. Default models are the ones each provider serves today (`OPENROUTER_MODEL`, `GROQ_MODEL`, `GEMINI_MODEL` override them); model ids are provider-specific, so check the provider's console and `GET /api/health`.

> The admin panel and API settings are stored in the browser. In local-engine mode nothing is deployed to a node: guests are simulated in the browser. Real actions only happen in API mode, where protection comes from the Podroid API token, the 4-guest quota and the 30-minute TTL.

## AI plans, quotas and billing (`/ask` web beta)

`/ask` runs a browser console for `ask-cli` on top of `POST /api/chat`, with the plan rules the site promises:

| plan | modes | limits | extras |
| --- | --- | --- | --- |
| `free` | `ask` only | weekly 40 | — (basic features only) |
| `paid` | `ask` + `code` | 5h 60 · daily 200 · weekly 600 | early access, reset tickets (초기화권), paid features, unlimited coding inside those windows |

Windows are rolling: they start at first use and refill after 5h / 24h / 7 days. Numbers live in
`api/_lib/plans.js` and `supabase/migrations/20261204_plans_usage_billing.sql` (both start at the table above;
`NEOOS_LIMITS='{"paid":{"weekly":800}}'` overrides them per deployment).

Server-side enforcement is real when Supabase is configured, and honestly labelled when it is not:

- `POST /api/chat` takes one request from the quota with the SQL function `consume_quota` (atomic, row-locked),
  refunds it (`refund_quota`) when the provider call fails, and answers `403 plan_required` for `code` on `free`
  or `429 quota_exceeded` with the window and reset time.
- With no `SUPABASE_SERVICE_ROLE_KEY` (or no login) it answers with `quota.enforced: false` and the page shows a
  per-device preview counter. Nothing pretends the server is counting.

**Setup, in order**

1. Run `supabase/migrations/20261204_plans_usage_billing.sql` once in the Supabase SQL editor (idempotent; the file
   ends with queries to verify the tables).
2. Vercel → Environment Variables: `SUPABASE_SERVICE_ROLE_KEY` (server only, never in the browser bundle).
3. For live replies add one of `OPENROUTER_API_KEY` / `GROQ_API_KEY` / `GEMINI_API_KEY` (or `AI_BACKEND_URL`).
4. For paid upgrades at zero monthly cost, add `NEOOS_REDEEM_CODES` — codes are comma/space separated and read
   `CODE[:days[:reset_tickets]]`, e.g. `NEOOS-BETA-2026:30:3,TEAM-PASS:90:5`. Redeeming one is a real DB upgrade
   (`user_plans`, `billing_events`), one redemption per account per code. Multiple-use codes belong in the
   `redeem_codes` table instead (`max_uses`, `expires_at`, `active`).

**Card checkout stays off until a PG is connected**: without `PAYMENT_CHECKOUT_URL`, `POST /api/billing
{action:"checkout"}` answers `503 billing_pending` instead of faking a payment.

| variable | purpose |
| --- | --- |
| `PAYMENT_CHECKOUT_URL` | checkout endpoint (Polar / Toss / PortOne / Stripe / custom) that receives `{user_id, email, plan, days, success_url, cancel_url, metadata}` and returns `{url}` |
| `PAYMENT_CHECKOUT_MODE` | `api` (default) or `link` for a fixed payment link |
| `PAYMENT_PROVIDER` | label stored with the billing event (`polar`, `toss`, `portone`, `stripe`, …) |
| `PAYMENT_WEBHOOK_SECRET` | HMAC-SHA256 secret for `POST /api/billing/webhook` |
| `NEOOS_SITE_URL` | origin used for the success/cancel URLs (default `https://neoos-2.vercel.app`) |

The webhook accepts `x-neoos-signature: sha256=<hex>` (HMAC of the raw body) or a Stripe-style
`t=<ts>,v1=<hex>` header (HMAC of `"<ts>.<body>"`, 5-minute tolerance). It reads the user from
`data.object.metadata.user_id`, `data.object.client_reference_id` or `metadata.user_id`, the event id from
`id`, and treats `payment.succeeded`, `checkout.session.completed`, `subscription.active`, `order.paid` … as a
paid upgrade. Grants are idempotent per `(user_id, external_id)` in `billing_events`.

Endpoints: `GET /api/billing` (plan, usage, reset tickets, billing readiness) · `POST /api/billing
{action:"checkout"|"redeem"|"reset_ticket"}` · `POST /api/billing/webhook` · `GET /api/health` ·
`POST /api/chat {mode, messages}`. `api/` and `docs/api/` are byte-identical copies (`tools/sync-docs-api.sh`) so both
possible Vercel roots work.

## Docker

`Dockerfile` 하나로 네 백엔드를 같은 이미지에서 띄운다. 무엇을 띄울지는 `NEOOS_SERVICE`
(`podroid`·`status`·`mcp`·`ai`)로 고르고, 포트는 `PORT` 하나로 정해진다(Hugging Face Space 는
`SPACE_ID` 가 있으면 7860, 그 밖은 8000).

```sh
# 어디서든: 저장소를 받고 폴더로 들어간 뒤 빌드한다(Dockerfile 은 폴더 안에 있다).
git clone https://github.com/gw140427-rgb/Neoos-2.git && cd Neoos-2
docker build -t neoos-2 .
docker run -p 8000:8000 -e NEOOS_API_TOKEN=... neoos-2          # panel
docker run -p 8091:8091 -e NEOOS_SERVICE=ai -e AI_BASE_URL=... neoos-2   # /ai backend
```

도커가 있는 폰(Podroid·Termux)이라면 파이썬 한 줄로 충분하다:
`git clone … && cd Neoos-2 && python3 podroid_vps_server.py` — 토큰 자동 생성, cloudflared
공개 터널, Vercel에 넣을 두 값 출력, (선택) Vercel 환경변수 자동 갱신까지 한다.

도커가 있는 서버(VPS·Podroid)의 compose 예시는 `docker-compose.yml` 과 `docs/deploy/docker.md`, Space 설정은
`docs/deploy/hf-space-readme.md` 에 있다. 패널은 호스트 도커 소켓이 필요해서 도커가 없는
PaaS(Hugging Face·Render)에서는 `ai`·`mcp` 만 쓸 수 있다.

## Safety and persistence

- SQLite is included with standard Python builds; no paid database service is required for this configuration.
- The database persists only when its file is placed on a persistent disk on the Podroid node.
- Keep backups. Do not store passwords, API keys, or private personal information in task descriptions.
- No external object storage is connected; task data stays in local SQLite on the node.
- Never commit environment files or tokens.
