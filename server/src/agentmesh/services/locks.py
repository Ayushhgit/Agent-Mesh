"""Distributed lock manager.

Semantics:

- A path can hold many active ``shared`` grants OR one ``exclusive`` grant.
- Waiters queue strictly FIFO. Nobody barges past the queue, even when
  compatible with the current holders — this prevents writer starvation.
- Every grant is a lease (``expires_at``). Expired grants are ignored by
  conflict checks, lazily released in-line, and swept by the LockSweeper.
- Re-acquiring a held path (same agent, same mode) is idempotent and renews
  the lease. A sole shared holder may upgrade to exclusive in place.
- Deadlock prevention: before enqueueing, a wait-for graph is checked; a wait
  that would close a cycle is rejected (DeadlockError) so the caller can
  release its locks and retry.

Concurrency: every mutating entry point first takes a per-project PG advisory
transaction lock (``LockRepository.serialize_project``), so all lock-table
mutations for one project are serialized and each runs against a consistent
snapshot.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from agentmesh.config import LockSettings
from agentmesh.db.models import Lock, LockWaiter, utcnow
from agentmesh.db.repositories import AgentRepository, LockRepository, LockWaiterRepository
from agentmesh.domain import EventType, LockMode, LockReleaseReason, WaiterStatus
from agentmesh.services.events import EventBus
from agentmesh.services.exceptions import (
    ConflictError,
    DeadlockError,
    ForbiddenError,
    NotFoundError,
)

logger = logging.getLogger(__name__)


def wait_would_deadlock(
    requester: uuid.UUID,
    target_holders: set[uuid.UUID],
    wait_edges: dict[uuid.UUID, set[uuid.UUID]],
) -> bool:
    """Pure cycle check on the wait-for graph.

    ``wait_edges``: waiting agent -> agents holding what it waits for.
    The tentative edge requester -> target_holders closes a cycle iff any
    target holder can already reach the requester through existing waits.
    """
    stack = [h for h in target_holders if h != requester]
    seen: set[uuid.UUID] = set()
    while stack:
        agent = stack.pop()
        if agent == requester:
            return True
        if agent in seen:
            continue
        seen.add(agent)
        stack.extend(wait_edges.get(agent, ()))
    return False


@dataclass(slots=True)
class AcquireResult:
    lock: Lock | None = None
    waiter: LockWaiter | None = None
    position: int | None = None

    @property
    def granted(self) -> bool:
        return self.lock is not None


@dataclass(slots=True)
class WaiterView:
    waiter: LockWaiter
    position: int | None  # only meaningful while waiting
    lock: Lock | None  # set once granted


@dataclass(slots=True)
class ProjectLocksView:
    locks: list[Lock]
    waiters: list[LockWaiter]


class LockService:
    def __init__(
        self,
        session: AsyncSession,
        settings: LockSettings | None = None,
        events: EventBus | None = None,
    ) -> None:
        self._locks = LockRepository(session)
        self._waiters = LockWaiterRepository(session)
        self._agents = AgentRepository(session)
        self._settings = settings or LockSettings()
        self._events = events

    async def _emit(self, type: EventType, lock: Lock, **extra: object) -> None:
        if self._events:
            await self._events.publish(
                type=type,
                project_id=lock.project_id,
                agent_id=lock.agent_id,
                payload={"path": lock.path, "mode": lock.mode, "lock_id": str(lock.id), **extra},
            )

    # -- commands ---------------------------------------------------------

    async def acquire(
        self,
        *,
        project_id: str,
        path: str,
        agent_id: uuid.UUID,
        mode: LockMode,
        wait: bool,
        lease_seconds: int | None,
    ) -> AcquireResult:
        lease = self._validate_lease(lease_seconds)
        if await self._agents.get(agent_id) is None:
            raise NotFoundError(f"agent '{agent_id}' not found")

        await self._locks.serialize_project(project_id)
        active = await self._active_grants(project_id, path)

        # Reentrancy / upgrade for an agent already holding this path.
        own = next((g for g in active if g.agent_id == agent_id), None)
        if own is not None:
            return AcquireResult(lock=await self._reacquire(own, mode, lease, active))

        queue = await self._waiters.queue_for_path(project_id, path)
        if not queue and self._compatible(mode, active):
            lock = await self._grant(project_id, path, agent_id, mode, lease)
            return AcquireResult(lock=lock)

        if not wait:
            raise ConflictError(f"'{path}' is locked and wait=false")

        holders = {g.agent_id for g in active}
        if wait_would_deadlock(agent_id, holders, await self._wait_edges(project_id)):
            raise DeadlockError(
                f"waiting for '{path}' would deadlock; release held locks and retry"
            )

        waiter = await self._waiters.add(
            LockWaiter(
                project_id=project_id,
                path=path,
                agent_id=agent_id,
                mode=mode,
                lease_seconds=lease,
            )
        )
        if self._events:
            await self._events.publish(
                type=EventType.FILE_LOCK_QUEUED,
                project_id=project_id,
                agent_id=agent_id,
                payload={"path": path, "mode": mode, "position": len(queue) + 1},
            )
        logger.info("agent %s queued for %s:%s (%s)", agent_id, project_id, path, mode)
        return AcquireResult(waiter=waiter, position=len(queue) + 1)

    async def release(self, lock_id: uuid.UUID, agent_id: uuid.UUID) -> None:
        lock = await self._locks.get(lock_id)
        if lock is None:
            raise NotFoundError(f"lock '{lock_id}' not found")
        if lock.agent_id != agent_id:
            raise ForbiddenError("only the holder may release a lock")

        await self._locks.serialize_project(lock.project_id)
        if lock.released_at is not None:
            return  # idempotent
        await self._locks.release(lock, LockReleaseReason.RELEASED)
        await self._emit(EventType.FILE_UNLOCKED, lock, reason=LockReleaseReason.RELEASED)
        logger.info("lock released: %s:%s by %s", lock.project_id, lock.path, agent_id)
        await self.promote(lock.project_id, lock.path)

    async def renew(
        self, lock_id: uuid.UUID, agent_id: uuid.UUID, lease_seconds: int | None
    ) -> Lock:
        lock = await self._locks.get(lock_id)
        if lock is None:
            raise NotFoundError(f"lock '{lock_id}' not found")
        if lock.agent_id != agent_id:
            raise ForbiddenError("only the holder may renew a lock")
        if lock.released_at is not None or lock.expires_at <= utcnow():
            raise ConflictError("lock is no longer active; acquire it again")
        lock.expires_at = utcnow() + timedelta(seconds=self._validate_lease(lease_seconds))
        return lock

    async def cancel_wait(self, waiter_id: uuid.UUID, agent_id: uuid.UUID) -> None:
        waiter = await self._waiters.get(waiter_id)
        if waiter is None:
            raise NotFoundError(f"waiter '{waiter_id}' not found")
        if waiter.agent_id != agent_id:
            raise ForbiddenError("only the owner may cancel a wait")

        await self._locks.serialize_project(waiter.project_id)
        if waiter.status != WaiterStatus.WAITING:
            return  # idempotent
        await self._waiters.resolve(waiter, WaiterStatus.CANCELLED)
        # A cancelled head-of-queue may unblock those behind it.
        await self.promote(waiter.project_id, waiter.path)

    async def release_all_for_agent(self, agent_id: uuid.UUID, reason: LockReleaseReason) -> int:
        """Crash/disconnect path: drop every grant and wait, promote queues."""
        held = await self._locks.active_for_agent(agent_id)
        waiting = await self._waiters.waiting_for_agent(agent_id)
        if not held and not waiting:
            return 0

        for project_id in sorted({lk.project_id for lk in held} | {w.project_id for w in waiting}):
            await self._locks.serialize_project(project_id)

        affected: set[tuple[str, str]] = set()
        for lock in held:
            await self._locks.release(lock, reason)
            await self._emit(EventType.FILE_UNLOCKED, lock, reason=reason)
            affected.add((lock.project_id, lock.path))
        for waiter in waiting:
            await self._waiters.resolve(waiter, WaiterStatus.CANCELLED)
            affected.add((waiter.project_id, waiter.path))

        for project_id, path in sorted(affected):
            await self.promote(project_id, path)
        if held:
            logger.info("released %d lock(s) for agent %s (%s)", len(held), agent_id, reason)
        return len(held)

    # -- queries ----------------------------------------------------------

    async def get_waiter(self, waiter_id: uuid.UUID) -> WaiterView:
        waiter = await self._waiters.get(waiter_id)
        if waiter is None:
            raise NotFoundError(f"waiter '{waiter_id}' not found")

        position: int | None = None
        lock: Lock | None = None
        if waiter.status == WaiterStatus.WAITING:
            queue = await self._waiters.queue_for_path(waiter.project_id, waiter.path)
            position = next(
                (i + 1 for i, w in enumerate(queue) if w.id == waiter.id), None
            )
        elif waiter.granted_lock_id is not None:
            lock = await self._locks.get(waiter.granted_lock_id)
        return WaiterView(waiter=waiter, position=position, lock=lock)

    async def list_project_locks(self, project_id: str) -> ProjectLocksView:
        now = utcnow()
        grants = [
            g
            for g in await self._locks.active_for_project(project_id)
            if g.expires_at > now
        ]
        waiters = await self._waiters.waiting_for_project(project_id)
        return ProjectLocksView(locks=grants, waiters=waiters)

    # -- internals (project advisory lock must already be held) -----------

    async def _active_grants(self, project_id: str, path: str) -> list[Lock]:
        """Live grants for a path; lazily releases expired ones."""
        now = utcnow()
        grants = await self._locks.active_for_path(project_id, path)
        live: list[Lock] = []
        for grant in grants:
            if grant.expires_at <= now:
                await self._locks.release(grant, LockReleaseReason.EXPIRED)
                await self._emit(EventType.FILE_UNLOCKED, grant, reason=LockReleaseReason.EXPIRED)
            else:
                live.append(grant)
        return live

    @staticmethod
    def _compatible(mode: LockMode, active: list[Lock]) -> bool:
        if not active:
            return True
        if mode == LockMode.EXCLUSIVE:
            return False
        return all(g.mode == LockMode.SHARED for g in active)

    async def _grant(
        self, project_id: str, path: str, agent_id: uuid.UUID, mode: LockMode, lease: int
    ) -> Lock:
        lock = await self._locks.add(
            Lock(
                project_id=project_id,
                path=path,
                agent_id=agent_id,
                mode=mode,
                expires_at=utcnow() + timedelta(seconds=lease),
            )
        )
        await self._emit(EventType.FILE_LOCKED, lock)
        logger.info("lock granted: %s:%s to %s (%s)", project_id, path, agent_id, mode)
        return lock

    async def _reacquire(
        self, own: Lock, mode: LockMode, lease: int, active: list[Lock]
    ) -> Lock:
        if own.mode == mode or (own.mode == LockMode.EXCLUSIVE and mode == LockMode.SHARED):
            # Same mode, or downgrade request while holding exclusive: keep
            # the stronger grant, just extend the lease.
            own.expires_at = utcnow() + timedelta(seconds=lease)
            return own
        # Upgrade shared -> exclusive: only for the sole holder.
        if len(active) > 1:
            raise ConflictError(
                "cannot upgrade to exclusive while other agents hold shared locks"
            )
        own.mode = LockMode.EXCLUSIVE
        own.expires_at = utcnow() + timedelta(seconds=lease)
        logger.info("lock upgraded to exclusive: %s:%s", own.project_id, own.path)
        return own

    async def _wait_edges(self, project_id: str) -> dict[uuid.UUID, set[uuid.UUID]]:
        """Build waiter -> holders edges for the project's wait-for graph."""
        now = utcnow()
        grants = [
            g
            for g in await self._locks.active_for_project(project_id)
            if g.expires_at > now
        ]
        holders_by_path: dict[str, set[uuid.UUID]] = {}
        for grant in grants:
            holders_by_path.setdefault(grant.path, set()).add(grant.agent_id)

        edges: dict[uuid.UUID, set[uuid.UUID]] = {}
        for waiter in await self._waiters.waiting_for_project(project_id):
            holders = holders_by_path.get(waiter.path, set()) - {waiter.agent_id}
            if holders:
                edges.setdefault(waiter.agent_id, set()).update(holders)
        return edges

    async def promote(self, project_id: str, path: str) -> None:
        """Grant the head of the queue whatever the active set now allows.

        Head exclusive: granted only when the path is completely free.
        Head shared: grant the whole leading run of shared waiters.
        """
        active = await self._active_grants(project_id, path)
        queue = await self._waiters.queue_for_path(project_id, path)
        if not queue:
            return

        head = queue[0]
        if head.mode == LockMode.EXCLUSIVE:
            if not active:
                lock = await self._grant(
                    project_id, path, head.agent_id, LockMode(head.mode), head.lease_seconds
                )
                await self._waiters.resolve(head, WaiterStatus.GRANTED, lock.id)
            return

        if any(g.mode == LockMode.EXCLUSIVE for g in active):
            return
        for waiter in queue:
            if waiter.mode != LockMode.SHARED:
                break
            lock = await self._grant(
                project_id, path, waiter.agent_id, LockMode.SHARED, waiter.lease_seconds
            )
            await self._waiters.resolve(waiter, WaiterStatus.GRANTED, lock.id)

    def _validate_lease(self, lease_seconds: int | None) -> int:
        if lease_seconds is None:
            return self._settings.default_lease_seconds
        if not 1 <= lease_seconds <= self._settings.max_lease_seconds:
            raise ConflictError(
                f"lease must be between 1 and {self._settings.max_lease_seconds} seconds"
            )
        return lease_seconds
