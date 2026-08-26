from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field

from agentmesh.api.schemas.agents import ProjectSlug
from agentmesh.domain import TaskStatus
from agentmesh.services.tasks import TaskView


class CreateTaskRequest(BaseModel):
    project_id: ProjectSlug
    title: Annotated[str, Field(min_length=1, max_length=300)]
    description: Annotated[str, Field(max_length=10_000)] = ""
    priority: Annotated[int, Field(ge=-100, le=100)] = 0
    depends_on: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    created_by: uuid.UUID | None = None


class TaskActionRequest(BaseModel):
    agent_id: uuid.UUID
    # complete: result summary; fail: reason. Ignored elsewhere.
    summary: Annotated[str | None, Field(max_length=10_000)] = None


class ClaimNextRequest(BaseModel):
    project_id: ProjectSlug
    agent_id: uuid.UUID


class TaskResponse(BaseModel):
    id: uuid.UUID
    project_id: str
    title: str
    description: str
    status: TaskStatus
    blocked: bool
    priority: int
    depends_on: list[uuid.UUID]
    waiting_on: list[uuid.UUID]
    created_by: uuid.UUID | None
    assigned_to: uuid.UUID | None
    summary: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def from_view(cls, view: TaskView) -> TaskResponse:
        t = view.task
        return cls(
            id=t.id,
            project_id=t.project_id,
            title=t.title,
            description=t.description,
            status=TaskStatus(t.status),
            blocked=view.blocked,
            priority=t.priority,
            depends_on=view.depends_on,
            waiting_on=view.waiting_on,
            created_by=t.created_by,
            assigned_to=t.assigned_to,
            summary=t.summary,
            created_at=t.created_at,
            started_at=t.started_at,
            finished_at=t.finished_at,
        )


class ClaimNextResponse(BaseModel):
    task: TaskResponse | None
    # Distinguishes "nothing to do" from "work exists but is blocked".
    blocked_tasks: int = 0


class WaitForWorkResponse(BaseModel):
    """One signal from a long-poll: work to claim, a message, or nothing."""

    status: str  # "task_available" | "message" | "timeout"
    tasks: list[TaskResponse] = []
    event: dict | None = None
