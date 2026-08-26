from __future__ import annotations

from fastapi import APIRouter, status

from agentmesh.api.deps import EventBusDep, SessionDep
from agentmesh.api.schemas.events import EventResponse, PublishEventRequest
from agentmesh.db.repositories import AgentRepository
from agentmesh.services.exceptions import ForbiddenError, NotFoundError

router = APIRouter(prefix="/events", tags=["events"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def publish_event(
    body: PublishEventRequest, session: SessionDep, events: EventBusDep
) -> EventResponse:
    """Publish a domain event (api.changed, tests.failed, ...).

    Persisted to the timeline and fanned out live to every subscriber of the
    project once the transaction commits.
    """
    agent = await AgentRepository(session).get(body.agent_id)
    if agent is None:
        raise NotFoundError(f"agent '{body.agent_id}' not found")
    if agent.project_id != body.project_id:
        raise ForbiddenError("agent does not belong to this project")

    event = await events.publish(
        type=body.type,
        project_id=body.project_id,
        agent_id=body.agent_id,
        payload=body.payload,
    )
    return EventResponse.model_validate(event)
