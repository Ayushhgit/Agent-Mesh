"""World state: the aggregated snapshot of everything happening in a project.

Read model for the dashboard and for agents joining a project. Consumers
follow snapshot + delta: fetch the snapshot, then apply live WebSocket
events; on reconnect, refetch. ``generated_at`` marks the snapshot point.

Composes the existing services — registry (agents + presence overlay), lock
manager (grants + queues), event history — so aggregation logic lives in one
place and stays consistent with the per-resource endpoints.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agentmesh.config import Settings
from agentmesh.core.redis import RedisClient
from agentmesh.db.models import Event, Project, utcnow
from agentmesh.db.repositories import (
    AgentRepository,
    EventRepository,
    LockRepository,
    ProjectRepository,
)
from agentmesh.domain import AgentStatus
from agentmesh.services.exceptions import NotFoundError
from agentmesh.services.locks import LockService, ProjectLocksView
from agentmesh.services.presence import PresenceStore
from agentmesh.services.registry import AgentView, RegistryService
from agentmesh.services.tasks import TaskService, TaskView

RECENT_EVENTS_LIMIT = 20


@dataclass(slots=True)
class WorldState:
    project: Project
    generated_at: datetime
    agents: list[AgentView]
    presence: dict[AgentStatus, int]
    locks: ProjectLocksView
    tasks: list[TaskView]
    recent_events: list[Event]


@dataclass(slots=True)
class ProjectSummary:
    project: Project
    agents_total: int
    agents_alive: int
    locks_active: int


class WorldStateService:
    def __init__(self, session: AsyncSession, redis: RedisClient, settings: Settings) -> None:
        self._session = session
        self._projects = ProjectRepository(session)
        self._events = EventRepository(session)
        self._presence = PresenceStore(redis, settings.presence)
        self._registry = RegistryService(session, self._presence, settings.presence)
        self._locks = LockService(session, settings.lock)
        self._tasks = TaskService(session)

    async def snapshot(self, project_id: str) -> WorldState:
        project = await self._projects.get(project_id)
        if project is None:
            raise NotFoundError(f"project '{project_id}' not found")

        agents = await self._registry.list_agents(project_id)
        presence = dict.fromkeys(AgentStatus, 0)
        for view in agents:
            presence[view.effective_status] += 1

        return WorldState(
            project=project,
            generated_at=utcnow(),
            agents=agents,
            presence=presence,
            locks=await self._locks.list_project_locks(project_id),
            tasks=await self._tasks.list_tasks(project_id),
            recent_events=await self._events.list_by_project(
                project_id, limit=RECENT_EVENTS_LIMIT
            ),
        )

    async def project_summaries(self) -> list[ProjectSummary]:
        """Dashboard home: every project with headline counts."""
        projects = await self._projects.list_all()
        agent_repo = AgentRepository(self._session)
        lock_repo = LockRepository(self._session)
        now = utcnow()

        summaries: list[ProjectSummary] = []
        for project in projects:
            agents = await agent_repo.list_by_project(project.id)
            live = await self._presence.get_live([a.id for a in agents])
            active_locks = [
                lk
                for lk in await lock_repo.active_for_project(project.id)
                if lk.expires_at > now
            ]
            summaries.append(
                ProjectSummary(
                    project=project,
                    agents_total=len(agents),
                    agents_alive=sum(1 for v in live.values() if v is not None),
                    locks_active=len(active_locks),
                )
            )
        return summaries
