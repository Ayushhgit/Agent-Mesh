"""Lease sweeper: releases expired lock grants and promotes their queues.

Conflict checks already ignore expired grants (and release them lazily), so
the sweeper's job is timeliness: without it, an expired exclusive grant on an
idle path would leave its waiters queued until the next acquire touches that
path.
"""

from __future__ import annotations

import asyncio
import logging

from agentmesh.config import LockSettings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient
from agentmesh.db.models import utcnow
from agentmesh.db.repositories import LockRepository
from agentmesh.services.events import EventBus, flush_pending
from agentmesh.services.locks import LockService

logger = logging.getLogger(__name__)


class LockSweeper:
    def __init__(self, db: Database, redis: RedisClient, settings: LockSettings) -> None:
        self._db = db
        self._redis = redis
        self._settings = settings
        self._interval = settings.sweep_interval_seconds

    async def sweep(self) -> int:
        """Expire overdue grants and promote affected queues. Returns count."""
        async with self._db.session() as session:
            expired = await LockRepository(session).expired_active(utcnow())
            if not expired:
                return 0

            service = LockService(session, self._settings, EventBus(session, self._redis))
            # Serialize each affected project, then let the service's lazy
            # expiry + promotion do the actual work per path.
            for project_id in sorted({lock.project_id for lock in expired}):
                await LockRepository(session).serialize_project(project_id)
            for project_id, path in sorted({(lk.project_id, lk.path) for lk in expired}):
                await service.promote(project_id, path)

            logger.info("lock sweeper expired %d grant(s)", len(expired))
        await flush_pending(session, self._redis)
        return len(expired)

    async def run_forever(self) -> None:
        logger.info("lock sweeper started (interval=%.1fs)", self._interval)
        while True:
            try:
                await self.sweep()
            except asyncio.CancelledError:
                logger.info("lock sweeper stopped")
                raise
            except Exception:
                logger.warning("lock sweep failed; retrying next interval", exc_info=True)
            await asyncio.sleep(self._interval)
