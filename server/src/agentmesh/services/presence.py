"""Live presence tracking via Redis TTL keys.

One key per agent: ``agentmesh:presence:{agent_id}`` holding the latest
heartbeat payload, expiring after ``PresenceSettings.ttl_seconds``. Liveness
is simply "does the key still exist" — a crashed agent needs no cleanup, its
key evaporates.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from agentmesh.config import PresenceSettings
from agentmesh.core.redis import RedisClient

KEY_PREFIX = "agentmesh:presence:"


class PresenceStore:
    def __init__(self, redis: RedisClient, settings: PresenceSettings) -> None:
        self._redis = redis.client
        self._ttl = settings.ttl_seconds

    @staticmethod
    def _key(agent_id: uuid.UUID) -> str:
        return f"{KEY_PREFIX}{agent_id}"

    async def beat(self, agent_id: uuid.UUID, payload: dict[str, Any]) -> None:
        """Write/refresh the presence key with the latest heartbeat payload."""
        await self._redis.set(self._key(agent_id), json.dumps(payload), ex=self._ttl)

    async def clear(self, agent_id: uuid.UUID) -> None:
        await self._redis.delete(self._key(agent_id))

    async def get_live(
        self, agent_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any] | None]:
        """Map each agent id to its live payload, or None if presumed dead."""
        if not agent_ids:
            return {}
        raw = await self._redis.mget([self._key(a) for a in agent_ids])
        return {
            agent_id: json.loads(value) if value is not None else None
            for agent_id, value in zip(agent_ids, raw, strict=True)
        }

    async def is_alive(self, agent_id: uuid.UUID) -> bool:
        return bool(await self._redis.exists(self._key(agent_id)))
