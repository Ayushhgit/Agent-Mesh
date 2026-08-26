"""Redis client lifecycle.

Redis backs the event bus, presence heartbeats, and distributed locks in later
milestones; this module owns connection management only.
"""

from __future__ import annotations

import asyncio
import logging

from redis.asyncio import Redis

from agentmesh.config import RedisSettings

logger = logging.getLogger(__name__)

PING_TIMEOUT_SECONDS = 3.0


class RedisClient:
    def __init__(self, settings: RedisSettings) -> None:
        self._settings = settings
        self._client: Redis = Redis.from_url(
            settings.url,
            decode_responses=True,
            socket_timeout=settings.socket_timeout_seconds,
            socket_connect_timeout=settings.socket_connect_timeout_seconds,
        )

    @property
    def client(self) -> Redis:
        return self._client

    async def ping(self) -> bool:
        try:
            async with asyncio.timeout(PING_TIMEOUT_SECONDS):
                return bool(await self._client.ping())
        except Exception:
            logger.warning("redis ping failed", exc_info=True)
            return False

    async def close(self) -> None:
        await self._client.aclose()
