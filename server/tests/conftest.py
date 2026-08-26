from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from agentmesh.config import Settings
from agentmesh.main import create_app


class FakePingable:
    """Stands in for Database / RedisClient in unit tests."""

    def __init__(self, healthy: bool = True) -> None:
        self.healthy = healthy

    async def ping(self) -> bool:
        return self.healthy

    async def dispose(self) -> None:  # Database interface
        pass

    async def close(self) -> None:  # RedisClient interface
        pass


@pytest.fixture
def settings() -> Settings:
    # _env_file=None: unit tests must not be affected by a developer's .env.
    return Settings(environment="test", _env_file=None)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    """App with fake backing services — no lifespan, no real connections."""
    application = create_app(settings)
    application.state.db = FakePingable()
    application.state.redis = FakePingable()
    return application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
