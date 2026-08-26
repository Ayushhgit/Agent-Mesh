"""World-state aggregation tests against live Postgres and Redis."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from agentmesh.config import Settings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient
from agentmesh.main import create_app
from agentmesh.services.presence import KEY_PREFIX

pytestmark = pytest.mark.integration


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="test")


@pytest.fixture
async def db(settings: Settings) -> AsyncIterator[Database]:
    database = Database(settings.database)
    yield database
    await database.dispose()


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[RedisClient]:
    client = RedisClient(settings.redis)
    yield client
    await client.close()


@pytest.fixture(autouse=True)
async def clean_state(db: Database, redis: RedisClient) -> AsyncIterator[None]:
    async with db.session() as session:
        await session.execute(
            text(
                "TRUNCATE projects, agents, sessions, locks, lock_waiters, "
                "events, tasks, task_dependencies CASCADE"
            )
        )
    keys = [k async for k in redis.client.scan_iter(f"{KEY_PREFIX}*")]
    if keys:
        await redis.client.delete(*keys)
    yield


@pytest.fixture
def app(settings: Settings, db: Database, redis: RedisClient) -> FastAPI:
    application = create_app(settings)
    application.state.db = db
    application.state.redis = redis
    return application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def register(client: AsyncClient, name: str, project: str = "demo") -> str:
    resp = await client.post(
        "/api/v1/agents/register",
        json={"project_id": project, "name": name, "tool": "claude-code"},
    )
    return resp.json()["agent"]["id"]


async def test_world_state_reflects_everything(client: AsyncClient) -> None:
    backend = await register(client, "backend-dev")
    frontend = await register(client, "frontend-dev")

    await client.post(
        f"/api/v1/agents/{backend}/heartbeat",
        json={"status": "busy", "current_task": "auth API", "eta_seconds": 600},
    )
    lock = (
        await client.post(
            "/api/v1/locks/acquire",
            json={"agent_id": backend, "project_id": "demo", "path": "api/auth.py"},
        )
    ).json()
    await client.post(
        "/api/v1/locks/acquire",
        json={"agent_id": frontend, "project_id": "demo", "path": "api/auth.py"},
    )
    await client.post(
        "/api/v1/events",
        json={
            "agent_id": backend,
            "project_id": "demo",
            "type": "api.changed",
            "payload": {"endpoint": "POST /login"},
        },
    )

    state = (await client.get("/api/v1/projects/demo/state")).json()

    assert state["project"]["id"] == "demo"
    assert state["generated_at"] is not None

    agents = {a["name"]: a for a in state["agents"]}
    assert agents["backend-dev"]["status"] == "busy"
    assert agents["backend-dev"]["current_task"] == "auth API"
    assert agents["backend-dev"]["eta_seconds"] == 600
    assert agents["frontend-dev"]["alive"] is True

    assert state["presence"]["total"] == 2
    assert state["presence"]["counts"]["busy"] == 1
    assert state["presence"]["counts"]["online"] == 1

    assert len(state["locks"]) == 1
    assert state["locks"][0]["id"] == lock["lock"]["id"]
    assert state["locks"][0]["path"] == "api/auth.py"
    assert len(state["lock_waiters"]) == 1
    assert state["lock_waiters"][0]["agent_id"] == frontend

    types = [e["type"] for e in state["recent_events"]]
    assert types[0] == "api.changed"  # newest first
    assert "agent.joined" in types
    assert "file.locked" in types


async def test_world_state_empty_project(client: AsyncClient) -> None:
    await client.post("/api/v1/projects", json={"id": "empty", "name": "Empty"})
    state = (await client.get("/api/v1/projects/empty/state")).json()
    assert state["agents"] == []
    assert state["locks"] == []
    assert state["lock_waiters"] == []
    assert state["recent_events"] == []
    assert state["presence"]["total"] == 0


async def test_world_state_unknown_project_404(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/projects/ghost/state")).status_code == 404


async def test_recent_events_capped_at_20(client: AsyncClient) -> None:
    agent = await register(client, "spammer")
    for i in range(25):
        await client.post(
            "/api/v1/events",
            json={
                "agent_id": agent,
                "project_id": "demo",
                "type": "docs.updated",
                "payload": {"i": i},
            },
        )
    state = (await client.get("/api/v1/projects/demo/state")).json()
    assert len(state["recent_events"]) == 20
    assert state["recent_events"][0]["payload"]["i"] == 24  # newest first


async def test_project_list_includes_stats(client: AsyncClient) -> None:
    a = await register(client, "agent-a", project="alpha")
    await register(client, "agent-b", project="alpha")
    await client.post("/api/v1/projects", json={"id": "beta", "name": "Beta"})
    await client.post(
        "/api/v1/locks/acquire",
        json={"agent_id": a, "project_id": "alpha", "path": "main.py"},
    )
    # One agent goes away gracefully.
    b_resp = await client.get("/api/v1/projects/alpha/agents")
    b = next(x["id"] for x in b_resp.json() if x["name"] == "agent-b")
    await client.post(f"/api/v1/agents/{b}/disconnect")

    projects = {p["id"]: p for p in (await client.get("/api/v1/projects")).json()}
    assert projects["alpha"]["agents_total"] == 2
    assert projects["alpha"]["agents_alive"] == 1
    assert projects["alpha"]["locks_active"] == 1
    assert projects["beta"]["agents_total"] == 0
    assert projects["beta"]["locks_active"] == 0
