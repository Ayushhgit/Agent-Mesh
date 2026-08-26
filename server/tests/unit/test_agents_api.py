"""Agent API contract tests with a fake registry — no infrastructure."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from agentmesh.api.deps import get_lock_service, get_registry_service, get_task_service
from agentmesh.config import Settings
from agentmesh.db.models import Agent, Session, utcnow
from agentmesh.domain import AgentStatus
from agentmesh.main import create_app
from agentmesh.services.exceptions import NotFoundError
from agentmesh.services.registry import AgentView, RegistrationResult


def make_agent(**overrides: object) -> Agent:
    defaults: dict[str, object] = {
        "id": uuid.uuid4(),
        "project_id": "demo",
        "name": "backend-dev",
        "tool": "claude-code",
        "capabilities": ["python"],
        "status": AgentStatus.ONLINE,
        "current_task": None,
        "registered_at": utcnow(),
        "last_seen_at": utcnow(),
    }
    defaults.update(overrides)
    return Agent(**defaults)


class FakeRegistry:
    def __init__(self) -> None:
        self.agents: dict[uuid.UUID, Agent] = {}

    async def register(self, **kwargs: object) -> RegistrationResult:
        agent = make_agent(
            project_id=kwargs["project_id"],
            name=kwargs["name"],
            tool=kwargs["tool"],
            capabilities=kwargs["capabilities"],
        )
        self.agents[agent.id] = agent
        session = Session(id=uuid.uuid4(), agent_id=agent.id, started_at=utcnow())
        return RegistrationResult(
            agent=agent,
            session=session,
            heartbeat_interval_seconds=10,
            presence_ttl_seconds=30,
        )

    async def heartbeat(self, agent_id: uuid.UUID, **kwargs: object) -> AgentView:
        agent = self._get(agent_id)
        agent.status = kwargs["status"]
        agent.current_task = kwargs["current_task"]
        return AgentView(
            agent=agent,
            effective_status=AgentStatus(agent.status),
            alive=True,
            eta_seconds=kwargs["eta_seconds"],
        )

    async def disconnect(self, agent_id: uuid.UUID) -> None:
        self._get(agent_id)

    async def get_agent(self, agent_id: uuid.UUID) -> AgentView:
        agent = self._get(agent_id)
        return AgentView(
            agent=agent,
            effective_status=AgentStatus(agent.status),
            alive=True,
            eta_seconds=None,
        )

    def _get(self, agent_id: uuid.UUID) -> Agent:
        if agent_id not in self.agents:
            raise NotFoundError(f"agent '{agent_id}' not found")
        return self.agents[agent_id]


@pytest.fixture
def fake_registry() -> FakeRegistry:
    return FakeRegistry()


class FakeReleaser:
    """Disconnect only needs release_all_for_agent; nothing to release here."""

    async def release_all_for_agent(self, agent_id: uuid.UUID, reason: object = None) -> int:
        return 0


@pytest.fixture
def app(fake_registry: FakeRegistry) -> FastAPI:
    application = create_app(Settings(environment="test", _env_file=None))
    application.dependency_overrides[get_registry_service] = lambda: fake_registry
    application.dependency_overrides[get_lock_service] = lambda: FakeReleaser()
    application.dependency_overrides[get_task_service] = lambda: FakeReleaser()
    return application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


REGISTER_BODY = {
    "project_id": "demo",
    "name": "backend-dev",
    "tool": "claude-code",
    "capabilities": ["python"],
}


async def test_register_returns_identity_and_heartbeat_contract(client: AsyncClient) -> None:
    resp = await client.post("/api/v1/agents/register", json=REGISTER_BODY)
    assert resp.status_code == 201
    body = resp.json()
    assert body["agent"]["name"] == "backend-dev"
    assert body["agent"]["status"] == "online"
    assert body["agent"]["alive"] is True
    assert body["heartbeat_interval_seconds"] == 10
    assert body["presence_ttl_seconds"] == 30
    uuid.UUID(body["agent"]["id"])  # valid uuid
    uuid.UUID(body["session_id"])


@pytest.mark.parametrize(
    "bad",
    [
        {**REGISTER_BODY, "project_id": "Has Spaces"},
        {**REGISTER_BODY, "project_id": ""},
        {**REGISTER_BODY, "name": ""},
        {k: v for k, v in REGISTER_BODY.items() if k != "tool"},
    ],
)
async def test_register_rejects_invalid_input(client: AsyncClient, bad: dict) -> None:
    resp = await client.post("/api/v1/agents/register", json=bad)
    assert resp.status_code == 422


async def test_heartbeat_updates_status_and_task(client: AsyncClient) -> None:
    agent_id = (await client.post("/api/v1/agents/register", json=REGISTER_BODY)).json()[
        "agent"
    ]["id"]
    resp = await client.post(
        f"/api/v1/agents/{agent_id}/heartbeat",
        json={"status": "busy", "current_task": "implement auth", "eta_seconds": 600},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "busy"
    assert body["current_task"] == "implement auth"
    assert body["eta_seconds"] == 600


async def test_heartbeat_cannot_report_offline(client: AsyncClient) -> None:
    agent_id = (await client.post("/api/v1/agents/register", json=REGISTER_BODY)).json()[
        "agent"
    ]["id"]
    resp = await client.post(f"/api/v1/agents/{agent_id}/heartbeat", json={"status": "offline"})
    assert resp.status_code == 422


async def test_heartbeat_unknown_agent_is_404(client: AsyncClient) -> None:
    resp = await client.post(f"/api/v1/agents/{uuid.uuid4()}/heartbeat", json={})
    assert resp.status_code == 404


async def test_disconnect_no_content(client: AsyncClient) -> None:
    agent_id = (await client.post("/api/v1/agents/register", json=REGISTER_BODY)).json()[
        "agent"
    ]["id"]
    resp = await client.post(f"/api/v1/agents/{agent_id}/disconnect")
    assert resp.status_code == 204
