from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from agentmesh.api.schemas.agents import NameStr, ProjectSlug


class CreateProjectRequest(BaseModel):
    id: ProjectSlug
    name: NameStr


class ProjectResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    name: str
    created_at: datetime
