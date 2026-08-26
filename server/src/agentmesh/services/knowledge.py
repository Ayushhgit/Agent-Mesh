"""Semantic memory: shared, durable project knowledge.

Agents store decisions, API contracts, conventions, known bugs, TODOs, tech
debt and security concerns; every agent (and every future session) can query
them, so context stops living in one session's prompt window.

Entries are immutable — corrections create a new entry superseding the old
one. Search is PostgreSQL full-text (websearch syntax, rank-ordered) in v1;
the storage is laid out so a pgvector embedding column can be added next to
the tsvector without changing this service's interface.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from agentmesh.db.models import Knowledge
from agentmesh.db.repositories import AgentRepository, KnowledgeRepository, ProjectRepository
from agentmesh.domain import EventType, KnowledgeKind
from agentmesh.services.events import EventBus
from agentmesh.services.exceptions import ConflictError, NotFoundError

logger = logging.getLogger(__name__)


class KnowledgeService:
    def __init__(self, session: AsyncSession, events: EventBus | None = None) -> None:
        self._knowledge = KnowledgeRepository(session)
        self._projects = ProjectRepository(session)
        self._agents = AgentRepository(session)
        self._events = events

    async def store(
        self,
        *,
        project_id: str,
        kind: KnowledgeKind,
        title: str,
        content: str,
        tags: list[str],
        created_by: uuid.UUID | None,
        supersedes: uuid.UUID | None,
    ) -> Knowledge:
        if await self._projects.get(project_id) is None:
            raise NotFoundError(f"project '{project_id}' not found")
        if created_by is not None and await self._agents.get(created_by) is None:
            raise NotFoundError(f"agent '{created_by}' not found")

        old: Knowledge | None = None
        if supersedes is not None:
            old = await self._knowledge.get(supersedes)
            if old is None:
                raise NotFoundError(f"knowledge '{supersedes}' not found")
            if old.project_id != project_id:
                raise ConflictError("cannot supersede knowledge from another project")
            if old.superseded_by is not None:
                raise ConflictError("entry is already superseded; supersede its successor")

        entry = await self._knowledge.add(
            Knowledge(
                project_id=project_id,
                kind=kind,
                title=title,
                content=content,
                tags=tags,
                created_by=created_by,
            )
        )
        if old is not None:
            old.superseded_by = entry.id

        if self._events:
            await self._events.publish(
                type=EventType.KNOWLEDGE_ADDED,
                project_id=project_id,
                agent_id=created_by,
                payload={
                    "knowledge_id": str(entry.id),
                    "kind": kind,
                    "title": title,
                    **({"supersedes": str(supersedes)} if supersedes else {}),
                },
            )
        logger.info("knowledge stored: %s [%s] '%s'", entry.id, kind, title)
        return entry

    async def query(
        self,
        project_id: str,
        *,
        query: str | None = None,
        kind: str | None = None,
        tag: str | None = None,
        limit: int = 20,
        include_superseded: bool = False,
    ) -> list[Knowledge]:
        if await self._projects.get(project_id) is None:
            raise NotFoundError(f"project '{project_id}' not found")
        return await self._knowledge.search(
            project_id,
            query=query,
            kind=kind,
            tag=tag,
            limit=limit,
            include_superseded=include_superseded,
        )

    async def get(self, knowledge_id: uuid.UUID) -> Knowledge:
        entry = await self._knowledge.get(knowledge_id)
        if entry is None:
            raise NotFoundError(f"knowledge '{knowledge_id}' not found")
        return entry

    async def delete(self, knowledge_id: uuid.UUID) -> None:
        await self._knowledge.delete(await self.get(knowledge_id))
