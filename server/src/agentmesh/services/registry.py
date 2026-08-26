"""Agent registry: registration, heartbeats, presence, sessions."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agentmesh.config import PresenceSettings
from agentmesh.db.models import Agent, Session, utcnow
from agentmesh.db.repositories import AgentRepository, ProjectRepository, SessionRepository
from agentmesh.domain import AgentStatus, EventType
from agentmesh.services.events import EventBus
from agentmesh.services.exceptions import NotFoundError
from agentmesh.services.presence import PresenceStore

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AgentView:
    """An agent as the outside world sees it: stored state + live overlay."""

    agent: Agent
    effective_status: AgentStatus
    alive: bool
    eta_seconds: int | None


@dataclass(slots=True)
class RegistrationResult:
    agent: Agent
    session: Session
    heartbeat_interval_seconds: int
    presence_ttl_seconds: int


class RegistryService:
    """One instance per request; holds the request's DB session."""

    def __init__(
        self,
        session: AsyncSession,
        presence: PresenceStore,
        settings: PresenceSettings,
        events: EventBus | None = None,
    ) -> None:
        self._projects = ProjectRepository(session)
        self._agents = AgentRepository(session)
        self._sessions = SessionRepository(session)
        self._presence = presence
        self._settings = settings
        self._events = events

    # -- commands ---------------------------------------------------------

    async def register(
        self,
        *,
        project_id: str,
        project_name: str | None,
        name: str,
        tool: str,
        capabilities: list[str],
    ) -> RegistrationResult:
        await self._projects.get_or_create(project_id, project_name)
        agent = await self._agents.add(
            Agent(
                project_id=project_id,
                name=name,
                tool=tool,
                capabilities=capabilities,
                status=AgentStatus.ONLINE,
            )
        )
        session = await self._sessions.add(agent.id)
        await self._presence.beat(agent.id, self._payload(agent, eta_seconds=None))
        if self._events:
            await self._events.publish(
                type=EventType.AGENT_JOINED,
                project_id=project_id,
                agent_id=agent.id,
                payload={"name": name, "tool": tool},
            )
        logger.info("agent registered: %s (%s) in project %s", agent.name, agent.id, project_id)
        return RegistrationResult(
            agent=agent,
            session=session,
            heartbeat_interval_seconds=self._settings.heartbeat_interval_seconds,
            presence_ttl_seconds=self._settings.ttl_seconds,
        )

    async def heartbeat(
        self,
        agent_id: uuid.UUID,
        *,
        status: AgentStatus,
        current_task: str | None,
        eta_seconds: int | None,
    ) -> AgentView:
        agent = await self._get_agent(agent_id)

        # A heartbeat from an agent the reaper declared offline is a revival:
        # the agent was alive all along (network blip) or restarted mid-task.
        revived = agent.status == AgentStatus.OFFLINE
        agent.status = status
        agent.current_task = current_task
        agent.last_seen_at = utcnow()
        if revived:
            if await self._sessions.get_open_for_agent(agent_id) is None:
                await self._sessions.add(agent_id)
            if self._events:
                await self._events.publish(
                    type=EventType.AGENT_REVIVED,
                    project_id=agent.project_id,
                    agent_id=agent_id,
                )
            logger.info("agent revived by heartbeat: %s", agent_id)

        await self._presence.beat(agent_id, self._payload(agent, eta_seconds=eta_seconds))
        return AgentView(
            agent=agent, effective_status=status, alive=True, eta_seconds=eta_seconds
        )

    async def disconnect(self, agent_id: uuid.UUID) -> None:
        agent = await self._get_agent(agent_id)
        agent.status = AgentStatus.OFFLINE
        agent.current_task = None
        open_session = await self._sessions.get_open_for_agent(agent_id)
        if open_session is not None:
            await self._sessions.close(open_session, reason="disconnect")
        await self._presence.clear(agent_id)
        if self._events:
            await self._events.publish(
                type=EventType.AGENT_DISCONNECTED,
                project_id=agent.project_id,
                agent_id=agent_id,
                payload={"reason": "disconnect"},
            )
        logger.info("agent disconnected: %s", agent_id)

    # -- queries ----------------------------------------------------------

    async def get_agent(self, agent_id: uuid.UUID) -> AgentView:
        agent = await self._get_agent(agent_id)
        views = await self._overlay([agent])
        return views[0]

    async def list_agents(self, project_id: str) -> list[AgentView]:
        if await self._projects.get(project_id) is None:
            raise NotFoundError(f"project '{project_id}' not found")
        agents = await self._agents.list_by_project(project_id)
        return await self._overlay(agents)

    async def presence_summary(self, project_id: str) -> dict[AgentStatus, int]:
        views = await self.list_agents(project_id)
        summary = dict.fromkeys(AgentStatus, 0)
        for view in views:
            summary[view.effective_status] += 1
        return summary

    # -- internals --------------------------------------------------------

    async def _get_agent(self, agent_id: uuid.UUID) -> Agent:
        agent = await self._agents.get(agent_id)
        if agent is None:
            raise NotFoundError(f"agent '{agent_id}' not found")
        return agent

    async def _overlay(self, agents: list[Agent]) -> list[AgentView]:
        """Combine stored agents with live Redis presence."""
        live = await self._presence.get_live([a.id for a in agents])
        views: list[AgentView] = []
        for agent in agents:
            payload = live.get(agent.id)
            alive = payload is not None
            effective = AgentStatus(agent.status) if alive else AgentStatus.OFFLINE
            eta = payload.get("eta_seconds") if payload else None
            views.append(
                AgentView(
                    agent=agent, effective_status=effective, alive=alive, eta_seconds=eta
                )
            )
        return views

    @staticmethod
    def _payload(agent: Agent, *, eta_seconds: int | None) -> dict[str, object]:
        return {
            "status": agent.status,
            "current_task": agent.current_task,
            "eta_seconds": eta_seconds,
            "ts": datetime_isoformat(utcnow()),
        }


def datetime_isoformat(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")
