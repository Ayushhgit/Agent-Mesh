from __future__ import annotations

from fastapi import FastAPI
from httpx import AsyncClient

from agentmesh import __version__


async def test_liveness(client: AsyncClient) -> None:
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__


async def test_readiness_all_up(client: AsyncClient) -> None:
    resp = await client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready", "database": "ok", "redis": "ok"}


async def test_readiness_database_down(app: FastAPI, client: AsyncClient) -> None:
    app.state.db.healthy = False
    resp = await client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json() == {"status": "degraded", "database": "down", "redis": "ok"}


async def test_readiness_redis_down(app: FastAPI, client: AsyncClient) -> None:
    app.state.redis.healthy = False
    resp = await client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["redis"] == "down"


async def test_openapi_available_outside_production(client: AsyncClient) -> None:
    resp = await client.get("/docs")
    assert resp.status_code == 200
