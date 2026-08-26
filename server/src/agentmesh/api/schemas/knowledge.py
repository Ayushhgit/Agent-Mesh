from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field

from agentmesh.api.schemas.agents import ProjectSlug
from agentmesh.domain import KnowledgeKind


class StoreKnowledgeRequest(BaseModel):
    project_id: ProjectSlug
    kind: KnowledgeKind
    title: Annotated[str, Field(min_length=1, max_length=300)]
    content: Annotated[str, Field(min_length=1, max_length=50_000)]
    tags: list[Annotated[str, Field(min_length=1, max_length=50)]] = Field(
        default_factory=list, max_length=20
    )
    created_by: uuid.UUID | None = None
    # Entry this one replaces (corrections create, never mutate).
    supersedes: uuid.UUID | None = None


class KnowledgeResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: str
    kind: KnowledgeKind
    title: str
    content: str
    tags: list[str]
    created_by: uuid.UUID | None
    superseded_by: uuid.UUID | None
    created_at: datetime


class KnowledgeListResponse(BaseModel):
    entries: list[KnowledgeResponse]
