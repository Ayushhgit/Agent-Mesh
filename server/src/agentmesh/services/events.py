"""Event bus: durable history in Postgres, live fan-out over Redis pub/sub.

Publishing uses an outbox-lite pattern: ``EventBus.publish`` writes the event
row inside the caller's transaction and stages the Redis message on
``session.info``. The staged messages are fanned out by ``flush_pending``
only *after* the transaction commits — a rolled-back operation never emits a
live event, so the WebSocket stream can never contradict REST state.

Delivery contract: live events are at-most-once hints (a subscriber that is
offline misses them); the ``events`` table is the source of truth and covers
catch-up via ``GET /projects/{id}/events``.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agentmesh.core.redis import RedisClient
from agentmesh.db.models import Event, utcnow
from agentmesh.db.repositories import EventRepository
from agentmesh.domain import EventType

logger = logging.getLogger(__name__)

CHANNEL_PREFIX = "agentmesh:events:"
_PENDING_KEY = "agentmesh_pending_events"


def channel_for(project_id: str) -> str:
    return f"{CHANNEL_PREFIX}{project_id}"


def serialize_event(event: Event) -> dict[str, Any]:
    """Wire shape shared by Redis fan-out, WebSocket frames, and REST."""
    return {
        "id": str(event.id),
        "type": event.type,
        "project_id": event.project_id,
        "agent_id": str(event.agent_id) if event.agent_id else None,
        "payload": event.payload,
        "created_at": event.created_at.isoformat(),
    }


class EventBus:
    def __init__(self, session: AsyncSession, redis: RedisClient) -> None:
        self._events = EventRepository(session)
        self._session = session
        self._redis = redis

    async def publish(
        self,
        *,
        type: EventType,
        project_id: str,
        agent_id: uuid.UUID | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Event:
        """Persist the event and stage its fan-out for after commit."""
        # id/created_at set here (not left to flush-time column defaults) so
        # the event is fully serializable the moment it is created.
        event = await self._events.add(
            Event(
                id=uuid.uuid4(),
                project_id=project_id,
                agent_id=agent_id,
                type=type,
                payload=payload or {},
                created_at=utcnow(),
            )
        )
        self._session.info.setdefault(_PENDING_KEY, []).append(
            (channel_for(project_id), json.dumps(serialize_event(event)))
        )
        return event


async def flush_pending(session: AsyncSession, redis: RedisClient) -> int:
    """Fan out events staged during a now-committed transaction.

    Callers invoke this after their session scope commits. Redis being down
    only costs liveness (history is already durable), so failures are logged,
    not raised.
    """
    pending = session.info.pop(_PENDING_KEY, [])
    sent = 0
    for channel, message in pending:
        try:
            await redis.client.publish(channel, message)
            sent += 1
        except Exception:
            logger.warning("event fan-out failed on %s", channel, exc_info=True)
    return sent


def discard_pending(session: AsyncSession) -> None:
    """Drop staged fan-outs (the transaction rolled back)."""
    session.info.pop(_PENDING_KEY, None)


class EventStream:
    """Live subscription to a project's event channel."""

    def __init__(self, redis: RedisClient) -> None:
        self._redis = redis

    @asynccontextmanager
    async def subscribe(self, project_id: str) -> AsyncIterator[AsyncIterator[dict[str, Any]]]:
        pubsub = self._redis.client.pubsub()
        await pubsub.subscribe(channel_for(project_id))
        try:
            yield self._listen(pubsub)
        finally:
            await pubsub.unsubscribe()
            await pubsub.aclose()

    @staticmethod
    async def _listen(pubsub: Any) -> AsyncIterator[dict[str, Any]]:
        async for message in pubsub.listen():
            if message["type"] != "message":
                continue
            try:
                yield json.loads(message["data"])
            except json.JSONDecodeError:
                logger.warning("dropping malformed event frame")
