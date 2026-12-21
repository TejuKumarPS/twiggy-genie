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

**Milestone 0 — Repository & Dataset Preparation (T01 in progress/scaffolded).**

Implemented so far:
- Repository `.gitignore` and placeholder `.env.example`
- Read-only dataset inspection script (`backend/scripts/inspect_dataset.py`)

Not yet implemented:
- FastAPI backend, Python virtual environment, and dependencies
- Docker PostgreSQL database, SQLAlchemy models, migrations, and seeding
- Authentication and `POST /api/eval/token`
- Commerce policies, cart, confirmation, order simulator, and REST endpoints
- Remote MCP server (`/mcp`) and tools
- Groq agent runner and React web interface
- Evaluation harness and deployment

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
