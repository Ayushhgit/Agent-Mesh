from __future__ import annotations

import asyncio
import time
import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from agentmesh.api.deps import DatabaseDep, LockServiceDep, SettingsDep
from agentmesh.api.schemas.locks import (
    AcquireLockRequest,
    AcquireLockResponse,
    LockActionRequest,
    LockResponse,
    RenewLockRequest,
    WaiterResponse,
)
from agentmesh.domain import WaiterStatus
from agentmesh.services.locks import LockService

router = APIRouter(prefix="/locks", tags=["locks"])


@router.post("/acquire")
async def acquire_lock(
    body: AcquireLockRequest, locks: LockServiceDep, response: Response
) -> AcquireLockResponse:
    """Acquire or queue for a lock.

    201 with the grant, or 202 with a waiter to poll. Conflicts with
    wait=false and would-be deadlocks return 409.
    """
    result = await locks.acquire(
        project_id=body.project_id,
        path=body.path,
        agent_id=body.agent_id,
        mode=body.mode,
        wait=body.wait,
        lease_seconds=body.lease_seconds,
    )
    response.status_code = (
        status.HTTP_201_CREATED if result.granted else status.HTTP_202_ACCEPTED
    )
    return AcquireLockResponse.from_result(result)


@router.post("/{lock_id}/release", status_code=status.HTTP_204_NO_CONTENT)
async def release_lock(
    lock_id: uuid.UUID, body: LockActionRequest, locks: LockServiceDep
) -> None:
    await locks.release(lock_id, body.agent_id)


@router.post("/{lock_id}/renew")
async def renew_lock(
    lock_id: uuid.UUID, body: RenewLockRequest, locks: LockServiceDep
) -> LockResponse:
    lock = await locks.renew(lock_id, body.agent_id, body.lease_seconds)
    return LockResponse.model_validate(lock)


@router.get("/waiters/{waiter_id}")
async def get_waiter(
    waiter_id: uuid.UUID,
    db: DatabaseDep,
    settings: SettingsDep,
    timeout_seconds: Annotated[float, Query(ge=0)] = 0,
) -> WaiterResponse:
    """Waiter status; with ``timeout_seconds`` long-polls until granted.

    Each poll uses a fresh short transaction so promotions from other
    requests become visible immediately.
    """
    timeout = min(timeout_seconds, settings.lock.max_wait_timeout_seconds)
    deadline = time.monotonic() + timeout
    while True:
        async with db.session() as session:
            view = await LockService(session, settings.lock).get_waiter(waiter_id)
        if view.waiter.status != WaiterStatus.WAITING or time.monotonic() >= deadline:
            return WaiterResponse.from_view(view)
        await asyncio.sleep(settings.lock.poll_interval_seconds)


@router.delete("/waiters/{waiter_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_wait(
    waiter_id: uuid.UUID, agent_id: uuid.UUID, locks: LockServiceDep
) -> None:
    """Leave the queue. ``agent_id`` must be the waiter's owner."""
    await locks.cancel_wait(waiter_id, agent_id)
