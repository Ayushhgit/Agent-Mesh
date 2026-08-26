"""Registry integration tests against live Postgres and Redis.

    docker compose up -d postgres redis
    uv run alembic upgrade head
    uv run pytest -m integration
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from agentmesh.config import PresenceSettings, Settings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient
from agentmesh.db.models import Session
from agentmesh.main import create_app
from agentmesh.services.presence import KEY_PREFIX, PresenceStore
from agentmesh.services.reaper import PresenceReaper
from agentmesh.services.registry import RegistryService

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
    """Each test starts from empty tables and no presence keys."""
    async with db.session() as session:
        await session.execute(
            text(
                "TRUNCATE projects, agents, sessions, locks, lock_waiters, "
                "events, tasks, task_dependencies CASCADE"
            )
        )
    keys = [key async for key in redis.client.scan_iter(f"{KEY_PREFIX}*")]
    if keys:
        await redis.client.delete(*keys)
    yield


@pytest.fixture
def app(settings: Settings, db: Database, redis: RedisClient) -> FastAPI:
    # No lifespan: the test provides state, and no background reaper interferes.
    application = create_app(settings)
    application.state.db = db
    application.state.redis = redis
    return application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


REGISTER_BODY = {
    "project_id": "demo",
    "project_name": "Demo Project",
    "name": "backend-dev",
    "tool": "claude-code",
    "capabilities": ["python", "fastapi"],
}


async def test_full_agent_lifecycle(client: AsyncClient) -> None:
    # register (auto-creates the project)
    reg = (await client.post("/api/v1/agents/register", json=REGISTER_BODY)).json()
    agent_id = reg["agent"]["id"]

    project = (await client.get("/api/v1/projects/demo")).json()
    assert project["name"] == "Demo Project"

    # heartbeat with work report
    hb = await client.post(
        f"/api/v1/agents/{agent_id}/heartbeat",
        json={"status": "busy", "current_task": "auth endpoints", "eta_seconds": 900},
    )
    assert hb.status_code == 200

    # visible in project listing with live overlay
    agents = (await client.get("/api/v1/projects/demo/agents")).json()
    assert len(agents) == 1
    assert agents[0]["status"] == "busy"
    assert agents[0]["alive"] is True
    assert agents[0]["current_task"] == "auth endpoints"
    assert agents[0]["eta_seconds"] == 900

    summary = (await client.get("/api/v1/projects/demo/presence")).json()
    assert summary["counts"]["busy"] == 1
    assert summary["total"] == 1

    # graceful disconnect
    assert (await client.post(f"/api/v1/agents/{agent_id}/disconnect")).status_code == 204
    agent = (await client.get(f"/api/v1/agents/{agent_id}")).json()
    assert agent["status"] == "offline"
    assert agent["alive"] is False

    summary = (await client.get("/api/v1/projects/demo/presence")).json()
    assert summary["counts"]["offline"] == 1


async def test_disconnect_closes_session(client: AsyncClient, db: Database) -> None:
    reg = (await client.post("/api/v1/agents/register", json=REGISTER_BODY)).json()
    await client.post(f"/api/v1/agents/{reg['agent']['id']}/disconnect")

    async with db.session() as session:
        record = (await session.scalars(select(Session))).one()
        assert record.ended_at is not None
        assert record.end_reason == "disconnect"


async def test_project_endpoints(client: AsyncClient) -> None:
    created = await client.post("/api/v1/projects", json={"id": "alpha", "name": "Alpha"})
    assert created.status_code == 201
    # idempotent — same id returns the existing project unchanged
    again = await client.post("/api/v1/projects", json={"id": "alpha", "name": "Renamed"})
    assert again.json()["name"] == "Alpha"

    assert [p["id"] for p in (await client.get("/api/v1/projects")).json()] == ["alpha"]
    assert (await client.get("/api/v1/projects/missing")).status_code == 404
    assert (await client.get("/api/v1/projects/missing/agents")).status_code == 404


async def test_reaper_marks_expired_agents_offline(db: Database, redis: RedisClient) -> None:
    fast = PresenceSettings(ttl_seconds=1, heartbeat_interval_seconds=1)
    presence = PresenceStore(redis, fast)

    async with db.session() as session:
        registry = RegistryService(session, presence, fast)
        result = await registry.register(
            project_id="demo",
            project_name=None,
            name="doomed",
            tool="claude-code",
            capabilities=[],
        )
        agent_id = result.agent.id

    reaper = PresenceReaper(db, redis, fast)
    assert await reaper.sweep() == 0  # still alive

    await asyncio.sleep(1.2)  # presence key expires
    # A live coordinator sharing this database may race us for the reap;
    # what matters is that expiry got the agent reaped by someone.
    await reaper.sweep()

    async with db.session() as session:
        registry = RegistryService(session, presence, fast)
        view = await registry.get_agent(agent_id)
        assert view.effective_status == "offline"
        assert view.alive is False
        record = (await session.scalars(select(Session))).one()
        assert record.end_reason == "expired"


async def test_heartbeat_revives_reaped_agent(db: Database, redis: RedisClient) -> None:
    fast = PresenceSettings(ttl_seconds=1)
    presence = PresenceStore(redis, fast)

    async with db.session() as session:
        registry = RegistryService(session, presence, fast)
        result = await registry.register(
            project_id="demo", project_name=None, name="phoenix", tool="cursor", capabilities=[]
        )
        agent_id = result.agent.id

    await asyncio.sleep(1.2)
    await PresenceReaper(db, redis, fast).sweep()

    async with db.session() as session:
        registry = RegistryService(session, presence, fast)
        view = await registry.heartbeat(
            agent_id, status="busy", current_task="back to work", eta_seconds=None
        )
        assert view.alive is True

    async with db.session() as session:
        registry = RegistryService(session, presence, fast)
        view = await registry.get_agent(agent_id)
        assert view.effective_status == "busy"
        # revival opened a fresh session
        open_sessions = (
            await session.scalars(select(Session).where(Session.ended_at.is_(None)))
        ).all()
        assert len(open_sessions) == 1


async def test_concurrent_registrations_same_project(client: AsyncClient) -> None:
    """Racing registrations must not conflict on project auto-creation."""

    async def register(i: int):
        return await client.post(
            "/api/v1/agents/register",
            json={**REGISTER_BODY, "name": f"agent-{i}"},
        )

    responses = await asyncio.gather(*(register(i) for i in range(15)))
    assert all(r.status_code == 201 for r in responses)
    assert len({r.json()["agent"]["id"] for r in responses}) == 15

    agents = (await client.get("/api/v1/projects/demo/agents")).json()
    assert len(agents) == 15
    assert all(a["alive"] for a in agents)


async def test_concurrent_heartbeats_single_agent(client: AsyncClient) -> None:
    agent_id = (await client.post("/api/v1/agents/register", json=REGISTER_BODY)).json()[
        "agent"
    ]["id"]

    async def beat(i: int):
        return await client.post(
            f"/api/v1/agents/{agent_id}/heartbeat",
            json={"status": "busy", "current_task": f"step {i}"},
        )

    responses = await asyncio.gather(*(beat(i) for i in range(20)))
    assert all(r.status_code == 200 for r in responses)

    agent = (await client.get(f"/api/v1/agents/{agent_id}")).json()
    assert agent["alive"] is True
    assert agent["status"] == "busy"


async def test_unknown_agent_routes_are_404(client: AsyncClient) -> None:
    missing = uuid.uuid4()
    assert (await client.get(f"/api/v1/agents/{missing}")).status_code == 404
    assert (await client.post(f"/api/v1/agents/{missing}/disconnect")).status_code == 404
