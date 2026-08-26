# AgentMesh Coordinator (server)

FastAPI service providing the coordination layer: agent registry, lock manager,
event bus, scheduler, semantic memory, MCP server, and WebSocket gateway.

See the [repository README](../README.md) for the project overview and
[docs/architecture.md](../docs/architecture.md) for design details.

## Development

```bash
uv sync                          # install dependencies
docker compose up -d postgres redis   # from repo root: backing services
uv run agentmesh                 # run the coordinator with auto-reload
uv run pytest                    # unit tests (no infrastructure needed)
uv run pytest -m integration     # integration tests (needs postgres + redis)
uv run ruff check .              # lint
uv run alembic upgrade head      # apply migrations
```

Configuration is environment-driven — copy `.env.example` to `.env` and adjust.
