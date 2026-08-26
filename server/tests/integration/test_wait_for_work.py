"""wait_for_work long-poll: the worker-loop primitive."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime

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
                "events, tasks, task_dependencies, knowledge CASCADE"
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


async def register(client: AsyncClient, name: str) -> str:
    resp = await client.post(
        "/api/v1/agents/register",
        json={"project_id": "demo", "name": name, "tool": "claude-code"},
    )
    return resp.json()["agent"]["id"]


async def test_returns_immediately_when_task_already_claimable(client: AsyncClient) -> None:
    worker = await register(client, "worker")
    await client.post("/api/v1/tasks", json={"project_id": "demo", "title": "ready work"})

    resp = await client.get(f"/api/v1/agents/{worker}/wait-for-work?timeout_seconds=5")
    body = resp.json()
    assert body["status"] == "task_available"
    assert body["tasks"][0]["title"] == "ready work"


async def test_wakes_when_task_created_during_wait(client: AsyncClient) -> None:
    worker = await register(client, "worker")
    requester = await register(client, "requester")

    async def request_api_soon() -> None:
        await asyncio.sleep(0.5)
        await client.post(
            "/api/v1/tasks",
            json={
                "project_id": "demo",
                "title": "API request: GET /stats",
                "created_by": requester,
            },
        )

    waiter = asyncio.create_task(
        client.get(f"/api/v1/agents/{worker}/wait-for-work?timeout_seconds=15")
    )
    await request_api_soon()
    body = (await waiter).json()
    assert body["status"] == "task_available"
    assert body["tasks"][0]["title"] == "API request: GET /stats"


async def test_wakes_on_broadcast_but_not_own(client: AsyncClient) -> None:
    worker = await register(client, "worker")
    talker = await register(client, "talker")

    async def broadcast_soon() -> None:
        await asyncio.sleep(0.4)
        # Worker's own broadcast must NOT wake it...
        await client.post(
            "/api/v1/events",
            json={
                "agent_id": worker,
                "project_id": "demo",
                "type": "message.broadcast",
                "payload": {"message": "self echo"},
            },
        )
        await asyncio.sleep(0.3)
        # ...another agent's must.
        await client.post(
            "/api/v1/events",
            json={
                "agent_id": talker,
                "project_id": "demo",
                "type": "message.broadcast",
                "payload": {"message": "need /stats API"},
            },
        )

    waiter = asyncio.create_task(
        client.get(f"/api/v1/agents/{worker}/wait-for-work?timeout_seconds=15")
    )
    await broadcast_soon()
    body = (await waiter).json()
    assert body["status"] == "message"
    assert body["event"]["payload"]["message"] == "need /stats API"
    assert body["event"]["agent_id"] == talker


async def test_since_cursor_delivers_missed_broadcast(client: AsyncClient) -> None:
    worker = await register(client, "worker")
    talker = await register(client, "talker")
    cursor = datetime.now(UTC).isoformat()

    # Broadcast lands while the worker is off doing something else.
    await client.post(
        "/api/v1/events",
        json={
            "agent_id": talker,
            "project_id": "demo",
            "type": "message.broadcast",
            "payload": {"message": "missed me?"},
        },
    )

    resp = await client.get(
        f"/api/v1/agents/{worker}/wait-for-work",
        params={"timeout_seconds": 3, "since": cursor},
    )
    body = resp.json()
    assert body["status"] == "message"
    assert body["event"]["payload"]["message"] == "missed me?"


async def test_timeout_when_nothing_happens(client: AsyncClient) -> None:
    worker = await register(client, "worker")
    resp = await client.get(f"/api/v1/agents/{worker}/wait-for-work?timeout_seconds=1")
    assert resp.json() == {"status": "timeout", "tasks": [], "event": None}


async def test_blocked_tasks_do_not_wake_the_worker(client: AsyncClient) -> None:
    worker = await register(client, "worker")
    dep = (
        await client.post("/api/v1/tasks", json={"project_id": "demo", "title": "dep"})
    ).json()
    # Claim the dep so it is not claimable, then add a blocked dependent.
    await client.post(f"/api/v1/tasks/{dep['id']}/claim", json={"agent_id": worker})
    await client.post(
        "/api/v1/tasks",
        json={"project_id": "demo", "title": "blocked", "depends_on": [dep["id"]]},
    )

    resp = await client.get(f"/api/v1/agents/{worker}/wait-for-work?timeout_seconds=1")
    assert resp.json()["status"] == "timeout"
