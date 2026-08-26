from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from agentmesh.api.deps import (
    KnowledgeServiceDep,
    LockServiceDep,
    RegistryDep,
    SessionDep,
    TaskServiceDep,
    WorldDep,
)
from agentmesh.api.schemas.agents import AgentResponse, PresenceSummaryResponse
from agentmesh.api.schemas.events import EventListResponse, EventResponse
from agentmesh.api.schemas.knowledge import KnowledgeListResponse, KnowledgeResponse
from agentmesh.api.schemas.locks import ProjectLocksResponse
from agentmesh.api.schemas.projects import CreateProjectRequest, ProjectResponse
from agentmesh.api.schemas.tasks import TaskResponse
from agentmesh.api.schemas.world import ProjectSummaryResponse, WorldStateResponse
from agentmesh.db.repositories import EventRepository, ProjectRepository
from agentmesh.services.exceptions import NotFoundError

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_project(body: CreateProjectRequest, session: SessionDep) -> ProjectResponse:
    """Idempotent: registering an existing id returns it unchanged."""
    project = await ProjectRepository(session).get_or_create(body.id, body.name)
    return ProjectResponse.model_validate(project)


@router.get("")
async def list_projects(world: WorldDep) -> list[ProjectSummaryResponse]:
    """All projects with headline counts — the dashboard home view."""
    summaries = await world.project_summaries()
    return [ProjectSummaryResponse.from_summary(s) for s in summaries]


@router.get("/{project_id}/state")
async def get_world_state(project_id: str, world: WorldDep) -> WorldStateResponse:
    """Aggregated snapshot: agents, presence, locks, queues, recent events.

    Consumers apply live WebSocket events on top and refetch on reconnect.
    """
    return WorldStateResponse.from_state(await world.snapshot(project_id))


@router.get("/{project_id}")
async def get_project(project_id: str, session: SessionDep) -> ProjectResponse:
    project = await ProjectRepository(session).get(project_id)
    if project is None:
        raise NotFoundError(f"project '{project_id}' not found")
    return ProjectResponse.model_validate(project)


@router.get("/{project_id}/agents")
async def list_project_agents(project_id: str, registry: RegistryDep) -> list[AgentResponse]:
    views = await registry.list_agents(project_id)
    return [AgentResponse.from_view(v) for v in views]


@router.get("/{project_id}/locks")
async def list_project_locks(
    project_id: str, session: SessionDep, locks: LockServiceDep
) -> ProjectLocksResponse:
    """Active grants and queued waiters for the project."""
    if await ProjectRepository(session).get(project_id) is None:
        raise NotFoundError(f"project '{project_id}' not found")
    view = await locks.list_project_locks(project_id)
    return ProjectLocksResponse.from_view(project_id, view)


@router.get("/{project_id}/tasks")
async def list_project_tasks(
    project_id: str,
    tasks: TaskServiceDep,
    status: str | None = None,
) -> list[TaskResponse]:
    """Project task board, priority-ordered; blocked state included."""
    views = await tasks.list_tasks(project_id, status)
    return [TaskResponse.from_view(v) for v in views]


@router.get("/{project_id}/knowledge")
async def query_knowledge(
    project_id: str,
    knowledge: KnowledgeServiceDep,
    query: str | None = None,
    kind: str | None = None,
    tag: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    include_superseded: bool = False,
) -> KnowledgeListResponse:
    """Search shared memory (full-text, rank-ordered); recency without query."""
    entries = await knowledge.query(
        project_id,
        query=query,
        kind=kind,
        tag=tag,
        limit=limit,
        include_superseded=include_superseded,
    )
    return KnowledgeListResponse(
        entries=[KnowledgeResponse.model_validate(e) for e in entries]
    )


@router.get("/{project_id}/events")
async def list_project_events(
    project_id: str,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[datetime | None, Query()] = None,
    types: Annotated[list[str] | None, Query()] = None,
) -> EventListResponse:
    """Newest-first event timeline; page older history with ``before``."""
    if await ProjectRepository(session).get(project_id) is None:
        raise NotFoundError(f"project '{project_id}' not found")
    rows = await EventRepository(session).list_by_project(
        project_id, limit=limit, before=before, types=types
    )
    return EventListResponse(
        events=[EventResponse.model_validate(e) for e in rows],
        next_before=rows[-1].created_at if len(rows) == limit else None,
    )


@router.get("/{project_id}/presence")
async def presence_summary(project_id: str, registry: RegistryDep) -> PresenceSummaryResponse:
    counts = await registry.presence_summary(project_id)
    return PresenceSummaryResponse(
        project_id=project_id, counts=counts, total=sum(counts.values())
    )
