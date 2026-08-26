"""Outbox-lite semantics of the event bus — fake session and redis."""

from __future__ import annotations

import uuid

import pytest

from agentmesh.domain import AGENT_PUBLISHABLE_EVENTS, EventType
from agentmesh.services.events import (
    EventBus,
    channel_for,
    discard_pending,
    flush_pending,
)


class FakeSession:
    def __init__(self) -> None:
        self.info: dict = {}
        self.added: list = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        pass


class FakeRedisInner:
    def __init__(self, fail: bool = False) -> None:
        self.published: list[tuple[str, str]] = []
        self.fail = fail

    async def publish(self, channel: str, message: str) -> None:
        if self.fail:
            raise ConnectionError("redis down")
        self.published.append((channel, message))


class FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.client = FakeRedisInner(fail)


async def publish_one(bus: EventBus) -> None:
    await bus.publish(
        type=EventType.API_CHANGED,
        project_id="demo",
        agent_id=uuid.uuid4(),
        payload={"endpoint": "POST /login"},
    )


async def test_publish_stages_fanout_until_flush() -> None:
    session, redis = FakeSession(), FakeRedis()
    bus = EventBus(session, redis)  # type: ignore[arg-type]

    await publish_one(bus)
    assert len(session.added) == 1  # persisted in the transaction
    assert redis.client.published == []  # nothing fanned out yet

    sent = await flush_pending(session, redis)  # type: ignore[arg-type]
    assert sent == 1
    channel, message = redis.client.published[0]
    assert channel == channel_for("demo")
    assert '"api.changed"' in message

    # Flush is drain-once: a second flush sends nothing.
    assert await flush_pending(session, redis) == 0  # type: ignore[arg-type]


async def test_discard_drops_staged_events() -> None:
    session, redis = FakeSession(), FakeRedis()
    bus = EventBus(session, redis)  # type: ignore[arg-type]

    await publish_one(bus)
    discard_pending(session)  # transaction rolled back
    assert await flush_pending(session, redis) == 0  # type: ignore[arg-type]
    assert redis.client.published == []


async def test_flush_survives_redis_failure() -> None:
    session, redis = FakeSession(), FakeRedis(fail=True)
    bus = EventBus(session, redis)  # type: ignore[arg-type]

    await publish_one(bus)
    # Must not raise: history is durable, liveness is best-effort.
    assert await flush_pending(session, redis) == 0  # type: ignore[arg-type]


def test_lifecycle_events_not_agent_publishable() -> None:
    lifecycle = {
        EventType.AGENT_JOINED,
        EventType.AGENT_DISCONNECTED,
        EventType.AGENT_REVIVED,
        EventType.FILE_LOCKED,
        EventType.FILE_UNLOCKED,
        EventType.FILE_LOCK_QUEUED,
        EventType.KNOWLEDGE_ADDED,
        EventType.TASK_CREATED,
        EventType.TASK_READY,
        EventType.TASK_RELEASED,
        EventType.TASK_CANCELLED,
    }
    assert lifecycle.isdisjoint(AGENT_PUBLISHABLE_EVENTS)
    assert lifecycle | AGENT_PUBLISHABLE_EVENTS == set(EventType)


@pytest.mark.parametrize("bad_type", ["agent.joined", "file.locked", "file.lock_queued"])
def test_publish_request_schema_rejects_lifecycle_types(bad_type: str) -> None:
    from pydantic import ValidationError

    from agentmesh.api.schemas.events import PublishEventRequest

    with pytest.raises(ValidationError):
        PublishEventRequest(
            agent_id=uuid.uuid4(), project_id="demo", type=bad_type, payload={}
        )
