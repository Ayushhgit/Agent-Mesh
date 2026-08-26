from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from agentmesh.api.deps import KnowledgeServiceDep
from agentmesh.api.schemas.knowledge import KnowledgeResponse, StoreKnowledgeRequest

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def store_knowledge(
    body: StoreKnowledgeRequest, knowledge: KnowledgeServiceDep
) -> KnowledgeResponse:
    """Add to the project's shared memory; ``supersedes`` replaces an entry."""
    entry = await knowledge.store(
        project_id=body.project_id,
        kind=body.kind,
        title=body.title,
        content=body.content,
        tags=body.tags,
        created_by=body.created_by,
        supersedes=body.supersedes,
    )
    return KnowledgeResponse.model_validate(entry)


@router.get("/{knowledge_id}")
async def get_knowledge(
    knowledge_id: uuid.UUID, knowledge: KnowledgeServiceDep
) -> KnowledgeResponse:
    return KnowledgeResponse.model_validate(await knowledge.get(knowledge_id))


@router.delete("/{knowledge_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_knowledge(
    knowledge_id: uuid.UUID, knowledge: KnowledgeServiceDep
) -> None:
    await knowledge.delete(knowledge_id)
