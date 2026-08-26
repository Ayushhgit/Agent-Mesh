# Deployment guide

## Docker Compose (recommended)

```bash
docker compose up -d --wait
```

| Service | Port | Notes |
|---|---|---|
| coordinator | 8400 | FastAPI; runs `alembic upgrade head` on boot |
| dashboard | 8401 | nginx serving the React build, proxies `/api` (HTTP + WS) |
| postgres | 5433 (host) | 5433 avoids clashing with local Postgres installs |
| redis | 6379 | AOF persistence enabled |

Health: `GET :8400/healthz` (liveness), `GET :8400/readyz` (dependencies;
503 while degraded). The coordinator starts even when Postgres/Redis are
down and recovers when they return — start order never matters.

## Configuration

Everything is environment-driven with the `AGENTMESH_` prefix and `__`
nesting (see `server/.env.example`). Common overrides:

```
AGENTMESH_ENVIRONMENT=production      # disables /docs, JSON logs via LOG_JSON
AGENTMESH_DATABASE__HOST / __PASSWORD / ...
AGENTMESH_REDIS__HOST / __PASSWORD / ...
AGENTMESH_SERVER__CORS_ORIGINS=["https://mesh.example.com"]
AGENTMESH_PRESENCE__TTL_SECONDS=30
AGENTMESH_LOCK__DEFAULT_LEASE_SECONDS=300
```

Change the Postgres password in `docker-compose.yml` **and**
`AGENTMESH_DATABASE__PASSWORD` for any deployment reachable by others.
Authentication/API keys for the coordinator API are on the roadmap (see
README); today the coordinator is intended for localhost or a trusted
network.

## Data

Postgres is the system of record (volume `postgres-data`); Redis holds only
ephemeral presence/fan-out state and can be wiped safely. Back up with
`pg_dump agentmesh`. Migrations are applied automatically by the coordinator
container; run them manually with `uv run alembic upgrade head`.

## Running without Docker

```bash
cd server
cp .env.example .env       # point at your Postgres/Redis
uv sync
uv run alembic upgrade head
uv run agentmesh
```

Serve `dashboard/dist` (from `npm run build`) with any static server that
proxies `/api` to the coordinator — see `dashboard/nginx.conf`.
