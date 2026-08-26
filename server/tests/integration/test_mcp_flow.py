"""MCP server integration: tools against the real coordinator stack.

The bridge's HTTP layer is pointed at the FastAPI app via an ASGI transport,
so these tests exercise MCP tool -> bridge -> REST -> services -> Postgres +
Redis end to end, in process.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport
from mcp.shared.memory import create_connected_server_and_client_session
from sqlalchemy import text

from agentmesh.config import Settings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient
from agentmesh.main import create_app
from agentmesh.mcp_server.bridge import CoordinatorBridge
from agentmesh.mcp_server.config import MCPConfig
from agentmesh.mcp_server.server import build_server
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


def make_bridge(app: FastAPI, project: str = "demo") -> CoordinatorBridge:
    config = MCPConfig(
        coordinator_url="http://coordinator", project_id=project, project_name="Demo"
    )
    return CoordinatorBridge(config, transport=ASGITransport(app=app))


async def call(session, name: str, args: dict | None = None):
    result = await session.call_tool(name, args or {})
    assert result.content and result.content[0].type == "text"
    return json.loads(result.content[0].text)


async def test_full_mcp_session_over_protocol(app: FastAPI) -> None:
    """Everything through the actual MCP protocol layer (memory streams)."""
    backend = build_server(make_bridge(app))

    async with create_connected_server_and_client_session(
        backend._mcp_server
    ) as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        assert {
            "register_agent",
            "heartbeat",
            "start_task",
            "complete_task",
            "fail_task",
            "lock_file",
            "wait_for_lock",
            "unlock_file",
            "publish_event",
            "broadcast",
            "list_agents",
            "get_world_state",
            "get_recent_changes",
        } <= tools

        # register: identity + automatic context bundle
        reg = await call(
            session,
            "register_agent",
            {"name": "backend-dev", "tool": "claude-code", "capabilities": ["python"]},
        )
        assert reg["project_id"] == "demo"
        assert reg["context"]["project"]["id"] == "demo"
        assert [a["name"] for a in reg["context"]["agents"]] == ["backend-dev"]

        # task lifecycle publishes events and flips status
        started = await call(
            session, "start_task", {"description": "implement auth", "eta_seconds": 600}
        )
        assert started["status"] == "busy"

        # locking
        locked = await call(session, "lock_file", {"path": "backend/auth.py"})
        assert locked["granted"] is True

        state = await call(session, "get_world_state")
        assert state["locks"][0]["path"] == "backend/auth.py"
        assert state["agents"][0]["status"] == "busy"

        unlocked = await call(session, "unlock_file", {"path": "backend/auth.py"})
        assert unlocked["released"] == "backend/auth.py"

        # domain notification + broadcast
        published = await call(
            session,
            "publish_event",
            {"type": "api.changed", "payload": {"endpoint": "POST /login"}},
        )
        assert published["published"] == "api.changed"
        assert (await call(session, "broadcast", {"message": "auth API ready"}))[
            "broadcast"
        ]

        done = await call(session, "complete_task", {"summary": "auth shipped"})
        assert done["finished"] == "implement auth"

        changes = await call(session, "get_recent_changes", {"limit": 50})
        types = [c["type"] for c in changes["events"]]
        assert types[0] == "task.finished"
        assert "message.broadcast" in types
        assert "api.changed" in types
        assert "file.locked" in types


async def test_two_sessions_contend_for_lock(app: FastAPI) -> None:
    server_a = build_server(make_bridge(app))
    server_b = build_server(make_bridge(app))

    async with (
        create_connected_server_and_client_session(server_a._mcp_server) as a,
        create_connected_server_and_client_session(server_b._mcp_server) as b,
    ):
        await call(a, "register_agent", {"name": "agent-a", "tool": "claude-code"})
        await call(b, "register_agent", {"name": "agent-b", "tool": "cursor"})

        assert (await call(a, "lock_file", {"path": "shared.py"}))["granted"]

        # B cannot get it within a short wait — queued with a resume handle.
        blocked = await call(
            b, "lock_file", {"path": "shared.py", "wait_seconds": 0.5}
        )
        assert blocked["granted"] is False
        assert blocked["queued"] is True

        # A releases; B's wait_for_lock resumes the same waiter and wins.
        await call(a, "unlock_file", {"path": "shared.py"})
        resumed = await call(
            b, "wait_for_lock", {"waiter_id": blocked["waiter_id"], "wait_seconds": 10}
        )
        assert resumed["granted"] is True
        assert resumed["path"] == "shared.py"

        # And B can now release it (ownership tracked client-side too).
        assert (await call(b, "unlock_file", {"path": "shared.py"}))[
            "released"
        ] == "shared.py"


async def test_errors_surface_as_readable_payloads(app: FastAPI) -> None:
    server = build_server(make_bridge(app))
    async with create_connected_server_and_client_session(
        server._mcp_server
    ) as session:
        # Acting before registering
        result = await call(session, "lock_file", {"path": "x.py"})
        assert "register_agent" in result["error"]

        await call(session, "register_agent", {"name": "solo", "tool": "kiro-cli"})

        # Publishing a coordinator-only event type
        result = await call(session, "publish_event", {"type": "file.locked"})
        assert result["status_code"] == 422

        # Unlocking something never locked
        result = await call(session, "unlock_file", {"path": "never.py"})
        assert "no lock" in result["error"]
