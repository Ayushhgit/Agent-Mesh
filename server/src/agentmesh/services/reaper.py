"""Presence reaper: marks agents offline when their Redis lease expires.

Postgres says "this agent was online"; Redis says whether it still is. The
reaper reconciles the two — any agent whose presence key has expired is marked
offline and its open session is closed with reason ``expired``.

Races with heartbeats are benign: if a heartbeat lands right after a sweep
marks the agent offline, the next heartbeat revives it (see RegistryService).
"""

from __future__ import annotations

import asyncio
import logging

from agentmesh.config import PresenceSettings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient
from agentmesh.db.repositories import AgentRepository, SessionRepository
from agentmesh.domain import AgentStatus, EventType, LockReleaseReason
from agentmesh.services.events import EventBus, flush_pending
from agentmesh.services.locks import LockService
from agentmesh.services.presence import PresenceStore
from agentmesh.services.tasks import TaskService

logger = logging.getLogger(__name__)


class PresenceReaper:
    def __init__(
        self,
        db: Database,
        redis: RedisClient,
        settings: PresenceSettings,
    ) -> None:
        self._db = db
        self._redis = redis
        self._presence = PresenceStore(redis, settings)
        self._interval = settings.reaper_interval_seconds

    async def sweep(self) -> int:
        """Run one reconciliation pass. Returns the number of agents reaped."""
        async with self._db.session() as session:
            agents = AgentRepository(session)
            sessions = SessionRepository(session)

            candidates = await agents.list_not_offline()
            if not candidates:
                return 0

            live = await self._presence.get_live([a.id for a in candidates])
            events = EventBus(session, self._redis)
            locks = LockService(session, events=events)
            tasks = TaskService(session, events)
            reaped = 0
            for agent in candidates:
                if live.get(agent.id) is not None:
                    continue
                agent.status = AgentStatus.OFFLINE
                agent.current_task = None
                open_session = await sessions.get_open_for_agent(agent.id)
                if open_session is not None:
                    await sessions.close(open_session, reason="expired")
                await locks.release_all_for_agent(agent.id, LockReleaseReason.DISCONNECTED)
                await tasks.release_all_for_agent(agent.id)
                await events.publish(
                    type=EventType.AGENT_DISCONNECTED,
                    project_id=agent.project_id,
                    agent_id=agent.id,
                    payload={"reason": "expired"},
                )
                reaped += 1
                logger.info("reaped agent %s (%s): presence expired", agent.name, agent.id)
        await flush_pending(session, self._redis)
        return reaped

    async def run_forever(self) -> None:
        """Background loop. Survives infrastructure outages; cancel to stop."""
        logger.info("presence reaper started (interval=%.1fs)", self._interval)
        while True:
            try:
                await self.sweep()
            except asyncio.CancelledError:
                logger.info("presence reaper stopped")
                raise
            except Exception:
                # DB/Redis down: readiness already reports it; keep trying.
                logger.warning("reaper sweep failed; retrying next interval", exc_info=True)
            await asyncio.sleep(self._interval)
