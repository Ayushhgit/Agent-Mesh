"""Versioned API router. Milestone routers mount here under ``/api/v1``."""

from __future__ import annotations

from fastapi import APIRouter

from agentmesh.api.v1 import agents, events, knowledge, locks, projects, tasks

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(projects.router)
api_v1_router.include_router(agents.router)
api_v1_router.include_router(locks.router)
api_v1_router.include_router(events.router)
api_v1_router.include_router(tasks.router)
api_v1_router.include_router(knowledge.router)
