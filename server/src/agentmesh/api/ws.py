"""WebSocket gateway: live event streams for agents and the dashboard.

One connection per project: ``/api/v1/ws/projects/{project_id}``. The server
pushes every project event as a JSON frame (same shape as REST events).
Frames sent by the client are ignored — the socket exists to push, and
reading keeps disconnect detection prompt.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from agentmesh.db.repositories import ProjectRepository
from agentmesh.services.events import EventStream

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/ws")

# Application close codes (4000-4999 are reserved for private use).
CLOSE_UNKNOWN_PROJECT = 4004


@router.websocket("/projects/{project_id}")
async def project_event_stream(websocket: WebSocket, project_id: str) -> None:
    db = websocket.app.state.db
    async with db.session() as session:
        known = await ProjectRepository(session).get(project_id) is not None
    if not known:
        # Accept-then-close so the client sees the code instead of a 403.
        await websocket.accept()
        await websocket.close(code=CLOSE_UNKNOWN_PROJECT, reason="unknown project")
        return

    await websocket.accept()
    await websocket.send_json({"type": "stream.connected", "project_id": project_id})

    stream = EventStream(websocket.app.state.redis)
    async with stream.subscribe(project_id) as events:
        forward = asyncio.create_task(_forward(websocket, events))
        drain = asyncio.create_task(_drain(websocket))
        try:
            done, pending = await asyncio.wait(
                {forward, drain}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            for task in done:
                exc = task.exception()
                if exc is not None and not isinstance(exc, WebSocketDisconnect):
                    raise exc
        finally:
            logger.debug("ws stream closed for project %s", project_id)


async def _forward(websocket: WebSocket, events) -> None:
    async for event in events:
        await websocket.send_json(event)


async def _drain(websocket: WebSocket) -> None:
    while True:
        await websocket.receive_text()
