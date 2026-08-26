from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from agentmesh.api.deps import (
    DatabaseDep,
    LockServiceDep,
    RedisDep,
    RegistryDep,
    SettingsDep,
    TaskServiceDep,
)
from agentmesh.api.schemas.agents import (
    AgentResponse,
    HeartbeatRequest,
    RegisterAgentRequest,
    RegistrationResponse,
)
from agentmesh.api.schemas.tasks import TaskResponse, WaitForWorkResponse
from agentmesh.core.db import Database
from agentmesh.db.repositories import AgentRepository, EventRepository
from agentmesh.domain import EventType, LockReleaseReason, TaskStatus
from agentmesh.services.events import EventStream, serialize_event
from agentmesh.services.exceptions import NotFoundError
from agentmesh.services.tasks import TaskService

router = APIRouter(prefix="/agents", tags=["agents"])


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register_agent(
    body: RegisterAgentRequest, registry: RegistryDep
) -> RegistrationResponse:
    """Join the mesh. Returns the agent identity and heartbeat contract."""
    result = await registry.register(
        project_id=body.project_id,
        project_name=body.project_name,
        name=body.name,
        tool=body.tool,
        capabilities=body.capabilities,
    )
    return RegistrationResponse.from_result(result)


@router.post("/{agent_id}/heartbeat")
async def heartbeat(
    agent_id: uuid.UUID, body: HeartbeatRequest, registry: RegistryDep
) -> AgentResponse:
    """Prove liveness and report status/task/ETA. Revives reaped agents."""
    view = await registry.heartbeat(
        agent_id,
        status=body.status,
        current_task=body.current_task,
        eta_seconds=body.eta_seconds,
    )
    return AgentResponse.from_view(view)


@router.post("/{agent_id}/disconnect", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    agent_id: uuid.UUID,
    registry: RegistryDep,
    locks: LockServiceDep,
    tasks: TaskServiceDep,
) -> None:
    """Graceful goodbye: closes the session, clears presence, frees locks
    and returns in-progress tasks to the queue."""
    await registry.disconnect(agent_id)
    await locks.release_all_for_agent(agent_id, LockReleaseReason.DISCONNECTED)
    await tasks.release_all_for_agent(agent_id)


@router.get("/{agent_id}")
async def get_agent(agent_id: uuid.UUID, registry: RegistryDep) -> AgentResponse:
    return AgentResponse.from_view(await registry.get_agent(agent_id))


# Live events that mean "re-check the queue" vs "deliver directly".
_TASK_SIGNALS = {
    EventType.TASK_CREATED.value,
    EventType.TASK_READY.value,
    EventType.TASK_RELEASED.value,
}


async def _claimable_tasks(db: Database, project_id: str) -> list[TaskResponse]:
    async with db.session() as session:
        views = await TaskService(session).list_tasks(project_id, TaskStatus.TODO)
    return [TaskResponse.from_view(v) for v in views if not v.blocked][:10]


async def _missed_broadcasts(
    db: Database, project_id: str, agent_id: uuid.UUID, since: datetime
) -> dict | None:
    async with db.session() as session:
        events = await EventRepository(session).list_by_project(
            project_id, limit=20, types=[EventType.MESSAGE_BROADCAST]
        )
    for event in reversed(events):  # oldest first
        if event.created_at > since and event.agent_id != agent_id:
            return serialize_event(event)
    return None


@router.get("/{agent_id}/wait-for-work")
async def wait_for_work(
    agent_id: uuid.UUID,
    db: DatabaseDep,
    redis: RedisDep,
    settings: SettingsDep,
    timeout_seconds: Annotated[float, Query(ge=0)] = 60,
    since: Annotated[datetime | None, Query()] = None,
) -> WaitForWorkResponse:
    """Block until there is something for this agent to do.

    Returns as soon as a claimable task exists (or appears), or another
    agent broadcasts a message — otherwise ``timeout`` after the deadline.
    ``since`` catches broadcasts sent while the agent was busy elsewhere.
    Worker loops call this instead of polling the queue.
    """
    async with db.session() as session:
        agent = await AgentRepository(session).get(agent_id)
        if agent is None:
            raise NotFoundError(f"agent '{agent_id}' not found")
        project_id = agent.project_id

    timeout = min(timeout_seconds, settings.lock.max_wait_timeout_seconds)
    deadline = time.monotonic() + timeout

    stream = EventStream(redis)
    # Subscribe before the initial checks so nothing lands in the gap.
    async with stream.subscribe(project_id) as events:
        tasks = await _claimable_tasks(db, project_id)
        if tasks:
            return WaitForWorkResponse(status="task_available", tasks=tasks)
        if since is not None:
            missed = await _missed_broadcasts(db, project_id, agent_id, since)
            if missed is not None:
                return WaitForWorkResponse(status="message", event=missed)

        while (remaining := deadline - time.monotonic()) > 0:
            try:
                event = await asyncio.wait_for(anext(events), remaining)
            except (TimeoutError, StopAsyncIteration):
                break
            if (
                event["type"] == EventType.MESSAGE_BROADCAST
                and event["agent_id"] != str(agent_id)
            ):
                return WaitForWorkResponse(status="message", event=event)
            if event["type"] in _TASK_SIGNALS:
                tasks = await _claimable_tasks(db, project_id)
                if tasks:
                    return WaitForWorkResponse(status="task_available", tasks=tasks)

    return WaitForWorkResponse(status="timeout")
