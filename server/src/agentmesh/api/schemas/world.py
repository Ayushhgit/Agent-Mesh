from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from agentmesh.api.schemas.agents import AgentResponse
from agentmesh.api.schemas.events import EventResponse
from agentmesh.api.schemas.locks import LockResponse, QueuedWaiterResponse
from agentmesh.api.schemas.projects import ProjectResponse
from agentmesh.api.schemas.tasks import TaskResponse
from agentmesh.domain import AgentStatus
from agentmesh.services.world import ProjectSummary, WorldState


class PresenceCounts(BaseModel):
    counts: dict[AgentStatus, int]
    total: int


class WorldStateResponse(BaseModel):
    """Everything the dashboard needs in one call. Tasks and dependencies
    join this shape in Milestone 8."""

    project: ProjectResponse
    generated_at: datetime
    agents: list[AgentResponse]
    presence: PresenceCounts
    locks: list[LockResponse]
    lock_waiters: list[QueuedWaiterResponse]
    tasks: list[TaskResponse]
    recent_events: list[EventResponse]

    @classmethod
    def from_state(cls, state: WorldState) -> WorldStateResponse:
        return cls(
            project=ProjectResponse.model_validate(state.project),
            generated_at=state.generated_at,
            agents=[AgentResponse.from_view(v) for v in state.agents],
            presence=PresenceCounts(
                counts=state.presence, total=sum(state.presence.values())
            ),
            locks=[LockResponse.model_validate(lk) for lk in state.locks.locks],
            lock_waiters=[
                QueuedWaiterResponse.model_validate(w) for w in state.locks.waiters
            ],
            tasks=[TaskResponse.from_view(v) for v in state.tasks],
            recent_events=[EventResponse.model_validate(e) for e in state.recent_events],
        )


class ProjectSummaryResponse(BaseModel):
    id: str
    name: str
    created_at: datetime
    agents_total: int
    agents_alive: int
    locks_active: int

    @classmethod
    def from_summary(cls, summary: ProjectSummary) -> ProjectSummaryResponse:
        return cls(
            id=summary.project.id,
            name=summary.project.name,
            created_at=summary.project.created_at,
            agents_total=summary.agents_total,
            agents_alive=summary.agents_alive,
            locks_active=summary.locks_active,
        )
