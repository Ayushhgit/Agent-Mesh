"""Integration tests against live Postgres and Redis.

Run with the compose stack up:

    docker compose up -d postgres redis
    uv run pytest -m integration
"""

from __future__ import annotations

import pytest

from agentmesh.config import Settings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient

pytestmark = pytest.mark.integration


@pytest.fixture
def settings() -> Settings:
    # Unlike unit tests, integration tests honour .env — they target whatever
    # infrastructure the developer is actually running.
    return Settings(environment="test")


async def test_database_ping(settings: Settings) -> None:
    db = Database(settings.database)
    try:
        assert await db.ping() is True
    finally:
        await db.dispose()


async def test_database_session_roundtrip(settings: Settings) -> None:
    from sqlalchemy import text

    db = Database(settings.database)
    try:
        async with db.session() as session:
            result = await session.execute(text("SELECT 1 + 1"))
            assert result.scalar_one() == 2
    finally:
        await db.dispose()


async def test_redis_ping_and_roundtrip(settings: Settings) -> None:
    redis = RedisClient(settings.redis)
    try:
        assert await redis.ping() is True
        await redis.client.set("agentmesh:test:key", "value", ex=10)
        assert await redis.client.get("agentmesh:test:key") == "value"
        await redis.client.delete("agentmesh:test:key")
    finally:
        await redis.close()


async def test_unreachable_database_ping_returns_false() -> None:
    bad = Settings(environment="test", _env_file=None)
    bad.database.port = 59999
    db = Database(bad.database)
    try:
        assert await db.ping() is False
    finally:
        await db.dispose()
