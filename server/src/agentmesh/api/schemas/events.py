from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, field_validator

from agentmesh.api.schemas.agents import ProjectSlug
from agentmesh.domain import AGENT_PUBLISHABLE_EVENTS, EventType

MAX_PAYLOAD_BYTES = 32 * 1024


class PublishEventRequest(BaseModel):
    agent_id: uuid.UUID
    project_id: ProjectSlug
    type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("type")
    @classmethod
    def must_be_agent_publishable(cls, value: EventType) -> EventType:
        if value not in AGENT_PUBLISHABLE_EVENTS:
            raise ValueError(
                f"'{value}' is a coordinator lifecycle event; agents may publish: "
                + ", ".join(sorted(AGENT_PUBLISHABLE_EVENTS))
            )
        return value

    @field_validator("payload")
    @classmethod
    def payload_size_limit(cls, value: dict[str, Any]) -> dict[str, Any]:
        import json

        if len(json.dumps(value)) > MAX_PAYLOAD_BYTES:
            raise ValueError(f"payload exceeds {MAX_PAYLOAD_BYTES} bytes")
        return value


class EventResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    type: EventType
    project_id: str
    agent_id: uuid.UUID | None
    payload: dict[str, Any]
    created_at: datetime


class EventListResponse(BaseModel):
    events: list[EventResponse]
    # Pass as ?before= to fetch the next (older) page; null when exhausted.
    next_before: Annotated[datetime | None, Field()] = None
