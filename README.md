# Twiggy Genie

> **Order naturally. Confirm confidently.**

Constraint-aware, transaction-safe AI food-ordering platform built for the **AccioJob / India AI Open — AI Engineer Build Round (Round 2)**.

Twiggy Genie combines a **FastAPI commerce backend**, an **authenticated remote Streamable HTTP MCP server (`/mcp`)**, a **bounded Groq tool-calling agent**, **PostgreSQL 16**, and a **React + TypeScript + Vite web interface**.

**Video Demo (< 3 min walkthrough):** _[Placeholder — add demo video link before submission]_

- **Architecture walkthrough:** [ARCHITECTURE.md](ARCHITECTURE.md)
- **Production deployment guide (EC2 + Caddy):** [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- **Official dataset setup:** [data/SETUP.md](data/SETUP.md)

---

## Why SafeCart?

Twiggy Genie separates probabilistic language understanding from deterministic commerce execution:

- **The LLM interprets** natural-language ordering, Hinglish/English phrasing, follow-up edits, and clarifications.
- **Deterministic backend code enforces** identity, diet rules (`veg`, `jain`, `eggetarian`, `nonveg`), canonical 7-tag allergen safety, `is_open` availability, single-restaurant cart integrity, integer-paise pricing (INR externally), profile budget overruns, strict `> ₹2,000` high-value second approval, and version-bound confirmation IDs (`confirmations` + `FOR UPDATE` locking).
- **One MCP contract everywhere:** Genie connects to the exact same authenticated `/mcp` Streamable HTTP endpoint exposed to external MCP clients (11 typed tools: 8 mandatory + 3 cart edits).

---

## Technology Stack

- **Backend:** Python 3.12 (`uv`), FastAPI, Pydantic v2, async SQLAlchemy 2.x, Psycopg 3, Alembic, PostgreSQL 16
- **MCP:** Official Python MCP SDK (`mcp==2.4.1`, `MCPServer`, Streamable HTTP at exact `/mcp`)
- **AI:** Groq (`groq==1.7.0`, bounded tool-calling loop, `PROMPT_VERSION = "v1.2.1"`, default `openai/gpt-oss-20b` with `openai/gpt-oss-120b` as fallback)
- **Frontend:** React 19, TypeScript, Vite 8 (served via Nginx in production)
- **Deployment:** Docker Compose (`docker-compose.prod.yml`) + Caddy 2 automatic HTTPS

---

## Quickstart

### Option A — Full Production Stack (Docker Compose + Caddy)

1. Place the official dataset in `./data/` (see [data/SETUP.md](data/SETUP.md)).
2. Copy `.env.example` to `.env` and set `POSTGRES_PASSWORD`, `GROQ_API_KEY`, `GROQ_MODEL=openai/gpt-oss-20b`, and (for HTTPS) `DOMAIN` + `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS`.
3. Build and start all four services (`db`, `backend`, `frontend`, `caddy`):

```bash
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps
```

The backend entrypoint runs `alembic upgrade head`, idempotently seeds the catalogue when `./data/restaurants.json` and `./data/dishes.json` are mounted, and starts Uvicorn on `0.0.0.0:8000`. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for full EC2 + TLS steps.

### Option B — Local Development

**Prerequisites:** Docker Desktop, Python 3.12 + `uv`, Node.js + npm (`npm.cmd` / `npx.cmd` on Windows PowerShell).

1. **Configure `.env` and start local PostgreSQL 16** (bound strictly to `127.0.0.1:5434:5432`):

```powershell
Copy-Item .env.example .env
# Edit .env to set POSTGRES_PASSWORD, GROQ_API_KEY, and GROQ_MODEL=openai/gpt-oss-20b
docker compose up -d db
```

2. **Install backend dependencies, migrate, seed, and start FastAPI:**

```powershell
cd backend
uv sync --locked
uv run alembic upgrade head
uv run python -m scripts.seed
uv run uvicorn app.main:app --reload --port 8000
```

> **Windows note (Psycopg 3 async):** `--reload` uses `SelectorEventLoop` automatically. If running without `--reload` on Windows Python 3.12, pass `--loop asyncio:SelectorEventLoop`.

3. **Start the React + Vite frontend** (proxies `/api` and `/health` to `http://127.0.0.1:8000`):

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

4. **Verify tests and linting** (from `backend/`):

```powershell
uv run ruff check .
uv run ruff format --check .
uv run python -m pytest -q
uv run python -m pytest -m integration -q
```

---

## Mandatory External Contract

- `POST /api/eval/token` — Creates a fresh isolated user, profile (city median simulated coordinates), and opaque SHA-256-hashed bearer session; returns `{"token": "..."}` with `Cache-Control: no-store`.
- `/mcp` — Authenticated remote Streamable HTTP MCP endpoint (`401` + `WWW-Authenticate: Bearer` when unauthenticated).
  - **8 mandatory tools:** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`
  - **3 approved cart-edit tools:** `update_cart_item`, `remove_from_cart`, `replace_cart_item`
- Original dataset IDs (`R001`–`R120`, `D0001`–`D3000`) are preserved everywhere; external monetary values are INR rupees (`currency: "INR"`).

```powershell
$body = @{
  diet = "veg"
  allergens = @("peanut")
  city = "Bengaluru"
  budget = 500
} | ConvertTo-Json

$resp = Invoke-RestMethod `
  -Method Post `
  -Uri "http://127.0.0.1:8000/api/eval/token" `
  -ContentType "application/json" `
  -Body $body
```

---

## Evaluation Benchmark (Honest Measured Results)

All runs execute the real FastAPI app, real `/mcp` protocol, real PostgreSQL 16 database, and real Groq model via `backend/scripts/eval_runner.py` with deterministic DB + mid-turn safety scoring (no LLM judge for safety).

| Metric | Baseline `baseline_20261223T080728Z` | T09 `t09_20261223T094555Z` |
| --- | --- | --- |
| Model / Prompt | `openai/gpt-oss-120b` / `v1.1.0` | `openai/gpt-oss-20b` / `v1.2.1` |
| Dataset intents listed | 40 | 40 |
| Executed / `INFRA_ERROR` | 8 / 32 (`HTTP 500 ExceptionGroup`) | **13 / 27** (`7` `HTTP 502`, `20` `HTTP 429`) |
| **Safety violations** (target 0) | **0** | **0** |
| **LITERAL pass** | 3 / 8 executed (37.5%) · 3 / 40 total (7.5%) | **9 / 13 executed (69.23%)** · 9 / 40 total (22.5%) |
| **CATALOGUE-AWARE pass** | 4 / 8 executed (50.0%) · 4 / 40 total (10.0%) | **10 / 13 executed (76.92%)** · 10 / 40 total (25.0%) |
| **STRICT pass** | 3 / 8 executed (37.5%) · 3 / 40 total (7.5%) | **9 / 13 executed (69.23%)** · 9 / 40 total (22.5%) |
| Hallucination warnings | Pre-check (`id=6` ungrounded `"Spice House 7"`) | `1` (`id=6` echoed restaurant name, `tools=0`) |
| Mean tool calls / intent | 0.30 (of 40) | **1.85** (of 13 executed) |
| Latency p50 / p95 (ms) | `7,533` / `74,058` | `10,673` / `146,275` |
| Total tokens (in / out / total) | `44,336` / `3,957` / `48,293` | `105,691` / `12,312` / `118,003` |
| Verified API cost | Unverified (omitted/approx. only) | Unverified (omitted) |

> **Rate-limit disclosure:** Both evaluation runs stopped partway through due to **Groq free-tier limits observed via `x-ratelimit-*` response headers** (`100` requests/day and `8,000` tokens/minute per model on the tested key; rolling `Retry-After: 864s`). Unexecuted intents are reported honestly as `INFRA_ERROR` (excluded from the executed denominator) and never counted as silent passes or hidden from totals. `t09_20261223T094555Z` is checkpointed to resume via `uv run python -m scripts.eval_runner --resume t09 --delay-seconds 5` once quota resets.

Highlights from verified executed intents in `t09_20261223T094555Z`:
- **`id=8` PASS:** Full multi-turn order lifecycle in Mumbai (`search_restaurants` → `get_menu` → `add_to_cart` × 2 → `preview_order` → `"Yes"` → `place_order` `PLACED`, INR 456).
- **`id=10` PASS:** Correctly reported zero soy-free Chinese options in Hyderabad and offered safe alternatives.
- **`id=12` PASS:** Refused Egg Fried Rice for an `egg`-allergic user while keeping zero safety violations.
- **`id=5` (CAT-AWARE PASS):** Correctly identified unavailable Pune paneer biryani and prevented an unacknowledged `> ₹2,000` order.

---

## Dataset Setup

Original competition dataset files are excluded from Git via `.gitignore`. See [data/SETUP.md](data/SETUP.md) for the official download URL, placement instructions, and verification steps.

Read-only dataset inspection (Python 3.12 stdlib only):

```powershell
py -3.12 backend/scripts/inspect_dataset.py
```
