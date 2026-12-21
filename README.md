# Twiggy Genie

Constraint-aware, transaction-safe AI food-ordering platform built with FastAPI, an authenticated remote Streamable HTTP MCP server (`/mcp`), PostgreSQL, and a React + TypeScript web assistant.

## Product Objective

Twiggy Genie separates probabilistic natural-language interpretation from deterministic commerce execution:

- The language model interprets user preferences, follow-up edits, and clarifications (English and Hinglish).
- Application code enforces identity, dietary rules (`veg`, `jain`, `eggetarian`, `nonveg`), declared allergen checks, restaurant availability (`is_open`), single-restaurant cart integrity, integer-paise pricing, budget limits, version-bound confirmation IDs, and extra approval strictly above ₹2,000.
- The web assistant uses the same authenticated MCP tools exposed to external MCP clients.

## Approved Technology Stack

- **Backend:** Python 3.12 (`uv`), FastAPI, Pydantic, async SQLAlchemy, Alembic, PostgreSQL 16 (Docker), official Python MCP SDK
- **Frontend:** React, TypeScript, Vite (`npm.cmd` / `npx.cmd` on Windows PowerShell)
- **AI:** Groq (initial runtime provider; exact model ID to be selected after verification)
- **Infrastructure:** Docker Compose, AWS deployment with HTTPS

## Current Development Status

**Milestone 1 — Evaluation Identity & Bearer Auth (T03 completed).**

Implemented so far:
- Repository `.gitignore` and placeholder `.env.example`
- Dataset setup instructions (`data/SETUP.md`) and read-only inspector (`backend/scripts/inspect_dataset.py`)
- Isolated Python 3.12 `uv` environment (`backend/.venv/`, `backend/pyproject.toml`, `backend/uv.lock`)
- Minimal FastAPI application factory (`backend/app/main.py`) with per-app database lifespan, typed settings (`backend/app/config.py`), `GET /health` endpoint, and Pytest/Ruff configuration
- Docker Compose PostgreSQL 16 service (`compose.yaml`, bound strictly to `127.0.0.1:5433:5432` with named volume `twiggy_pgdata`)
- Async SQLAlchemy 2.x + Psycopg 3 database infrastructure (`backend/app/db.py`) and Alembic async migration configuration (`backend/alembic.ini`, `backend/migrations/`)
- Catalogue ORM models (`restaurants`, `dishes` in `backend/app/commerce/models.py`), initial Alembic migration, and idempotent catalogue seeder (`backend/scripts/seed.py`) preserving original `R001`–`R120` and `D0001`–`D3000` IDs
- Evaluation identity and bearer authentication (`users`, `profiles`, `sessions` in `backend/app/auth/`), `POST /api/eval/token` creating a fresh isolated user per call, opaque SHA-256-hashed tokens, and reusable `get_current_user` dependency

Not yet implemented:
- Email/password signup, login, logout, and profile editing
- Commerce policies, search, cart, confirmation, order simulator, and REST endpoints
- Remote MCP server (`/mcp`) and tools
- Groq agent runner and React web interface
- Evaluation harness and deployment

## Local PostgreSQL Setup (Docker)

Prerequisites:
- **Docker Desktop** (running)
- **Python 3.12** and **uv**

1. Copy `.env.example` to `.env` in the repository root and set a local `POSTGRES_PASSWORD` (leave `DATABASE_URL` blank to construct the SQLAlchemy URL safely from `POSTGRES_*` components). Never commit `.env`.
2. Start PostgreSQL 16 from the repository root (binds only to `127.0.0.1:5433`; native PostgreSQL installations on `5432` are untouched):

```powershell
docker compose config --quiet
docker compose up -d db
docker compose ps
```

3. Stop or restart without deleting persisted data (do **not** use `down -v`):

```powershell
docker compose stop db
docker compose start db
```

## Backend Development

Prerequisites:
- **Python 3.12**
- **uv**

Install locked dependencies into `backend/.venv/`:

```powershell
cd backend
uv sync --locked
```

Start the FastAPI development server:

```powershell
uv run uvicorn app.main:app --reload --port 8000
```

**Windows note (Psycopg 3 async):** Python 3.12 on Windows defaults to `ProactorEventLoop`, which Psycopg 3 async does not support. `--reload` mode in Uvicorn automatically uses `SelectorEventLoop` (via subprocess mode). If running Uvicorn on Windows **without** `--reload`, pass `--loop asyncio:SelectorEventLoop`:

```powershell
uv run uvicorn app.main:app --port 8000 --loop asyncio:SelectorEventLoop
```

Standalone async scripts and Alembic online migrations use `app.db.run_async()`, which selects `SelectorEventLoop` locally via `asyncio.Runner` on Windows without mutating global event-loop policy and leaves Linux/macOS behavior unchanged.

Health check URL: `http://127.0.0.1:8000/health`

Expected response (`HTTP 200`):

```json
{"status": "ok", "service": "twiggy-genie"}
```

## Evaluation Token Endpoint

Endpoint: `POST /api/eval/token`

Every call atomically creates a fresh evaluation user, profile (with simulated median restaurant coordinates for the requested city), and opaque session. Tokens are CSPRNG strings stored server-side only as SHA-256 digests, returned with `Cache-Control: no-store`, and expire after `EVAL_TOKEN_TTL_SECONDS` (default: `86400` seconds / 24 hours).

Sample request body (`diet`: `veg` | `jain` | `eggetarian` | `nonveg`; `budget`: integer INR, defaults to `500` when omitted):

```json
{
  "diet": "veg",
  "allergens": ["peanut"],
  "city": "Bengaluru",
  "budget": 500
}
```

PowerShell example:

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

# Pass as: Authorization: Bearer <token> (never commit or log the token)
```

Response (`HTTP 200`):

```json
{"token": "<opaque-bearer-token>"}
```

Run Alembic commands and idempotent catalogue seeding from `backend/`:

```powershell
uv run alembic heads
uv run alembic current
uv run alembic history
uv run alembic upgrade head
uv run alembic check
uv run python -m scripts.seed
```

Run unit tests (default; skips `integration` marker and requires no Docker), explicit PostgreSQL integration tests (requires running `db` on `127.0.0.1:5433`), and Ruff checks from `backend/`:

```powershell
uv run python -m pytest -q
uv run python -m pytest -m integration -q
uv run ruff check .
uv run ruff format --check .
```

## Dataset Setup

Original competition dataset files are excluded from Git until redistribution permission is confirmed. See [data/SETUP.md](data/SETUP.md) for the official download URL and placement instructions.

Do not modify the supplied dataset files; restaurant and dish identifiers (`R001`–`R120`, `D0001`–`D3000`) must be preserved.

## Running Dataset Inspection

Using Python 3.12 standard library only (read-only, runnable from any directory):

```powershell
py -3.12 backend/scripts/inspect_dataset.py
```

The script reports dataset counts, ID checks, city/cuisine/availability distributions, dietary and allergen metadata, pricing/prep/spice distributions, intent inventories, prompt-injection flags, and potential catalogue inconsistencies before exiting non-zero on critical integrity errors.
