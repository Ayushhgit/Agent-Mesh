"""Semantic memory integration tests against live Postgres and Redis."""

from __future__ import annotations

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


async def register(client: AsyncClient, name: str = "backend-dev") -> str:
    resp = await client.post(
        "/api/v1/agents/register",
        json={"project_id": "demo", "name": name, "tool": "claude-code"},
    )
    return resp.json()["agent"]["id"]


async def store(client: AsyncClient, agent: str, **kwargs) -> dict:
    resp = await client.post(
        "/api/v1/knowledge",
        json={"project_id": "demo", "created_by": agent, **kwargs},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def seed(client: AsyncClient, agent: str) -> dict[str, dict]:
    return {
        "auth": await store(
            client,
            agent,
            kind="decision",
            title="Use JWT for session auth",
            content="Login issues short-lived JWT access tokens with refresh rotation.",
            tags=["auth", "security"],
        ),
        "style": await store(
            client,
            agent,
            kind="convention",
            title="API naming convention",
            content="REST endpoints use kebab-case plural nouns.",
            tags=["api"],
        ),
        "bug": await store(
            client,
            agent,
            kind="known_bug",
            title="Race in websocket reconnect",
            content="Reconnecting sockets can miss events; refetch after reconnect.",
            tags=["websocket"],
        ),
    }


async def test_fulltext_search_ranks_relevant_entries(client: AsyncClient) -> None:
    agent = await register(client)
    entries = await seed(client, agent)

    hits = (
        await client.get("/api/v1/projects/demo/knowledge", params={"query": "JWT tokens"})
    ).json()["entries"]
    assert [e["id"] for e in hits] == [entries["auth"]["id"]]

    hits = (
        await client.get(
            "/api/v1/projects/demo/knowledge", params={"query": "reconnect events"}
        )
    ).json()["entries"]
    assert hits[0]["id"] == entries["bug"]["id"]

    # Nonsense query matches nothing rather than erroring.
    hits = (
        await client.get(
            "/api/v1/projects/demo/knowledge", params={"query": "zzzqqqxyzzy"}
        )
    ).json()["entries"]
    assert hits == []


async def test_fallback_matches_path_like_tokens(client: AsyncClient) -> None:
    """'/stats' tokenizes as a file path, which stemmed FTS ('stat') misses;
    the ILIKE fallback must still find it."""
    agent = await register(client)
    entry = await store(
        client,
        agent,
        kind="api_contract",
        title="GET /stats contract",
        content="Returns {todos_total: int, todos_done: int} as JSON.",
    )
    hits = (
        await client.get(
            "/api/v1/projects/demo/knowledge", params={"query": "stats contract"}
        )
    ).json()["entries"]
    assert [e["id"] for e in hits] == [entry["id"]]


async def test_kind_and_tag_filters(client: AsyncClient) -> None:
    agent = await register(client)
    entries = await seed(client, agent)

    by_kind = (
        await client.get("/api/v1/projects/demo/knowledge", params={"kind": "convention"})
    ).json()["entries"]
    assert [e["id"] for e in by_kind] == [entries["style"]["id"]]

    by_tag = (
        await client.get("/api/v1/projects/demo/knowledge", params={"tag": "security"})
    ).json()["entries"]
    assert [e["id"] for e in by_tag] == [entries["auth"]["id"]]


async def test_supersede_replaces_without_losing_history(client: AsyncClient) -> None:
    agent = await register(client)
    old = await store(
        client,
        agent,
        kind="decision",
        title="Use sessions stored in Redis",
        content="Server-side sessions in Redis with sticky cookies.",
    )
    new = await store(
        client,
        agent,
        kind="decision",
        title="Use JWT instead of Redis sessions",
        content="Supersedes the Redis session decision after scaling review.",
        supersedes=old["id"],
    )

    # Default view: only the current decision.
    active = (await client.get("/api/v1/projects/demo/knowledge")).json()["entries"]
    assert [e["id"] for e in active] == [new["id"]]

    # History remains reachable and linked.
    full = (
        await client.get(
            "/api/v1/projects/demo/knowledge", params={"include_superseded": "true"}
        )
    ).json()["entries"]
    assert {e["id"] for e in full} == {old["id"], new["id"]}
    old_entry = (await client.get(f"/api/v1/knowledge/{old['id']}")).json()
    assert old_entry["superseded_by"] == new["id"]

    # Superseding an already-superseded entry is refused.
    resp = await client.post(
        "/api/v1/knowledge",
        json={
            "project_id": "demo",
            "kind": "decision",
            "title": "x",
            "content": "y",
            "supersedes": old["id"],
        },
    )
    assert resp.status_code == 409


async def test_store_rules_and_delete(client: AsyncClient) -> None:
    agent = await register(client)

    resp = await client.post(
        "/api/v1/knowledge",
        json={"project_id": "demo", "kind": "spell", "title": "x", "content": "y"},
    )
    assert resp.status_code == 422  # unknown kind

    resp = await client.post(
        "/api/v1/knowledge",
        json={
            "project_id": "demo",
            "kind": "note",
            "title": "x",
            "content": "y",
            "supersedes": str(uuid.uuid4()),
        },
    )
    assert resp.status_code == 404  # unknown supersedes target

    entry = await store(client, agent, kind="note", title="temp", content="scratch")
    assert (
        await client.request("DELETE", f"/api/v1/knowledge/{entry['id']}")
    ).status_code == 204
    assert (await client.get(f"/api/v1/knowledge/{entry['id']}")).status_code == 404


async def test_mcp_memory_tools_roundtrip(app: FastAPI) -> None:
    """store_memory / query_memory through the MCP protocol layer, plus
    knowledge appearing in the register context bundle."""
    import json

    from mcp.shared.memory import create_connected_server_and_client_session

    from agentmesh.mcp_server.bridge import CoordinatorBridge
    from agentmesh.mcp_server.config import MCPConfig
    from agentmesh.mcp_server.server import build_server

    def make_server():
        config = MCPConfig(
            coordinator_url="http://coordinator", project_id="demo", project_name="Demo"
        )
        return build_server(CoordinatorBridge(config, transport=ASGITransport(app=app)))

    async def call(session, name, args=None):
        result = await session.call_tool(name, args or {})
        return json.loads(result.content[0].text)

    async with create_connected_server_and_client_session(
        make_server()._mcp_server
    ) as first:
        await call(first, "register_agent", {"name": "historian", "tool": "claude-code"})
        stored = await call(
            first,
            "store_memory",
            {
                "kind": "decision",
                "title": "Use JWT for session auth",
                "content": "Short-lived access tokens, refresh rotation.",
                "tags": ["auth"],
            },
        )
        assert stored["kind"] == "decision"

        found = await call(first, "query_memory", {"query": "JWT auth"})
        assert found["entries"][0]["title"] == "Use JWT for session auth"

    # A brand-new session automatically receives the knowledge on join.
    async with create_connected_server_and_client_session(
        make_server()._mcp_server
    ) as second:
        reg = await call(second, "register_agent", {"name": "newcomer", "tool": "cursor"})
        titles = [k["title"] for k in reg["context"]["knowledge"]]
        assert "Use JWT for session auth" in titles


async def test_knowledge_added_event_emitted(client: AsyncClient) -> None:
    agent = await register(client)
    entry = await store(
        client, agent, kind="security", title="Rate limit login", content="5/min per IP."
    )
    events = (
        await client.get("/api/v1/projects/demo/events?types=knowledge.added")
    ).json()["events"]
    assert events[0]["payload"]["knowledge_id"] == entry["id"]
    assert events[0]["payload"]["kind"] == "security"
