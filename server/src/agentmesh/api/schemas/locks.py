from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from agentmesh.api.schemas.agents import ProjectSlug
from agentmesh.domain import LockMode, WaiterStatus, normalize_path
from agentmesh.services.locks import AcquireResult, ProjectLocksView, WaiterView


class AcquireLockRequest(BaseModel):
    agent_id: uuid.UUID
    project_id: ProjectSlug
    path: Annotated[str, Field(min_length=1, max_length=500)]
    mode: LockMode = LockMode.EXCLUSIVE
    # wait=true queues FIFO on conflict; wait=false fails fast with 409.
    wait: bool = True
    lease_seconds: Annotated[int | None, Field(ge=1, le=24 * 3600)] = None

    @field_validator("path")
    @classmethod
    def canonicalize(cls, value: str) -> str:
        return normalize_path(value)


class LockActionRequest(BaseModel):
    agent_id: uuid.UUID


class RenewLockRequest(BaseModel):
    agent_id: uuid.UUID
    lease_seconds: Annotated[int | None, Field(ge=1, le=24 * 3600)] = None


class LockResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: str
    path: str
    agent_id: uuid.UUID
    mode: LockMode
    acquired_at: datetime
    expires_at: datetime


class WaiterResponse(BaseModel):
    id: uuid.UUID
    project_id: str
    path: str
    agent_id: uuid.UUID
    mode: LockMode
    status: WaiterStatus
    enqueued_at: datetime
    position: int | None = None
    lock: LockResponse | None = None

    @classmethod
    def from_view(cls, view: WaiterView) -> WaiterResponse:
        w = view.waiter
        return cls(
            id=w.id,
            project_id=w.project_id,
            path=w.path,
            agent_id=w.agent_id,
            mode=LockMode(w.mode),
            status=WaiterStatus(w.status),
            enqueued_at=w.enqueued_at,
            position=view.position,
            lock=LockResponse.model_validate(view.lock) if view.lock else None,
        )


class AcquireLockResponse(BaseModel):
    status: Literal["granted", "queued"]
    lock: LockResponse | None = None
    waiter_id: uuid.UUID | None = None
    position: int | None = None

    @classmethod
    def from_result(cls, result: AcquireResult) -> AcquireLockResponse:
        if result.granted:
            assert result.lock is not None
            return cls(status="granted", lock=LockResponse.model_validate(result.lock))
        assert result.waiter is not None
        return cls(status="queued", waiter_id=result.waiter.id, position=result.position)


class QueuedWaiterResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    path: str
    agent_id: uuid.UUID
    mode: LockMode
    enqueued_at: datetime


class ProjectLocksResponse(BaseModel):
    project_id: str
    locks: list[LockResponse]
    waiters: list[QueuedWaiterResponse]

    @classmethod
    def from_view(cls, project_id: str, view: ProjectLocksView) -> ProjectLocksResponse:
        return cls(
            project_id=project_id,
            locks=[LockResponse.model_validate(lk) for lk in view.locks],
            waiters=[QueuedWaiterResponse.model_validate(w) for w in view.waiters],
        )
