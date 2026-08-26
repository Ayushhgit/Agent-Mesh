"""Application factory and entry point."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from agentmesh import __version__
from agentmesh.api import ws
from agentmesh.api.v1 import health
from agentmesh.api.v1.router import api_v1_router
from agentmesh.config import Settings, get_settings
from agentmesh.core.db import Database
from agentmesh.core.logging import configure_logging
from agentmesh.core.redis import RedisClient
from agentmesh.services.exceptions import DomainError, ForbiddenError, NotFoundError
from agentmesh.services.lock_sweeper import LockSweeper
from agentmesh.services.reaper import PresenceReaper

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create and tear down process-wide resources.

    Startup does NOT fail if Postgres/Redis are unreachable — the coordinator
    comes up degraded and ``/readyz`` reports the truth. This lets services
    start in any order under Docker Compose and survive dependency restarts.
    """
    settings: Settings = app.state.settings
    db = Database(settings.database)
    redis = RedisClient(settings.redis)
    app.state.db = db
    app.state.redis = redis

    reaper = PresenceReaper(db, redis, settings.presence)
    sweeper = LockSweeper(db, redis, settings.lock)
    background_tasks = [
        asyncio.create_task(reaper.run_forever(), name="presence-reaper"),
        asyncio.create_task(sweeper.run_forever(), name="lock-sweeper"),
    ]

    logger.info(
        "agentmesh %s starting (env=%s, db=%s)",
        __version__,
        settings.environment,
        settings.database.safe_url,
    )
    try:
        yield
    finally:
        for task in background_tasks:
            task.cancel()
        for task in background_tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await redis.close()
        await db.dispose()
        logger.info("agentmesh stopped")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    app = FastAPI(
        title="AgentMesh Coordinator",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if not settings.is_production else None,
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.server.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(NotFoundError)
    async def not_found_handler(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": exc.message})

    @app.exception_handler(ForbiddenError)
    async def forbidden_handler(_: Request, exc: ForbiddenError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": exc.message})

    @app.exception_handler(DomainError)
    async def domain_error_handler(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": exc.message})

    app.include_router(health.router)
    app.include_router(api_v1_router)
    app.include_router(ws.router)
    return app


def run() -> None:
    """Console entry point: ``uv run agentmesh``."""
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "agentmesh.main:create_app",
        factory=True,
        host=settings.server.host,
        port=settings.server.port,
        reload=settings.environment == "development",
        log_config=None,  # logging is configured by create_app
    )
