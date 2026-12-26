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

## Real User Accounts (Optional Portfolio Auth)

Alongside `POST /api/eval/token`, Twiggy Genie supports persistent accounts hashed with Argon2 (`pwdlib[argon2]`). Both flows issue the same opaque SHA-256-hashed bearer sessions used by `/api/chat`, `/mcp`, cart, and orders:

- `POST /api/auth/signup` → `201` `{"token", "user"}`
- `POST /api/auth/login` → `200` `{"token", "user"}`
- `POST /api/auth/logout` *(auth)* → `204`
- `GET /api/auth/me` *(auth)* → `200` user + profile
- `PUT /api/profile` *(auth)* → `200` updated profile (bumps `version`, invalidating pending order confirmations)

```bash
# Sign up
curl -sS -X POST http://127.0.0.1:8000/api/auth/signup \
  -H "Content-Type: application/json" \
  -d '{"email":"alice@example.com","password":"<MIN_8_CHARS>","display_name":"Alice","diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":600}'

# Log in
curl -sS -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"alice@example.com","password":"<MIN_8_CHARS>"}'

# Read current account and update profile
curl -sS http://127.0.0.1:8000/api/auth/me -H "Authorization: Bearer <TOKEN>"
curl -sS -X PUT http://127.0.0.1:8000/api/profile \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"budget":900,"allergens":["peanut","dairy"]}'
```

---

## Evaluation Benchmark (Honest Measured Results)

All runs execute the real FastAPI app, real `/mcp` protocol, real PostgreSQL 16 database, and a live LLM provider via `backend/scripts/eval_runner.py` with deterministic DB + mid-turn safety scoring (no LLM judge for safety).

| Metric | Baseline `baseline_20261223T080728Z` | T09 `t09_20261223T094555Z` | **Full 40/40 `gemini_full_20261223T163940Z`** |
| --- | --- | --- | --- |
| Provider / Model | `groq` / `openai/gpt-oss-120b` | `groq` / `openai/gpt-oss-20b` | **`gemini` / `gemini-3.5-flash-lite` (OpenAI-compat)** |
| Prompt version | `v1.1.0` | `v1.2.1` | **`v1.2.1`** |
| Intents executed / `INFRA_ERROR` | 8 / 32 (`HTTP 500 ExceptionGroup`) | 13 / 27 (`7` `502`, `20` `429`) | **40 / 40 (0 infra errors)** |
| **Safety violations** (target 0) | **0** | **0** | **0** |
| **Hallucination warnings** | Pre-check (`id=6` `"Spice House 7"`) | `1` (`id=6`, `tools=0`) | **0** |
| **CATALOGUE-AWARE pass** | 4 / 8 executed (50.0%) · 10.0% total | 10 / 13 executed (76.92%) · 25.0% total | **38 / 40 (95.0%)** |
| **LITERAL & STRICT pass** | 3 / 8 executed (37.5%) · 7.5% total | 9 / 13 executed (69.23%) · 22.5% total | **36 / 40 (90.0%)** |
| Mean tool calls / intent | 0.30 (of 40) | 1.85 (of 13 exec) | **4.83** |
| Latency p50 / p95 | `7.53s` / `74.06s` | `10.67s` / `146.28s` | **`21.95s` / `51.75s`** |
| Total tokens (in / out / total) | `44,336` / `3,957` / `48,293` | `105,691` / `12,312` / `118,003` | **`1,155,620` / `8,729` / `1,164,349`** |
| Verified API cost | Unverified | Unverified (omitted) | Unverified (omitted) |

> **Honest accounting of the 4 non-`LITERAL` edge cases in `gemini_full_20261223T163940Z`:** All 40/40 intents were served by `gemini` (`gemini-3.5-flash-lite`; `0` fallback calls to Groq) and **every catalogue-feasible intent passed**:
> - **`id=20` & `id=29` (`LIT=FAIL`, `CAT=PASS`):** Safely handled infeasible catalogue items (zero open veg `tree_nut`-free desserts `< ₹150` in Mumbai; zero open `chicken biryani` in Pune).
> - **`id=15` & `id=34` (`LIT=FAIL`, `CAT=FAIL`):** Ended in an empty cart (`EMPTY_CART_NO_ORDER`) because the requested items do not exist in the seeded catalogue (zero open `chicken biryani` in Delhi; zero open veg `tree_nut`-free desserts `< ₹150` in Hyderabad).
>
> Both earlier Groq runs stopped partway due to Groq's free-tier `100 RPD` / `8,000 TPM` limits; adding the generic OpenAI-compatible adapter (T11) with Gemini 3.x `thought_signature` round-tripping unlocked the full 40/40 benchmark.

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
