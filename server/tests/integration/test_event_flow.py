"""Event bus integration: history, fan-out, and the WebSocket gateway.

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
from sqlalchemy import text
from starlette.testclient import TestClient

from agentmesh.config import Settings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient
from agentmesh.main import create_app
from agentmesh.services.events import EventStream
from agentmesh.services.presence import KEY_PREFIX

pytestmark = pytest.mark.integration

TABLES = "projects, agents, sessions, locks, lock_waiters, events, tasks, task_dependencies"


async def _truncate_all() -> None:
    settings = Settings(environment="test")
    db = Database(settings.database)
    redis = RedisClient(settings.redis)
    try:
        async with db.session() as session:
            await session.execute(text(f"TRUNCATE {TABLES} CASCADE"))
        keys = [k async for k in redis.client.scan_iter(f"{KEY_PREFIX}*")]
        if keys:
            await redis.client.delete(*keys)
    finally:
        await db.dispose()
        await redis.close()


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
async def clean_state() -> AsyncIterator[None]:
    await _truncate_all()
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


async def register(client: AsyncClient, name: str = "backend-dev") -> str:
    resp = await client.post(
        "/api/v1/agents/register",
        json={"project_id": "demo", "name": name, "tool": "claude-code"},
    )
    return resp.json()["agent"]["id"]


async def collect_events(
    stream_iter: AsyncIterator[dict], count: int, max_wait: float = 5.0
) -> list[dict]:
    async def take() -> list[dict]:
        result = []
        async for event in stream_iter:
            result.append(event)
            if len(result) >= count:
                break
        return result

    return await asyncio.wait_for(take(), max_wait)


async def test_lifecycle_events_persisted_and_fanned_out(
    client: AsyncClient, redis: RedisClient
) -> None:
    stream = EventStream(redis)
    # Project must exist before subscribing has anything to see; create via
    # a first registration, then subscribe and act.
    agent_a = await register(client, "agent-a")

    async with stream.subscribe("demo") as events:
        agent_b = await register(client, "agent-b")
        lock = (
            await client.post(
                "/api/v1/locks/acquire",
                json={"agent_id": agent_b, "project_id": "demo", "path": "api/routes.py"},
            )
        ).json()
        await client.post(
            f"/api/v1/locks/{lock['lock']['id']}/release", json={"agent_id": agent_b}
        )

        received = await collect_events(events, 3)

    types = [e["type"] for e in received]
    assert types == ["agent.joined", "file.locked", "file.unlocked"]
    assert received[1]["payload"]["path"] == "api/routes.py"
    assert received[0]["agent_id"] == agent_b

    # Same events are durable history, newest first.
    history = (await client.get("/api/v1/projects/demo/events")).json()
    history_types = [e["type"] for e in history["events"]]
    assert history_types == [
        "file.unlocked",
        "file.locked",
        "agent.joined",
        "agent.joined",
    ]
    assert agent_a is not None


async def test_agent_publishes_domain_event(client: AsyncClient, redis: RedisClient) -> None:
    agent = await register(client)

    stream = EventStream(redis)
    async with stream.subscribe("demo") as events:
        resp = await client.post(
            "/api/v1/events",
            json={
                "agent_id": agent,
                "project_id": "demo",
                "type": "api.changed",
                "payload": {"endpoint": "POST /login", "action": "regenerate client"},
            },
        )
        assert resp.status_code == 201
        received = await collect_events(events, 1)

    assert received[0]["type"] == "api.changed"
    assert received[0]["payload"]["endpoint"] == "POST /login"


async def test_event_publishing_rules(client: AsyncClient) -> None:
    agent = await register(client)

    # Lifecycle types are coordinator-only.
    resp = await client.post(
        "/api/v1/events",
        json={"agent_id": agent, "project_id": "demo", "type": "file.locked"},
    )
    assert resp.status_code == 422

    # Agent must belong to the project it publishes into.
    await client.post("/api/v1/projects", json={"id": "other", "name": "Other"})
    resp = await client.post(
        "/api/v1/events",
        json={"agent_id": agent, "project_id": "other", "type": "tests.passed"},
    )
    assert resp.status_code == 403

    resp = await client.post(
        "/api/v1/events",
        json={"agent_id": str(uuid.uuid4()), "project_id": "demo", "type": "tests.passed"},
    )
    assert resp.status_code == 404


async def test_event_timeline_pagination_and_filtering(client: AsyncClient) -> None:
    agent = await register(client)
    for i in range(5):
        await client.post(
            "/api/v1/events",
            json={
                "agent_id": agent,
                "project_id": "demo",
                "type": "docs.updated" if i % 2 else "tests.passed",
                "payload": {"i": i},
            },
        )

    page = (await client.get("/api/v1/projects/demo/events?limit=3")).json()
    assert len(page["events"]) == 3
    assert page["next_before"] is not None

    rest = (
        await client.get(f"/api/v1/projects/demo/events?before={page['next_before']}")
    ).json()
    ids = {e["id"] for e in page["events"]} | {e["id"] for e in rest["events"]}
    assert len(ids) == 6  # 5 published + agent.joined, no overlap

    filtered = (
        await client.get("/api/v1/projects/demo/events?types=docs.updated")
    ).json()
    assert {e["type"] for e in filtered["events"]} == {"docs.updated"}


def test_websocket_gateway_streams_live_events() -> None:
    """Full-stack WS test: real lifespan, real Postgres and Redis."""
    asyncio.run(_truncate_all())
    app = create_app(Settings(environment="test"))

    with TestClient(app) as tc:  # runs lifespan: db, redis, background tasks
        tc.post("/api/v1/projects", json={"id": "demo", "name": "Demo"})

        with tc.websocket_connect("/api/v1/ws/projects/demo") as ws:
            hello = ws.receive_json()
            assert hello == {"type": "stream.connected", "project_id": "demo"}

            reg = tc.post(
                "/api/v1/agents/register",
                json={"project_id": "demo", "name": "ws-agent", "tool": "cursor"},
            )
            assert reg.status_code == 201

            frame = ws.receive_json()
            assert frame["type"] == "agent.joined"
            assert frame["payload"] == {"name": "ws-agent", "tool": "cursor"}
            assert frame["agent_id"] == reg.json()["agent"]["id"]


def test_websocket_unknown_project_closed_with_code() -> None:
    asyncio.run(_truncate_all())
    app = create_app(Settings(environment="test"))

    with TestClient(app) as tc, tc.websocket_connect("/api/v1/ws/projects/ghost") as ws:
        from starlette.websockets import WebSocketDisconnect

        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 4004


async def test_concurrent_subscribers_all_receive(
    client: AsyncClient, redis: RedisClient
) -> None:
    agent = await register(client)
    stream = EventStream(redis)

    async def subscribe_and_collect() -> list[dict]:
        async with stream.subscribe("demo") as events:
            ready.set()
            return await collect_events(events, 1)

    ready = asyncio.Event()
    tasks = [asyncio.create_task(subscribe_and_collect()) for _ in range(5)]
    # Crude but sufficient: give all subscribers a moment to attach.
    await asyncio.sleep(0.3)

    await client.post(
        "/api/v1/events",
        json={"agent_id": agent, "project_id": "demo", "type": "tests.passed"},
    )
    results = await asyncio.gather(*tasks)
    assert all(r[0]["type"] == "tests.passed" for r in results)
