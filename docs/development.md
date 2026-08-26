# Developer guide

## Setup

```bash
docker compose up -d postgres redis
cd server
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run agentmesh                    # coordinator with auto-reload on :8400

cd ../dashboard
npm install
npm run dev                         # dashboard on :8401, proxying /api
```

`examples/demo_agents.py` simulates three agents (heartbeats, locks,
events) so every surface has live data.

## Tests

```bash
cd server
uv run pytest                       # unit tests: no infrastructure needed
uv run pytest -m integration        # needs postgres + redis (compose)
uv run ruff check .
```

Integration tests truncate the compose database — don't point them at data
you care about. They also share it with a running coordinator container;
tests are written to tolerate its background reaper.

## Layout and conventions

```
server/src/agentmesh/
  config.py        pydantic-settings (AGENTMESH_ prefix, __ nesting)
  core/            engine/redis lifecycle, logging — no domain logic
  domain/          enums + pure functions (path normalization, ...)
  db/              SQLAlchemy models + repositories (queries only)
  services/        business logic; transport-agnostic
  api/             FastAPI routers + schemas; WS gateway in api/ws.py
  mcp_server/      the per-session MCP sidecar (config, bridge, tools)
dashboard/src/     React app (lib/ api+ws, components/, views/)
```

Rules that keep the codebase coherent:

- `api` imports `services`; never the reverse. Services never import
  transport types.
- Stateful resources live on `app.state`, created by the lifespan; tests
  inject fakes by assignment or dependency override — no patching.
- Events: persist + stage in the transaction (`EventBus.publish`), fan out
  after commit (`flush_pending`). Never publish to Redis mid-transaction.
- Multi-row invariants (locks, task claims) run under per-project
  `pg_advisory_xact_lock` — take the advisory lock before reading state you
  are about to change.
- Domain errors (`NotFoundError`, `ConflictError`, `ForbiddenError`,
  `DeadlockError`) are raised in services and mapped to HTTP centrally in
  `main.py`.

## Migrations

```bash
uv run alembic revision --autogenerate -m "what changed"   # then review it
uv run alembic upgrade head
```

Import new model modules in `migrations/env.py` if they live outside
`db/models.py`. Constraint names come from the naming convention on the
declarative base — don't hand-name them.
