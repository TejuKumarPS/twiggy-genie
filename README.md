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

**Milestone 0 — Backend Foundation (T02A completed).**

Implemented so far:
- Repository `.gitignore` and placeholder `.env.example`
- Read-only dataset inspection script (`backend/scripts/inspect_dataset.py`)
- Isolated Python 3.12 `uv` environment (`backend/.venv/`, `backend/pyproject.toml`, `backend/uv.lock`)
- Minimal FastAPI application factory (`backend/app/main.py`), typed settings (`backend/app/config.py`), `GET /health` endpoint, and Pytest/Ruff configuration

Not yet implemented:
- Docker PostgreSQL database, SQLAlchemy models, migrations, and seeding
- Authentication and `POST /api/eval/token`
- Commerce policies, cart, confirmation, order simulator, and REST endpoints
- Remote MCP server (`/mcp`) and tools
- Groq agent runner and React web interface
- Evaluation harness and deployment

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

Health check URL: `http://127.0.0.1:8000/health`

Expected response (`HTTP 200`):

```json
{"status": "ok", "service": "twiggy-genie"}
```

Run tests and code quality checks from `backend/`:

```powershell
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

## Dataset Setup

Original competition dataset files are excluded from Git until redistribution permission is confirmed. Place the supplied files under `data/`:

- `data/restaurants.json` (and optional `data/restaurants.csv`)
- `data/dishes.json` (and optional `data/dishes.csv`)
- `data/intents.json`

Do not modify the supplied dataset files; restaurant and dish identifiers (`R001`–`R120`, `D0001`–`D3000`) must be preserved.

## Running Dataset Inspection

Using Python 3.12 standard library only (read-only, runnable from any directory):

```powershell
py -3.12 backend/scripts/inspect_dataset.py
```

The script reports dataset counts, ID checks, city/cuisine/availability distributions, dietary and allergen metadata, pricing/prep/spice distributions, intent inventories, prompt-injection flags, and potential catalogue inconsistencies before exiting non-zero on critical integrity errors.
