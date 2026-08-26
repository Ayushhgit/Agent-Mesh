"""Data access. Repositories are thin: queries only, no business rules.

All methods operate inside the session scope owned by the caller (one request
= one transaction, committed by ``Database.session()``).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from agentmesh.db.models import (
    Agent,
    Event,
    Knowledge,
    Lock,
    LockWaiter,
    Project,
    Session,
    Task,
    TaskDependency,
    utcnow,
)
from agentmesh.domain import AgentStatus, TaskStatus, WaiterStatus


class ProjectRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, project_id: str) -> Project | None:
        return await self._session.get(Project, project_id)

    async def list_all(self) -> list[Project]:
        result = await self._session.scalars(select(Project).order_by(Project.created_at))
        return list(result)

    async def get_or_create(self, project_id: str, name: str | None) -> Project:
        """Race-safe: concurrent registrations may create the same project."""
        await self._session.execute(
            pg_insert(Project)
            .values(id=project_id, name=name or project_id)
            .on_conflict_do_nothing(index_elements=[Project.id])
        )
        project = await self.get(project_id)
        assert project is not None  # just upserted
        return project


class AgentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, agent_id: uuid.UUID) -> Agent | None:
        return await self._session.get(Agent, agent_id)

    async def add(self, agent: Agent) -> Agent:
        self._session.add(agent)
        await self._session.flush()
        return agent

    async def list_by_project(self, project_id: str) -> list[Agent]:
        result = await self._session.scalars(
            select(Agent).where(Agent.project_id == project_id).order_by(Agent.registered_at)
        )
        return list(result)

    async def list_not_offline(self) -> list[Agent]:
        result = await self._session.scalars(
            select(Agent).where(Agent.status != AgentStatus.OFFLINE)
        )
        return list(result)


class LockRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def serialize_project(self, project_id: str) -> None:
        """Take a transaction-scoped advisory lock for this project.

        Serializes all lock-table mutations per project, which makes
        acquire/release/promote atomic and gives deadlock detection a
        consistent snapshot. Released automatically at commit/rollback.
        """
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"agentmesh:locks:{project_id}"},
        )

    async def get(self, lock_id: uuid.UUID) -> Lock | None:
        return await self._session.get(Lock, lock_id)

    async def add(self, lock: Lock) -> Lock:
        self._session.add(lock)
        await self._session.flush()
        return lock

    async def active_for_path(self, project_id: str, path: str) -> list[Lock]:
        """Active = not released. Callers lazily expire overdue grants."""
        result = await self._session.scalars(
            select(Lock)
            .where(
                Lock.project_id == project_id,
                Lock.path == path,
                Lock.released_at.is_(None),
            )
            .order_by(Lock.acquired_at)
        )
        return list(result)

    async def active_for_project(self, project_id: str) -> list[Lock]:
        result = await self._session.scalars(
            select(Lock)
            .where(Lock.project_id == project_id, Lock.released_at.is_(None))
            .order_by(Lock.acquired_at)
        )
        return list(result)

    async def active_for_agent(self, agent_id: uuid.UUID) -> list[Lock]:
        result = await self._session.scalars(
            select(Lock).where(Lock.agent_id == agent_id, Lock.released_at.is_(None))
        )
        return list(result)

    async def expired_active(self, now: datetime) -> list[Lock]:
        result = await self._session.scalars(
            select(Lock).where(Lock.released_at.is_(None), Lock.expires_at <= now)
        )
        return list(result)

    async def release(self, lock: Lock, reason: str) -> Lock:
        lock.released_at = utcnow()
        lock.release_reason = reason
        await self._session.flush()
        return lock


class LockWaiterRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, waiter_id: uuid.UUID) -> LockWaiter | None:
        return await self._session.get(LockWaiter, waiter_id)

    async def add(self, waiter: LockWaiter) -> LockWaiter:
        self._session.add(waiter)
        await self._session.flush()
        return waiter

    async def queue_for_path(self, project_id: str, path: str) -> list[LockWaiter]:
        result = await self._session.scalars(
            select(LockWaiter)
            .where(
                LockWaiter.project_id == project_id,
                LockWaiter.path == path,
                LockWaiter.status == WaiterStatus.WAITING,
            )
            .order_by(LockWaiter.enqueued_at, LockWaiter.id)
        )
        return list(result)

    async def waiting_for_project(self, project_id: str) -> list[LockWaiter]:
        result = await self._session.scalars(
            select(LockWaiter)
            .where(
                LockWaiter.project_id == project_id,
                LockWaiter.status == WaiterStatus.WAITING,
            )
            .order_by(LockWaiter.enqueued_at, LockWaiter.id)
        )
        return list(result)

    async def waiting_for_agent(self, agent_id: uuid.UUID) -> list[LockWaiter]:
        result = await self._session.scalars(
            select(LockWaiter).where(
                LockWaiter.agent_id == agent_id,
                LockWaiter.status == WaiterStatus.WAITING,
            )
        )
        return list(result)

    async def resolve(
        self, waiter: LockWaiter, status: str, granted_lock_id: uuid.UUID | None = None
    ) -> LockWaiter:
        waiter.status = status
        waiter.resolved_at = utcnow()
        waiter.granted_lock_id = granted_lock_id
        await self._session.flush()
        return waiter


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def serialize_project(self, project_id: str) -> None:
        """Advisory lock for task mutations; separate namespace from file
        locks so schedulers and lock traffic do not serialize each other."""
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"agentmesh:tasks:{project_id}"},
        )

    async def get(self, task_id: uuid.UUID) -> Task | None:
        return await self._session.get(Task, task_id)

    async def add(self, task: Task, depends_on: list[uuid.UUID]) -> Task:
        self._session.add(task)
        await self._session.flush()
        for dep_id in depends_on:
            self._session.add(TaskDependency(task_id=task.id, depends_on_id=dep_id))
        await self._session.flush()
        return task

    async def list_by_project(
        self, project_id: str, status: str | None = None
    ) -> list[Task]:
        query = select(Task).where(Task.project_id == project_id)
        if status is not None:
            query = query.where(Task.status == status)
        result = await self._session.scalars(
            query.order_by(Task.priority.desc(), Task.created_at)
        )
        return list(result)

    async def list_in_progress_for_agent(self, agent_id: uuid.UUID) -> list[Task]:
        result = await self._session.scalars(
            select(Task).where(
                Task.assigned_to == agent_id, Task.status == TaskStatus.IN_PROGRESS
            )
        )
        return list(result)

    async def dependencies_for(
        self, task_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        """task id -> ids it depends on."""
        if not task_ids:
            return {}
        rows = await self._session.execute(
            select(TaskDependency.task_id, TaskDependency.depends_on_id).where(
                TaskDependency.task_id.in_(task_ids)
            )
        )
        deps: dict[uuid.UUID, list[uuid.UUID]] = {}
        for task_id, dep_id in rows:
            deps.setdefault(task_id, []).append(dep_id)
        return deps

    async def dependents_of(self, task_id: uuid.UUID) -> list[Task]:
        result = await self._session.scalars(
            select(Task)
            .join(TaskDependency, TaskDependency.task_id == Task.id)
            .where(TaskDependency.depends_on_id == task_id)
        )
        return list(result)

    async def statuses(self, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not task_ids:
            return {}
        rows = await self._session.execute(
            select(Task.id, Task.status).where(Task.id.in_(task_ids))
        )
        return dict(rows.all())


class KnowledgeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, knowledge_id: uuid.UUID) -> Knowledge | None:
        return await self._session.get(Knowledge, knowledge_id)

    async def add(self, entry: Knowledge) -> Knowledge:
        self._session.add(entry)
        await self._session.flush()
        return entry

    async def delete(self, entry: Knowledge) -> None:
        await self._session.delete(entry)
        await self._session.flush()

    async def search(
        self,
        project_id: str,
        *,
        query: str | None,
        kind: str | None,
        tag: str | None,
        limit: int,
        include_superseded: bool,
    ) -> list[Knowledge]:
        """Full-text ranked search; recency without a query.

        When FTS finds nothing, falls back to any-term ILIKE matching —
        code-heavy content tokenizes as file paths ('/stats') that stemmed
        query words ('stat') would otherwise never hit.
        """
        base = select(Knowledge).where(Knowledge.project_id == project_id)
        if not include_superseded:
            base = base.where(Knowledge.superseded_by.is_(None))
        if kind is not None:
            base = base.where(Knowledge.kind == kind)
        if tag is not None:
            base = base.where(Knowledge.tags.contains([tag]))

        if not query:
            result = await self._session.scalars(
                base.order_by(Knowledge.created_at.desc()).limit(limit)
            )
            return list(result)

        tsquery = func.websearch_to_tsquery("english", query)
        result = await self._session.scalars(
            base.where(Knowledge.search.op("@@")(tsquery))
            .order_by(func.ts_rank(Knowledge.search, tsquery).desc())
            .limit(limit)
        )
        hits = list(result)
        if hits:
            return hits

        terms = [t for t in query.split() if len(t) >= 3][:8]
        if not terms:
            return []
        matches = or_(
            *(
                col.ilike(f"%{term}%")
                for term in terms
                for col in (Knowledge.title, Knowledge.content)
            )
        )
        result = await self._session.scalars(
            base.where(matches).order_by(Knowledge.created_at.desc()).limit(limit)
        )
        return list(result)


class EventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, event: Event) -> Event:
        self._session.add(event)
        await self._session.flush()
        return event

    async def list_by_project(
        self,
        project_id: str,
        *,
        limit: int,
        before: datetime | None = None,
        types: list[str] | None = None,
    ) -> list[Event]:
        """Newest-first timeline page; ``before`` is the pagination cursor."""
        query = select(Event).where(Event.project_id == project_id)
        if before is not None:
            query = query.where(Event.created_at < before)
        if types:
            query = query.where(Event.type.in_(types))
        result = await self._session.scalars(
            query.order_by(Event.created_at.desc(), Event.id.desc()).limit(limit)
        )
        return list(result)


class SessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, agent_id: uuid.UUID) -> Session:
        record = Session(agent_id=agent_id)
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_open_for_agent(self, agent_id: uuid.UUID) -> Session | None:
        result = await self._session.scalars(
            select(Session)
            .where(Session.agent_id == agent_id, Session.ended_at.is_(None))
            .order_by(Session.started_at.desc())
        )
        return result.first()

    async def close(
        self, record: Session, reason: str, ended_at: datetime | None = None
    ) -> Session:
        record.ended_at = ended_at or utcnow()
        record.end_reason = reason
        await self._session.flush()
        return record
