# --- build stage: resolve and install dependencies with uv ---
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

COPY src ./src
COPY README.md alembic.ini ./
COPY migrations ./migrations
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# --- runtime stage: slim image, non-root user ---
FROM python:3.12-slim-bookworm

RUN groupadd -r agentmesh && useradd -r -g agentmesh agentmesh

WORKDIR /app
COPY --from=builder --chown=agentmesh:agentmesh /app /app
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

ENV PATH="/app/.venv/bin:$PATH" \
    AGENTMESH_SERVER__HOST=0.0.0.0 \
    AGENTMESH_ENVIRONMENT=production \
    AGENTMESH_LOG_JSON=true

USER agentmesh
EXPOSE 8400

CMD ["docker-entrypoint.sh"]
