from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from agentmesh.api.deps import TaskServiceDep
from agentmesh.api.schemas.tasks import (
    ClaimNextRequest,
    ClaimNextResponse,
    CreateTaskRequest,
    TaskActionRequest,
    TaskResponse,
)
from agentmesh.domain import TaskStatus

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_task(body: CreateTaskRequest, tasks: TaskServiceDep) -> TaskResponse:
    """Add work to the shared queue, optionally behind dependencies."""
    view = await tasks.create(
        project_id=body.project_id,
        title=body.title,
        description=body.description,
        priority=body.priority,
        depends_on=body.depends_on,
        created_by=body.created_by,
    )
    return TaskResponse.from_view(view)


@router.post("/claim-next")
async def claim_next(body: ClaimNextRequest, tasks: TaskServiceDep) -> ClaimNextResponse:
    """Atomically claim the highest-priority ready task, if any."""
    view = await tasks.claim_next(body.project_id, body.agent_id)
    if view is not None:
        return ClaimNextResponse(task=TaskResponse.from_view(view))
    blocked = [
        v
        for v in await tasks.list_tasks(body.project_id, TaskStatus.TODO)
        if v.blocked
    ]
    return ClaimNextResponse(task=None, blocked_tasks=len(blocked))


@router.get("/{task_id}")
async def get_task(task_id: uuid.UUID, tasks: TaskServiceDep) -> TaskResponse:
    return TaskResponse.from_view(await tasks.get_task(task_id))


@router.post("/{task_id}/claim")
async def claim_task(
    task_id: uuid.UUID, body: TaskActionRequest, tasks: TaskServiceDep
) -> TaskResponse:
    """Claim a specific task (also how a failed task is retried)."""
    return TaskResponse.from_view(await tasks.claim(task_id, body.agent_id))


@router.post("/{task_id}/complete")
async def complete_task(
    task_id: uuid.UUID, body: TaskActionRequest, tasks: TaskServiceDep
) -> TaskResponse:
    """Finish a task; dependents that become unblocked get task.ready."""
    return TaskResponse.from_view(
        await tasks.complete(task_id, body.agent_id, body.summary)
    )


@router.post("/{task_id}/fail")
async def fail_task(
    task_id: uuid.UUID, body: TaskActionRequest, tasks: TaskServiceDep
) -> TaskResponse:
    return TaskResponse.from_view(await tasks.fail(task_id, body.agent_id, body.summary))


@router.post("/{task_id}/release")
async def release_task(
    task_id: uuid.UUID, body: TaskActionRequest, tasks: TaskServiceDep
) -> TaskResponse:
    """Hand a claimed task back to the queue."""
    return TaskResponse.from_view(await tasks.release(task_id, body.agent_id))


@router.post("/{task_id}/cancel")
async def cancel_task(
    task_id: uuid.UUID, body: TaskActionRequest, tasks: TaskServiceDep
) -> TaskResponse:
    return TaskResponse.from_view(await tasks.cancel(task_id, body.agent_id))
