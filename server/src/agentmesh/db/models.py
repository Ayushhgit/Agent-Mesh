"""ORM models. Each service owns its tables; Milestone 2 owns these three."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Computed, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agentmesh.db.base import Base
from agentmesh.domain import AgentStatus


def utcnow() -> datetime:
    return datetime.now(UTC)


class Project(Base):
    __tablename__ = "projects"

    # Human-chosen slug from .agent/config.yaml (e.g. "demo-project").
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    agents: Mapped[list[Agent]] = relationship(back_populates="project")


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    tool: Mapped[str] = mapped_column(String(50))
    capabilities: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # Last self-reported status; effective status also considers Redis liveness.
    status: Mapped[str] = mapped_column(String(16), default=AgentStatus.ONLINE)
    current_task: Mapped[str | None] = mapped_column(Text, default=None)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="agents")
    sessions: Mapped[list[Session]] = relationship(back_populates="agent")

    __table_args__ = (
        # The reaper repeatedly asks "which agents are not offline?".
        Index("ix_agents_status", "status"),
    )


class Lock(Base):
    """One grant of a lock on a path. Shared locks = several active rows."""

    __tablename__ = "locks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(500))
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(10))
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    release_reason: Mapped[str | None] = mapped_column(String(20), default=None)

    __table_args__ = (
        # Conflict checks scan active grants per path; released rows are history.
        Index("ix_locks_project_path", "project_id", "path"),
        Index(
            "ix_locks_active",
            "project_id",
            "path",
            postgresql_where=text("released_at IS NULL"),
        ),
    )


class LockWaiter(Base):
    """FIFO queue entry for a contended path."""

    __tablename__ = "lock_waiters"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(500))
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(10))
    lease_seconds: Mapped[int] = mapped_column(default=300)
    enqueued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    status: Mapped[str] = mapped_column(String(16), default="waiting")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    granted_lock_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("locks.id", ondelete="SET NULL"), default=None
    )

    __table_args__ = (
        Index(
            "ix_lock_waiters_queue",
            "project_id",
            "path",
            "enqueued_at",
            postgresql_where=text("status = 'waiting'"),
        ),
    )


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="todo")
    # Higher wins; ties broken FIFO by created_at.
    priority: Mapped[int] = mapped_column(default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL"), default=None
    )
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL"), default=None, index=True
    )
    # Result summary (done) or failure reason (failed).
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    __table_args__ = (
        # The scheduler's hot query: claimable work per project.
        Index("ix_tasks_project_status_priority", "project_id", "status", "priority"),
    )


class TaskDependency(Base):
    """Edge: ``task`` cannot start until ``depends_on`` is done.

    Dependencies are declared only at task creation, so a new task can never
    be depended upon yet — cycles are structurally impossible.
    """

    __tablename__ = "task_dependencies"

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    depends_on_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )


class Knowledge(Base):
    """Shared project memory: decisions, contracts, conventions, issues.

    Entries are never mutated — a correction stores a new entry that
    supersedes the old one, keeping history queryable. Search is PostgreSQL
    full-text for v1; a pgvector embedding column can be added alongside
    ``search`` later without touching this API.
    """

    __tablename__ = "knowledge"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(30), index=True)
    title: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL"), default=None
    )
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    search: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', title || ' ' || content)", persisted=True),
    )

    __table_args__ = (
        Index("ix_knowledge_search", "search", postgresql_using="gin"),
    )


class Event(Base):
    """Durable event history; live fan-out goes through Redis pub/sub."""

    __tablename__ = "events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    # Actor, when the event has one. SET NULL keeps history past agent deletion.
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL"), default=None
    )
    type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        # The timeline query: newest events for a project, optionally by type.
        Index("ix_events_project_created", "project_id", "created_at"),
    )


class Session(Base):
    """One connected stint of an agent. Reaper or disconnect closes it."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # How the session ended: "disconnect" (graceful) or "expired" (reaper).
    end_reason: Mapped[str | None] = mapped_column(String(20), default=None)

    agent: Mapped[Agent] = relationship(back_populates="sessions")
