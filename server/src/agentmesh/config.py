"""Application configuration.

All settings come from environment variables with the ``AGENTMESH_`` prefix,
using ``__`` as the nesting delimiter (e.g. ``AGENTMESH_DATABASE__HOST``).
A local ``.env`` file is honoured in development.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8400
    # Origins allowed to call the HTTP/WS API (the dashboard dev server by default).
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])


class DatabaseSettings(BaseModel):
    host: str = "localhost"
    port: int = 5432
    user: str = "agentmesh"
    password: SecretStr = SecretStr("agentmesh")
    name: str = "agentmesh"
    pool_size: int = 10
    pool_max_overflow: int = 20
    pool_timeout_seconds: float = 10.0
    echo: bool = False

    @property
    def url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.user}:{self.password.get_secret_value()}"
            f"@{self.host}:{self.port}/{self.name}"
        )

    @property
    def safe_url(self) -> str:
        """URL with the password masked, safe for logs."""
        return f"postgresql+asyncpg://{self.user}:***@{self.host}:{self.port}/{self.name}"


class RedisSettings(BaseModel):
    host: str = "localhost"
    port: int = 6379
    db: int = 0
    password: SecretStr | None = None
    # Sockets should fail fast: the coordinator degrades gracefully instead of hanging.
    socket_timeout_seconds: float = 5.0
    socket_connect_timeout_seconds: float = 5.0

    @property
    def url(self) -> str:
        auth = f":{self.password.get_secret_value()}@" if self.password else ""
        return f"redis://{auth}{self.host}:{self.port}/{self.db}"


class PresenceSettings(BaseModel):
    # Agents send a heartbeat every `heartbeat_interval_seconds`; their Redis
    # presence key lives for `ttl_seconds` (3 missed beats = presumed dead).
    heartbeat_interval_seconds: int = 10
    ttl_seconds: int = 30
    reaper_interval_seconds: float = 10.0


class LockSettings(BaseModel):
    default_lease_seconds: int = 300
    max_lease_seconds: int = 3600
    sweep_interval_seconds: float = 10.0
    # Long-poll bounds for GET /locks/waiters/{id}.
    poll_interval_seconds: float = 0.5
    max_wait_timeout_seconds: float = 60.0


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENTMESH_",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = "development"
    log_level: str = "INFO"
    log_json: bool = False

    server: ServerSettings = Field(default_factory=ServerSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    presence: PresenceSettings = Field(default_factory=PresenceSettings)
    lock: LockSettings = Field(default_factory=LockSettings)

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    """Process-wide settings singleton. Tests construct ``Settings`` directly instead."""
    return Settings()
