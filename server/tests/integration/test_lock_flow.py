"""Lock manager integration tests against live Postgres and Redis.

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

from agentmesh.config import LockSettings, Settings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient
from agentmesh.main import create_app
from agentmesh.services.lock_sweeper import LockSweeper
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
    keys = [key async for key in redis.client.scan_iter(f"{KEY_PREFIX}*")]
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
    assert resp.status_code == 201
    return resp.json()["agent"]["id"]


async def acquire(client: AsyncClient, agent_id: str, path: str, **kwargs) -> dict:
    resp = await client.post(
        "/api/v1/locks/acquire",
        json={"agent_id": agent_id, "project_id": "demo", "path": path, **kwargs},
    )
    body = resp.json()
    body["_status_code"] = resp.status_code
    return body


async def test_exclusive_blocks_and_fifo_promotion(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")
    c = await register(client, "agent-c")

    first = await acquire(client, a, "backend/auth.py")
    assert first["_status_code"] == 201 and first["status"] == "granted"

    second = await acquire(client, b, "backend/auth.py")
    assert second["_status_code"] == 202 and second["status"] == "queued"
    assert second["position"] == 1

    third = await acquire(client, c, "backend/auth.py")
    assert third["position"] == 2

    # A releases -> B (head of queue) gets it, C moves up.
    release = await client.post(
        f"/api/v1/locks/{first['lock']['id']}/release", json={"agent_id": a}
    )
    assert release.status_code == 204

    waiter_b = (await client.get(f"/api/v1/locks/waiters/{second['waiter_id']}")).json()
    assert waiter_b["status"] == "granted"
    assert waiter_b["lock"]["agent_id"] == b

    waiter_c = (await client.get(f"/api/v1/locks/waiters/{third['waiter_id']}")).json()
    assert waiter_c["status"] == "waiting" and waiter_c["position"] == 1


async def test_shared_locks_coexist_exclusive_waits(client: AsyncClient) -> None:
    r1 = await register(client, "reader-1")
    r2 = await register(client, "reader-2")
    w = await register(client, "writer")

    s1 = await acquire(client, r1, "docs/api.md", mode="shared")
    s2 = await acquire(client, r2, "docs/api.md", mode="shared")
    assert s1["status"] == "granted" and s2["status"] == "granted"

    blocked = await acquire(client, w, "docs/api.md", mode="exclusive")
    assert blocked["status"] == "queued"

    # Both readers release -> writer promoted.
    await client.post(f"/api/v1/locks/{s1['lock']['id']}/release", json={"agent_id": r1})
    await client.post(f"/api/v1/locks/{s2['lock']['id']}/release", json={"agent_id": r2})

    waiter = (await client.get(f"/api/v1/locks/waiters/{blocked['waiter_id']}")).json()
    assert waiter["status"] == "granted"
    assert waiter["lock"]["mode"] == "exclusive"


async def test_release_promotes_run_of_shared_waiters(client: AsyncClient) -> None:
    w = await register(client, "writer")
    r1 = await register(client, "reader-1")
    r2 = await register(client, "reader-2")

    excl = await acquire(client, w, "src/core.py")
    q1 = await acquire(client, r1, "src/core.py", mode="shared")
    q2 = await acquire(client, r2, "src/core.py", mode="shared")

    await client.post(f"/api/v1/locks/{excl['lock']['id']}/release", json={"agent_id": w})

    # Both shared waiters granted together.
    for waiter_id in (q1["waiter_id"], q2["waiter_id"]):
        waiter = (await client.get(f"/api/v1/locks/waiters/{waiter_id}")).json()
        assert waiter["status"] == "granted"


async def test_no_wait_conflict_and_no_barging(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")
    c = await register(client, "agent-c")

    await acquire(client, a, "f.py", mode="shared")
    conflict = await acquire(client, b, "f.py", mode="exclusive", wait=False)
    assert conflict["_status_code"] == 409

    # b queues; c's shared request must NOT barge past the queued exclusive.
    await acquire(client, b, "f.py", mode="exclusive")
    queued_shared = await acquire(client, c, "f.py", mode="shared")
    assert queued_shared["status"] == "queued"
    assert queued_shared["position"] == 2


async def test_reentrant_acquire_and_upgrade(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")

    first = await acquire(client, a, "x.py", mode="shared")
    again = await acquire(client, a, "x.py", mode="shared")
    assert again["status"] == "granted"
    assert again["lock"]["id"] == first["lock"]["id"]  # same grant, renewed

    # Sole holder upgrades in place.
    upgraded = await acquire(client, a, "x.py", mode="exclusive")
    assert upgraded["lock"]["id"] == first["lock"]["id"]
    assert upgraded["lock"]["mode"] == "exclusive"

    # Upgrade with co-holders is refused.
    await client.post(f"/api/v1/locks/{first['lock']['id']}/release", json={"agent_id": a})
    s1 = await acquire(client, a, "y.py", mode="shared")
    await acquire(client, b, "y.py", mode="shared")
    refused = await acquire(client, a, "y.py", mode="exclusive")
    assert refused["_status_code"] == 409
    assert s1["status"] == "granted"


async def test_deadlock_detected_and_rejected(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")

    await acquire(client, a, "one.py")
    await acquire(client, b, "two.py")

    # B queues on A's file: allowed.
    queued = await acquire(client, b, "one.py")
    assert queued["status"] == "queued"

    # A queuing on B's file would close the cycle: rejected.
    deadlock = await acquire(client, a, "two.py")
    assert deadlock["_status_code"] == 409
    assert "deadlock" in deadlock["detail"].lower()


async def test_lease_expiry_sweep_promotes_waiter(
    db: Database, redis: RedisClient, client: AsyncClient
) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")

    granted = await acquire(client, a, "hot.py", lease_seconds=1)
    assert granted["status"] == "granted"
    queued = await acquire(client, b, "hot.py")

    await asyncio.sleep(1.2)
    sweeper = LockSweeper(db, redis, LockSettings())
    assert await sweeper.sweep() == 1

    waiter = (await client.get(f"/api/v1/locks/waiters/{queued['waiter_id']}")).json()
    assert waiter["status"] == "granted"
    assert waiter["lock"]["agent_id"] == b


async def test_renew_extends_lease(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    granted = await acquire(client, a, "slow.py", lease_seconds=5)
    old_expiry = granted["lock"]["expires_at"]

    renewed = await client.post(
        f"/api/v1/locks/{granted['lock']['id']}/renew",
        json={"agent_id": a, "lease_seconds": 600},
    )
    assert renewed.status_code == 200
    assert renewed.json()["expires_at"] > old_expiry

    # Non-holder cannot renew or release.
    b = await register(client, "agent-b")
    assert (
        await client.post(
            f"/api/v1/locks/{granted['lock']['id']}/renew", json={"agent_id": b}
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/v1/locks/{granted['lock']['id']}/release", json={"agent_id": b}
        )
    ).status_code == 403


async def test_disconnect_releases_locks_and_promotes(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")

    await acquire(client, a, "m1.py")
    await acquire(client, a, "m2.py")
    queued = await acquire(client, b, "m1.py")

    await client.post(f"/api/v1/agents/{a}/disconnect")

    waiter = (await client.get(f"/api/v1/locks/waiters/{queued['waiter_id']}")).json()
    assert waiter["status"] == "granted"

    listing = (await client.get("/api/v1/projects/demo/locks")).json()
    assert {lk["agent_id"] for lk in listing["locks"]} == {b}


async def test_cancel_wait_unblocks_queue(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")
    c = await register(client, "agent-c")

    await acquire(client, a, "z.py", mode="shared")
    qb = await acquire(client, b, "z.py", mode="exclusive")
    qc = await acquire(client, c, "z.py", mode="shared")

    # B abandons its exclusive wait -> C's shared request becomes grantable.
    resp = await client.request(
        "DELETE", f"/api/v1/locks/waiters/{qb['waiter_id']}", params={"agent_id": b}
    )
    assert resp.status_code == 204

    waiter_c = (await client.get(f"/api/v1/locks/waiters/{qc['waiter_id']}")).json()
    assert waiter_c["status"] == "granted"


async def test_long_poll_returns_after_release(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")

    granted = await acquire(client, a, "poll.py")
    queued = await acquire(client, b, "poll.py")

    async def release_soon() -> None:
        await asyncio.sleep(0.7)
        await client.post(
            f"/api/v1/locks/{granted['lock']['id']}/release", json={"agent_id": a}
        )

    poll_task = asyncio.create_task(
        client.get(
            f"/api/v1/locks/waiters/{queued['waiter_id']}",
            params={"timeout_seconds": 10},
        )
    )
    await release_soon()
    waiter = (await poll_task).json()
    assert waiter["status"] == "granted"


async def test_concurrent_exclusive_race_single_winner(client: AsyncClient) -> None:
    """N agents race for the same exclusive lock: exactly one wins."""
    agents = await asyncio.gather(*(register(client, f"racer-{i}") for i in range(10)))

    results = await asyncio.gather(
        *(acquire(client, agent, "contested.py", wait=False) for agent in agents),
        return_exceptions=False,
    )
    granted = [r for r in results if r["_status_code"] == 201]
    conflicts = [r for r in results if r["_status_code"] == 409]
    assert len(granted) == 1
    assert len(conflicts) == 9


async def test_concurrent_queue_race_all_ordered(client: AsyncClient) -> None:
    """Racing waiters all land in the queue exactly once."""
    holder = await register(client, "holder")
    await acquire(client, holder, "ordered.py")

    agents = await asyncio.gather(*(register(client, f"waiter-{i}") for i in range(10)))
    results = await asyncio.gather(
        *(acquire(client, agent, "ordered.py") for agent in agents)
    )
    assert all(r["status"] == "queued" for r in results)
    assert sorted(r["position"] for r in results) == list(range(1, 11))


async def test_path_normalization_collides_variants(client: AsyncClient) -> None:
    a = await register(client, "agent-a")
    b = await register(client, "agent-b")

    await acquire(client, a, "backend/auth.py")
    variant = await acquire(client, b, ".\\backend\\auth.py", wait=False)
    assert variant["_status_code"] == 409


async def test_unknown_agent_cannot_acquire(client: AsyncClient) -> None:
    await client.post("/api/v1/projects", json={"id": "demo", "name": "Demo"})
    resp = await client.post(
        "/api/v1/locks/acquire",
        json={"agent_id": str(uuid.uuid4()), "project_id": "demo", "path": "a.py"},
    )
    assert resp.status_code == 404
