"""Scheduler integration tests against live Postgres and Redis."""

from __future__ import annotations

import asyncio
import uuid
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


async def register(client: AsyncClient, name: str) -> str:
    resp = await client.post(
        "/api/v1/agents/register",
        json={"project_id": "demo", "name": name, "tool": "claude-code"},
    )
    return resp.json()["agent"]["id"]


async def create_task(client: AsyncClient, title: str, **kwargs) -> dict:
    resp = await client.post(
        "/api/v1/tasks", json={"project_id": "demo", "title": title, **kwargs}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_dependency_chain_readiness(client: AsyncClient) -> None:
    """The spec scenario: migration -> backend API -> frontend login."""
    agent = await register(client, "backend-dev")

    migration = await create_task(client, "Database migration")
    backend = await create_task(
        client, "Backend login API", depends_on=[migration["id"]]
    )
    frontend = await create_task(
        client, "Frontend login", depends_on=[backend["id"]]
    )
    assert migration["blocked"] is False
    assert backend["blocked"] is True
    assert frontend["blocked"] is True

    # claim-next picks the only ready task: the migration.
    claim = (
        await client.post(
            "/api/v1/tasks/claim-next", json={"project_id": "demo", "agent_id": agent}
        )
    ).json()
    assert claim["task"]["id"] == migration["id"]

    await client.post(
        f"/api/v1/tasks/{migration['id']}/complete",
        json={"agent_id": agent, "summary": "schema ready"},
    )

    # Backend became ready (task.ready emitted), frontend still blocked.
    events = (await client.get("/api/v1/projects/demo/events?types=task.ready")).json()
    ready_ids = [e["payload"]["task_id"] for e in events["events"]]
    assert ready_ids == [backend["id"]]

    board = {t["id"]: t for t in (await client.get("/api/v1/projects/demo/tasks")).json()}
    assert board[backend["id"]]["blocked"] is False
    assert board[frontend["id"]]["blocked"] is True
    assert board[frontend["id"]]["waiting_on"] == [backend["id"]]


async def test_priority_and_fifo_ordering(client: AsyncClient) -> None:
    agent = await register(client, "worker")
    low = await create_task(client, "low", priority=-1)
    first_normal = await create_task(client, "normal-1")
    await create_task(client, "normal-2")
    urgent = await create_task(client, "urgent", priority=10)

    async def next_id() -> str:
        claim = (
            await client.post(
                "/api/v1/tasks/claim-next",
                json={"project_id": "demo", "agent_id": agent},
            )
        ).json()
        task_id = claim["task"]["id"]
        await client.post(f"/api/v1/tasks/{task_id}/complete", json={"agent_id": agent})
        return task_id

    assert await next_id() == urgent["id"]  # highest priority first
    assert await next_id() == first_normal["id"]  # FIFO within same priority
    ids = [await next_id(), await next_id()]
    assert low["id"] == ids[-1]  # lowest priority last


async def test_concurrent_claims_no_duplicates(client: AsyncClient) -> None:
    """Race: more agents than tasks — every task claimed exactly once."""
    agents = await asyncio.gather(*(register(client, f"racer-{i}") for i in range(8)))
    tasks = [await create_task(client, f"job-{i}") for i in range(4)]

    results = await asyncio.gather(
        *(
            client.post(
                "/api/v1/tasks/claim-next",
                json={"project_id": "demo", "agent_id": agent},
            )
            for agent in agents
        )
    )
    claimed = [r.json()["task"]["id"] for r in results if r.json()["task"] is not None]
    assert sorted(claimed) == sorted(t["id"] for t in tasks)  # each exactly once
    assert len(results) - len(claimed) == 4  # the rest got nothing_to_do


async def test_failed_dependency_blocks_and_retry_unblocks(client: AsyncClient) -> None:
    agent = await register(client, "worker")
    dep = await create_task(client, "flaky dependency")
    dependent = await create_task(client, "dependent", depends_on=[dep["id"]])

    await client.post(f"/api/v1/tasks/{dep['id']}/claim", json={"agent_id": agent})
    await client.post(
        f"/api/v1/tasks/{dep['id']}/fail",
        json={"agent_id": agent, "summary": "flaked"},
    )

    # Dependent still blocked; claim-next reports blocked work, not silence.
    claim = (
        await client.post(
            "/api/v1/tasks/claim-next", json={"project_id": "demo", "agent_id": agent}
        )
    ).json()
    assert claim["task"] is None
    assert claim["blocked_tasks"] == 1

    # Retry the failed task explicitly, complete it -> dependent unblocks.
    retry = await client.post(f"/api/v1/tasks/{dep['id']}/claim", json={"agent_id": agent})
    assert retry.status_code == 200
    await client.post(f"/api/v1/tasks/{dep['id']}/complete", json={"agent_id": agent})

    task = (await client.get(f"/api/v1/tasks/{dependent['id']}")).json()
    assert task["blocked"] is False


async def test_release_and_disconnect_return_tasks_to_queue(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")
    task = await create_task(client, "shared work")

    await client.post(f"/api/v1/tasks/{task['id']}/claim", json={"agent_id": a})
    released = await client.post(
        f"/api/v1/tasks/{task['id']}/release", json={"agent_id": a}
    )
    assert released.json()["status"] == "todo"
    assert released.json()["assigned_to"] is None

    # B claims it; B disconnects -> task back to todo automatically.
    await client.post(f"/api/v1/tasks/{task['id']}/claim", json={"agent_id": b})
    await client.post(f"/api/v1/agents/{b}/disconnect")
    after = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
    assert after["status"] == "todo"
    assert after["assigned_to"] is None


async def test_task_rules(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")
    task = await create_task(client, "guarded")

    # Unknown dependency
    resp = await client.post(
        "/api/v1/tasks",
        json={"project_id": "demo", "title": "x", "depends_on": [str(uuid.uuid4())]},
    )
    assert resp.status_code == 404

    # Double claim
    await client.post(f"/api/v1/tasks/{task['id']}/claim", json={"agent_id": a})
    resp = await client.post(f"/api/v1/tasks/{task['id']}/claim", json={"agent_id": b})
    assert resp.status_code == 409

    # Only assignee completes
    resp = await client.post(f"/api/v1/tasks/{task['id']}/complete", json={"agent_id": b})
    assert resp.status_code == 403

    # Claiming a blocked task directly is refused
    blocked = await create_task(client, "blocked", depends_on=[task["id"]])
    resp = await client.post(f"/api/v1/tasks/{blocked['id']}/claim", json={"agent_id": b})
    assert resp.status_code == 409

    # World state carries the task board
    state = (await client.get("/api/v1/projects/demo/state")).json()
    assert {t["id"] for t in state["tasks"]} == {task["id"], blocked["id"]}
