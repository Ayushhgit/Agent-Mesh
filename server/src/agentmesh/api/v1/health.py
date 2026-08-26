from __future__ import annotations

import asyncio

from fastapi import APIRouter, Response, status

from agentmesh import __version__
from agentmesh.api.deps import DatabaseDep, RedisDep
from agentmesh.api.schemas.health import LivenessResponse, ReadinessResponse

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def liveness() -> LivenessResponse:
    """Process is up. No dependency checks — used by container orchestrators."""
    return LivenessResponse(version=__version__)


@router.get(
    "/readyz",
    response_model=ReadinessResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def readiness(db: DatabaseDep, redis: RedisDep, response: Response) -> ReadinessResponse:
    """Dependencies are reachable. 503 while any backing service is down."""
    db_ok, redis_ok = await asyncio.gather(db.ping(), redis.ping())
    ready = db_ok and redis_ok
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ready" if ready else "degraded",
        database="ok" if db_ok else "down",
        redis="ok" if redis_ok else "down",
    )
