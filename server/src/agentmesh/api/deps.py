"""FastAPI dependency providers.

Everything stateful lives on ``app.state`` (installed by the lifespan), so
tests can swap in fakes by assigning to ``app.state`` — no patching required.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from agentmesh.config import Settings
from agentmesh.core.db import Database
from agentmesh.core.redis import RedisClient
from agentmesh.services.events import EventBus, flush_pending
from agentmesh.services.knowledge import KnowledgeService
from agentmesh.services.locks import LockService
from agentmesh.services.presence import PresenceStore
from agentmesh.services.registry import RegistryService
from agentmesh.services.tasks import TaskService
from agentmesh.services.world import WorldStateService


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.db


def get_redis(request: Request) -> RedisClient:
    return request.app.state.redis


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    db: Database = request.app.state.db
    async with db.session() as session:
        yield session
    # Reached only after a successful commit (the context manager re-raises
    # on rollback): fan out any events staged during the request.
    await flush_pending(session, request.app.state.redis)


SettingsDep = Annotated[Settings, Depends(get_settings)]
DatabaseDep = Annotated[Database, Depends(get_database)]
RedisDep = Annotated[RedisClient, Depends(get_redis)]
SessionDep = Annotated[AsyncSession, Depends(get_db_session)]


def get_event_bus(session: SessionDep, redis: RedisDep) -> EventBus:
    return EventBus(session, redis)


EventBusDep = Annotated[EventBus, Depends(get_event_bus)]


def get_registry_service(
    session: SessionDep, redis: RedisDep, settings: SettingsDep, events: EventBusDep
) -> RegistryService:
    presence = PresenceStore(redis, settings.presence)
    return RegistryService(session, presence, settings.presence, events)


RegistryDep = Annotated[RegistryService, Depends(get_registry_service)]


def get_lock_service(
    session: SessionDep, settings: SettingsDep, events: EventBusDep
) -> LockService:
    return LockService(session, settings.lock, events)


LockServiceDep = Annotated[LockService, Depends(get_lock_service)]


def get_task_service(session: SessionDep, events: EventBusDep) -> TaskService:
    return TaskService(session, events)


TaskServiceDep = Annotated[TaskService, Depends(get_task_service)]


def get_knowledge_service(session: SessionDep, events: EventBusDep) -> KnowledgeService:
    return KnowledgeService(session, events)


KnowledgeServiceDep = Annotated[KnowledgeService, Depends(get_knowledge_service)]


def get_world_service(
    session: SessionDep, redis: RedisDep, settings: SettingsDep
) -> WorldStateService:
    return WorldStateService(session, redis, settings)


WorldDep = Annotated[WorldStateService, Depends(get_world_service)]
