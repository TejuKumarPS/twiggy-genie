# Production Deployment Guide (AWS EC2 + Docker Compose + Caddy)

Twiggy Genie deploys as a four-service Docker Compose stack (`db`, `backend`, `frontend`, `caddy`) behind Caddy's automatic HTTPS reverse proxy.

## Architecture Summary

| Service | Image / Build | Internal Port | Public Ports | Role |
| --- | --- | --- | --- | --- |
| `db` | `postgres:16` | `5432` | None (internal only) | Persistent relational store (`twiggy_pgdata_prod` volume) |
| `backend` | `./backend/Dockerfile` | `8000` | None (internal only) | FastAPI REST API, `/mcp` Streamable HTTP server, Groq agent; runs Alembic migrations & idempotent seeder on startup |
| `frontend` | `./frontend/Dockerfile` | `80` | None (internal only) | Multi-stage Vite static bundle served via Nginx |
| `caddy` | `caddy:2-alpine` | `80`, `443` | `80:80`, `443:443` | TLS termination, `/mcp` unbuffered proxy, `/api/*` routing, static UI proxy |

## 1. Provision an EC2 Instance

1. Launch an **Ubuntu 24.04 LTS** EC2 instance (recommended minimum: `t3.small`, 2 vCPU, 2 GiB RAM, 20 GiB gp3 volume).
2. Configure the **Security Group** inbound rules:
   - `TCP 22` — SSH restricted to your IP.
   - `TCP 80` — HTTP (`0.0.0.0/0`, required for Let's Encrypt ACME HTTP-01 challenge and redirect).
   - `TCP 443` — HTTPS (`0.0.0.0/0`, public web UI, REST API, and `/mcp`).
   - Do **not** open ports `5432`, `5434`, or `8000` publicly.
3. Attach an Elastic IP and point your DNS `A` record (e.g. `twiggy.example.com`) to it before enabling HTTPS.

## 2. Install Docker Engine and Compose Plugin

SSH into the instance and run:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker
docker --version
docker compose version
```

## 3. Clone Repository and Place Dataset

```bash
git clone <YOUR_PUBLIC_REPO_URL> twiggy-genie
cd twiggy-genie
```

Download and extract the official competition dataset into `./data/` (excluded from Git; see [../data/SETUP.md](../data/SETUP.md)):

```bash
mkdir -p data
curl -fsSL "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip" -o /tmp/twiggy_genie_v1.zip
sudo apt-get install -y unzip
unzip -o /tmp/twiggy_genie_v1.zip -d data
rm /tmp/twiggy_genie_v1.zip
ls -la data/restaurants.json data/dishes.json
```

`docker-compose.prod.yml` mounts `./data:/app/data:ro` into the backend container so the entrypoint runs `python -m scripts.seed --allow-docker-db` idempotently without baking restricted dataset files into the Docker image.

## 4. Configure Production `.env`

```bash
cp .env.example .env
nano .env
```

Set the required production values (never commit `.env`):

```dotenv
APP_ENV=production
POSTGRES_DB=twiggy_genie
POSTGRES_USER=twiggy
POSTGRES_PASSWORD=<STRONG_RANDOM_PASSWORD>

# Groq AI provider
GROQ_API_KEY=<YOUR_GROQ_API_KEY>
GROQ_MODEL=openai/gpt-oss-20b

# Public domain for Caddy automatic HTTPS (use :80 only for plain-HTTP IP testing)
DOMAIN=twiggy.example.com

# IMPORTANT: keep loopback + backend entries alongside your public domain/IP
# so Genie's in-process /mcp client continues to pass DNS rebinding protection.
MCP_ALLOWED_HOSTS=127.0.0.1:*,localhost:*,[::1]:*,backend:*,twiggy.example.com
MCP_ALLOWED_ORIGINS=http://127.0.0.1:*,http://localhost:*,http://[::1]:*,https://twiggy.example.com

AGENT_MAX_MODEL_ROUNDS=8
AGENT_MAX_TOOL_CALLS_PER_TURN=8
```

Generate a strong Postgres password cleanly:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

If testing by **public IP over plain HTTP** before pointing a domain:

```dotenv
DOMAIN=:80
MCP_ALLOWED_HOSTS=127.0.0.1:*,localhost:*,[::1]:*,backend:*,<EC2_PUBLIC_IP>
MCP_ALLOWED_ORIGINS=http://127.0.0.1:*,http://localhost:*,http://[::1]:*,http://<EC2_PUBLIC_IP>
```

## 5. Build and Launch

```bash
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps
```

Follow backend startup logs to verify Alembic migrations and idempotent seeding:

```bash
docker compose -f docker-compose.prod.yml logs -f backend
```

Expected startup sequence:
1. `Running Alembic migrations...` (`alembic upgrade head`)
2. `Dataset files detected at /app/data; running idempotent catalogue seeder...` (`120` restaurants, `3000` dishes verified)
3. `Starting Uvicorn on 0.0.0.0:8000...`

## 6. Post-Deploy Verification

```bash
# 1. Public health check
curl -i https://twiggy.example.com/health

# 2. Verify /mcp is reachable at exact /mcp and rejects unauthenticated requests with 401
curl -i -X POST https://twiggy.example.com/mcp \
  -H "Content-Type: application/json" \
  -d '{}'

# 3. Mint a fresh evaluation bearer token
curl -sS -X POST https://twiggy.example.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'

# 4. Inspect frontend HTML
curl -I https://twiggy.example.com/
```

Expected:
- `/health` returns `HTTP 200` `{"status":"ok","service":"twiggy-genie"}`.
- Unauthenticated `POST /mcp` returns `HTTP 401` with `WWW-Authenticate: Bearer`.
- `POST /api/eval/token` returns `HTTP 200` `{"token":"..."}` with `Cache-Control: no-store`.

## 7. Operations & Backups

```bash
# Pull updates and rebuild cleanly without losing Postgres or Caddy TLS volumes
git pull
docker compose -f docker-compose.prod.yml up -d --build

# Logical database backup
docker compose -f docker-compose.prod.yml exec -T db \
  pg_dump -U twiggy twiggy_genie > "backup_$(date +%Y%m%d).sql"

# Stop stack safely (NEVER run `down -v` on production)
docker compose -f docker-compose.prod.yml stop
```

## Troubleshooting

- **`421 Misdirected Request` or `Invalid Host header` on `/mcp`:** Confirm `MCP_ALLOWED_HOSTS` includes the exact external domain (or IP) **plus** `127.0.0.1:*,localhost:*,[::1]:*,backend:*`.
- **Caddy certificate issuance fails:** Verify DNS `A` record points to the EC2 IP, ports `80` and `443` are open in the Security Group, and inspect `docker compose -f docker-compose.prod.yml logs caddy`.
- **Backend skips seeding:** Confirm `./data/restaurants.json` and `./data/dishes.json` exist on the host and are readable by the container (`chmod a+r data/*.json`).
- **Groq `503` on `/api/chat`:** Confirm both `GROQ_API_KEY` and `GROQ_MODEL` are set in `.env` and restart backend (`docker compose -f docker-compose.prod.yml up -d backend`).
