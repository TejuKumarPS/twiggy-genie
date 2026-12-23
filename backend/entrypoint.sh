#!/bin/sh
set -eu

echo "Running Alembic migrations..."
alembic upgrade head

if [ -f /app/data/restaurants.json ] && [ -f /app/data/dishes.json ]; then
  echo "Dataset files detected at /app/data; running idempotent catalogue seeder..."
  python -m scripts.seed --allow-docker-db
else
  echo "Notice: /app/data/restaurants.json or dishes.json not found; skipping seed."
  echo "Mount the official dataset directory (see data/SETUP.md) to seed the catalogue."
fi

echo "Starting Uvicorn on ${API_HOST:-0.0.0.0}:${API_PORT:-8000}..."
exec uvicorn app.main:app \
  --host "${API_HOST:-0.0.0.0}" \
  --port "${API_PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips="*"
