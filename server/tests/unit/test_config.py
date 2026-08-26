from __future__ import annotations

import pytest

from agentmesh.config import Settings


def test_defaults() -> None:
    s = Settings(_env_file=None)
    assert s.environment == "development"
    assert s.server.port == 8400
    assert s.database.host == "localhost"
    assert s.redis.db == 0
    assert not s.is_production


def test_nested_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTMESH_ENVIRONMENT", "production")
    monkeypatch.setenv("AGENTMESH_DATABASE__HOST", "db.internal")
    monkeypatch.setenv("AGENTMESH_DATABASE__PORT", "5433")
    monkeypatch.setenv("AGENTMESH_REDIS__PASSWORD", "s3cret")

    s = Settings(_env_file=None)
    assert s.is_production
    assert s.database.host == "db.internal"
    assert s.database.port == 5433
    assert s.redis.password is not None
    assert s.redis.password.get_secret_value() == "s3cret"


def test_database_url_and_masking() -> None:
    s = Settings(_env_file=None)
    assert s.database.url == "postgresql+asyncpg://agentmesh:agentmesh@localhost:5432/agentmesh"
    assert "agentmesh:agentmesh@" not in s.database.safe_url
    assert ":***@" in s.database.safe_url


def test_redis_url_with_and_without_password(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Settings(_env_file=None)
    assert s.redis.url == "redis://localhost:6379/0"

    monkeypatch.setenv("AGENTMESH_REDIS__PASSWORD", "pw")
    s = Settings(_env_file=None)
    assert s.redis.url == "redis://:pw@localhost:6379/0"


def test_secret_not_leaked_in_repr() -> None:
    s = Settings(_env_file=None)
    assert "agentmesh:agentmesh" not in repr(s.database)
