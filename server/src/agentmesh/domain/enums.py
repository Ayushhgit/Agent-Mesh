"""Domain enumerations shared across services, schemas, and storage.

Stored as plain strings in the database (no native PG enums) so adding a
member never requires a migration.
"""

from __future__ import annotations

from enum import StrEnum


class AgentStatus(StrEnum):
    """Status an agent reports about itself.

    ``OFFLINE`` is special: it is assigned by the coordinator (graceful
    disconnect or reaper), never reported via heartbeat.
    """

    ONLINE = "online"
    IDLE = "idle"
    BUSY = "busy"
    WAITING = "waiting"
    OFFLINE = "offline"


class TaskStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class KnowledgeKind(StrEnum):
    DECISION = "decision"
    API_CONTRACT = "api_contract"
    CONVENTION = "convention"
    KNOWN_BUG = "known_bug"
    TODO = "todo"
    TECH_DEBT = "tech_debt"
    SECURITY = "security"
    NOTE = "note"


class LockMode(StrEnum):
    EXCLUSIVE = "exclusive"
    SHARED = "shared"


class LockReleaseReason(StrEnum):
    RELEASED = "released"  # holder called release
    EXPIRED = "expired"  # lease ran out
    DISCONNECTED = "disconnected"  # holder left or was reaped


class WaiterStatus(StrEnum):
    WAITING = "waiting"
    GRANTED = "granted"
    CANCELLED = "cancelled"


class EventType(StrEnum):
    """Catalog of coordination events.

    Lifecycle events (agent.*, file.*) are emitted only by the coordinator;
    domain events (the rest) are published by agents to notify each other.
    """

    # lifecycle — coordinator only
    AGENT_JOINED = "agent.joined"
    AGENT_DISCONNECTED = "agent.disconnected"
    AGENT_REVIVED = "agent.revived"
    FILE_LOCKED = "file.locked"
    FILE_UNLOCKED = "file.unlocked"
    FILE_LOCK_QUEUED = "file.lock_queued"
    KNOWLEDGE_ADDED = "knowledge.added"
    # scheduler lifecycle — coordinator only
    TASK_CREATED = "task.created"
    TASK_READY = "task.ready"
    TASK_RELEASED = "task.released"
    TASK_CANCELLED = "task.cancelled"
    # domain — published by agents (also emitted by the scheduler)
    TASK_STARTED = "task.started"
    TASK_FINISHED = "task.finished"
    TASK_FAILED = "task.failed"
    API_CHANGED = "api.changed"
    SCHEMA_CHANGED = "schema.changed"
    DOCS_UPDATED = "docs.updated"
    TESTS_PASSED = "tests.passed"
    TESTS_FAILED = "tests.failed"
    SECURITY_ISSUE = "security.issue"
    MESSAGE_BROADCAST = "message.broadcast"


# Types agents may publish through POST /events; the rest are reserved for
# the coordinator's own state transitions.
AGENT_PUBLISHABLE_EVENTS = frozenset(
    {
        EventType.TASK_STARTED,
        EventType.TASK_FINISHED,
        EventType.TASK_FAILED,
        EventType.API_CHANGED,
        EventType.SCHEMA_CHANGED,
        EventType.DOCS_UPDATED,
        EventType.TESTS_PASSED,
        EventType.TESTS_FAILED,
        EventType.SECURITY_ISSUE,
        EventType.MESSAGE_BROADCAST,
    }
)


class AgentTool(StrEnum):
    """Known coding tools. ``OTHER`` keeps the registry open to new tools."""

    CLAUDE_CODE = "claude-code"
    KIRO_CLI = "kiro-cli"
    KIRO_IDE = "kiro-ide"
    CODEX_CLI = "codex-cli"
    CURSOR = "cursor"
    GEMINI_CLI = "gemini-cli"
    OPENHANDS = "openhands"
    ANTIGRAVITY = "antigravity"
    OPENCODE = "opencode"
    VSCODE = "vscode"
    VISUAL_STUDIO = "visual-studio"
    WINDSURF = "windsurf"
    OTHER = "other"
