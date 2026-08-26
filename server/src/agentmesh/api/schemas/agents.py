from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, field_validator

from agentmesh.domain import AgentStatus
from agentmesh.services.registry import AgentView, RegistrationResult

NameStr = Annotated[str, Field(min_length=1, max_length=200)]
ProjectSlug = Annotated[
    str, Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9._-]*$")
]


class RegisterAgentRequest(BaseModel):
    project_id: ProjectSlug
    project_name: NameStr | None = None
    name: NameStr
    tool: Annotated[str, Field(min_length=1, max_length=50)]
    capabilities: list[Annotated[str, Field(max_length=100)]] = Field(
        default_factory=list, max_length=50
    )


class HeartbeatRequest(BaseModel):
    status: AgentStatus = AgentStatus.ONLINE
    current_task: Annotated[str | None, Field(max_length=2000)] = None
    eta_seconds: Annotated[int | None, Field(ge=0, le=7 * 24 * 3600)] = None

    @field_validator("status")
    @classmethod
    def status_must_be_live(cls, value: AgentStatus) -> AgentStatus:
        # Offline is assigned by the coordinator (disconnect/reaper), never
        # self-reported: a heartbeat is by definition proof of life.
        if value == AgentStatus.OFFLINE:
            raise ValueError("agents cannot report 'offline'; call disconnect instead")
        return value


class AgentResponse(BaseModel):
    id: uuid.UUID
    project_id: str
    name: str
    tool: str
    capabilities: list[str]
    status: AgentStatus
    alive: bool
    current_task: str | None
    eta_seconds: int | None
    registered_at: datetime
    last_seen_at: datetime

    @classmethod
    def from_view(cls, view: AgentView) -> AgentResponse:
        a = view.agent
        return cls(
            id=a.id,
            project_id=a.project_id,
            name=a.name,
            tool=a.tool,
            capabilities=a.capabilities,
            status=view.effective_status,
            alive=view.alive,
            current_task=a.current_task,
            eta_seconds=view.eta_seconds,
            registered_at=a.registered_at,
            last_seen_at=a.last_seen_at,
        )


class RegistrationResponse(BaseModel):
    agent: AgentResponse
    session_id: uuid.UUID
    heartbeat_interval_seconds: int
    presence_ttl_seconds: int

    @classmethod
    def from_result(cls, result: RegistrationResult) -> RegistrationResponse:
        view = AgentView(
            agent=result.agent,
            effective_status=AgentStatus(result.agent.status),
            alive=True,
            eta_seconds=None,
        )
        return cls(
            agent=AgentResponse.from_view(view),
            session_id=result.session.id,
            heartbeat_interval_seconds=result.heartbeat_interval_seconds,
            presence_ttl_seconds=result.presence_ttl_seconds,
        )


class PresenceSummaryResponse(BaseModel):
    project_id: str
    counts: dict[AgentStatus, int]
    total: int
