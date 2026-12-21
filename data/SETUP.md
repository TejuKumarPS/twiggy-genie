# Dataset Setup

The original competition dataset files are excluded from Git via `.gitignore` until redistribution permission is confirmed.

## Official Download

Download the supplied archive:

- `twiggy_genie_v1.zip`: https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip

## Placement

Extract the archive contents directly into the repository's `data/` directory without modifying any files:

- `data/restaurants.json`
- `data/dishes.json`
- `data/intents.json`
- `data/restaurants.csv` (optional parity check)
- `data/dishes.csv` (optional parity check)
- `data/README.md` (supplied dataset contract reference)

Original dataset identifiers (`R001`–`R120`, `D0001`–`D3000`) and file contents must remain unchanged.

## Verification & Seeding

1. Inspect the dataset read-only from any directory:

```powershell
py -3.12 backend/scripts/inspect_dataset.py
```

2. After starting Docker PostgreSQL 16 and running `uv run alembic upgrade head`, seed the database idempotently from `backend/`:

```powershell
uv run python -m scripts.seed
```
