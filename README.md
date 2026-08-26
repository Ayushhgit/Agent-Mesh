# AgentMesh

**Coordination platform for AI coding agents.**

AI coding sessions are isolated today: one Claude Code session edits the
backend, another edits the frontend, Kiro updates docs — and none of them know
the others exist. AgentMesh is the missing coordination layer: a standalone
service (think Docker Desktop or Git, not a library inside your repo) that
gives agents shared world state, presence, file locking, live events,
dependency tracking, and shared project memory.

Your repository stays clean — it only contains:

```
.agent/
└── config.yaml
```

## Status

**v1 feature-complete.** All ten milestones shipped:

- [x] **M1** — Coordinator skeleton: FastAPI, PostgreSQL, Redis, config, Docker Compose
- [x] **M2** — Agent registry, heartbeats, presence, sessions
- [x] **M3** — Lock manager: file ownership, leases, conflict prevention
- [x] **M4** — Redis event bus + WebSocket gateway
- [x] **M5** — Shared world state + dashboard API
- [x] **M6** — React dashboard
- [x] **M7** — MCP server (coordination tools for every coding assistant)
- [x] **M8** — Task scheduler + dependency graph
- [x] **M9** — Semantic memory
- [x] **M10** — Plugin adapters (Claude Code, Kiro, Codex, Cursor, Gemini CLI, OpenHands)

Not yet built (contributions welcome): API authentication & rate limiting,
pgvector-backed semantic search, Playwright end-to-end dashboard tests.

## Quickstart

Requires Docker and [uv](https://docs.astral.sh/uv/).

```bash
# Full stack (Postgres + Redis + coordinator + dashboard)
docker compose up -d --wait
# Dashboard:   http://localhost:8401
# API + docs:  http://localhost:8400/docs

# Generate demo traffic so the dashboard has something to show
cd server && uv run python ../examples/demo_agents.py

# Local development (coordinator on the host, infra in containers)
docker compose up -d postgres redis
cd server
cp .env.example .env
uv sync
uv run agentmesh                       # http://localhost:8400/docs
uv run pytest                          # unit tests
uv run pytest -m integration           # integration tests (needs infra up)

# Dashboard development (Vite dev server with API proxy)
cd dashboard
npm install
npm run dev                            # http://localhost:8401
```

## Connecting a coding assistant

Bootstrap any repository:

```bash
cd your-project
uv --project /path/to/agentmesh/server run agentmesh-init --tool claude-code --write
```

This writes the `.agent/config.yaml` marker and the tool's MCP config. Any
MCP-capable assistant started inside the repo joins the project
automatically: it calls `register_agent` once and receives the full context
— who else is working, what's locked, recent changes, and the team's shared
knowledge. Add [examples/AGENT_RULES.md](examples/AGENT_RULES.md) to your
tool's rules file so agents coordinate without prompting. Per-tool setup
(Claude Code, Cursor, Kiro, Codex, Gemini CLI, OpenHands):
[docs/plugins.md](docs/plugins.md).

Note: Compose maps Postgres to host port **5433** to avoid clashing with a
locally installed Postgres.

## Repository layout

```
server/       Python coordinator service (FastAPI, SQLAlchemy, Redis, MCP)
dashboard/    React dashboard (from Milestone 6)
docs/         Architecture and design documentation
examples/     Example project integration (.agent/config.yaml)
```

## Documentation

- [Architecture](docs/architecture.md) — every subsystem, with diagrams and design rationale
- [Plugin guide](docs/plugins.md) — connecting each coding tool
- [Deployment](docs/deployment.md) — compose, configuration, data
- [Developer guide](docs/development.md) — setup, tests, conventions
- [Contributing](CONTRIBUTING.md)

## License

MIT
