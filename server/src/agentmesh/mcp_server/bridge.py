"""Bridge between MCP tools and the coordinator's REST API.

Holds the session's identity: the registered agent id, the locks it
currently holds (path -> lock id), and the background auto-heartbeat task
that keeps presence alive on the contract the coordinator issued at
registration. Coding assistants therefore never have to remember to beat.

HTTP clients are created per call: cheap at MCP tool-call rate, immune to
event-loop tear-down ordering, and trivially swappable with an ASGI
transport in tests.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from agentmesh.mcp_server.config import MCPConfig

logger = logging.getLogger(__name__)


class CoordinatorError(Exception):
    """Coordinator rejected a request; message is safe to show the model."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class CoordinatorBridge:
    def __init__(
        self,
        config: MCPConfig,
        transport: httpx.AsyncBaseTransport | None = None,
        agent_name: str | None = None,
    ) -> None:
        self._config = config
        self._transport = transport
        self.agent_name = agent_name
        self.agent_id: str | None = None
        self.heartbeat_interval: float = 10.0
        self.status: str = "online"
        self.current_task: str | None = None
        self.eta_seconds: int | None = None
        # path -> lock id for locks this session holds.
        self.held_locks: dict[str, str] = {}
        # Scheduler task this session is working on, if any.
        self.claimed_task_id: str | None = None
        self.claimed_task_title: str | None = None
        # Broadcast cursor for wait_for_work.
        self._work_cursor: str | None = None
        self._beat_task: asyncio.Task[None] | None = None

    @property
    def project_id(self) -> str:
        return self._config.project_id

    # -- HTTP -------------------------------------------------------------

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=f"{self._config.coordinator_url}/api/v1",
            timeout=70,  # above the coordinator's 60 s long-poll ceiling
            transport=self._transport,
        )

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        async with self._client() as client:
            resp = await client.request(method, url, **kwargs)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            raise CoordinatorError(resp.status_code, str(detail))
        return resp.json() if resp.content else None

    # -- session lifecycle ------------------------------------------------

    async def register(self, name: str, tool: str, capabilities: list[str]) -> dict:
        body = await self._request(
            "POST",
            "/agents/register",
            json={
                "project_id": self._config.project_id,
                "project_name": self._config.project_name,
                "name": name,
                "tool": tool,
                "capabilities": capabilities,
            },
        )
        self.agent_id = body["agent"]["id"]
        self.agent_name = name
        self.heartbeat_interval = float(body["heartbeat_interval_seconds"])
        self._beat_task = asyncio.create_task(self._auto_heartbeat(), name="auto-heartbeat")
        return body

    def require_agent(self) -> str:
        if self.agent_id is None:
            raise CoordinatorError(409, "not registered yet — call register_agent first")
        return self.agent_id

    async def heartbeat(
        self,
        status: str | None = None,
        current_task: str | None = None,
        eta_seconds: int | None = None,
        *,
        clear_task: bool = False,
    ) -> dict:
        agent_id = self.require_agent()
        if status is not None:
            self.status = status
        if clear_task:
            self.current_task, self.eta_seconds = None, None
        else:
            if current_task is not None:
                self.current_task = current_task
            if eta_seconds is not None:
                self.eta_seconds = eta_seconds
        return await self._request(
            "POST",
            f"/agents/{agent_id}/heartbeat",
            json={
                "status": self.status,
                "current_task": self.current_task,
                "eta_seconds": self.eta_seconds,
            },
        )

    async def _auto_heartbeat(self) -> None:
        """Repeat the last reported state so presence never lapses."""
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            try:
                await self.heartbeat()
            except Exception:
                logger.warning("auto-heartbeat failed; retrying", exc_info=True)

    async def disconnect(self) -> None:
        if self._beat_task is not None:
            # RuntimeError: the task's loop already closed (process shutdown).
            with contextlib.suppress(RuntimeError):
                self._beat_task.cancel()
            self._beat_task = None
        if self.agent_id is not None:
            # Coordinator unreachable: the reaper cleans up via TTL instead.
            with contextlib.suppress(Exception):
                await self._request("POST", f"/agents/{self.agent_id}/disconnect")
            self.agent_id = None
            self.held_locks.clear()

    # -- locks ------------------------------------------------------------

    async def acquire_lock(self, path: str, mode: str, wait: bool) -> dict:
        agent_id = self.require_agent()
        body = await self._request(
            "POST",
            "/locks/acquire",
            json={
                "agent_id": agent_id,
                "project_id": self.project_id,
                "path": path,
                "mode": mode,
                "wait": wait,
            },
        )
        if body["status"] == "granted":
            self.held_locks[body["lock"]["path"]] = body["lock"]["id"]
        return body

    async def release_lock(self, path: str) -> None:
        agent_id = self.require_agent()
        lock_id = self.held_locks.get(path)
        if lock_id is None:
            raise CoordinatorError(404, f"this session holds no lock on '{path}'")
        await self._request("POST", f"/locks/{lock_id}/release", json={"agent_id": agent_id})
        self.held_locks.pop(path, None)

    async def wait_for_waiter(self, waiter_id: str, timeout_seconds: float) -> dict:
        body = await self._request(
            "GET",
            f"/locks/waiters/{waiter_id}",
            params={"timeout_seconds": timeout_seconds},
        )
        if body["status"] == "granted" and body.get("lock"):
            self.held_locks[body["lock"]["path"]] = body["lock"]["id"]
        return body

    # -- scheduler --------------------------------------------------------

    async def create_task(
        self,
        title: str,
        description: str,
        priority: int,
        depends_on: list[str],
    ) -> dict:
        agent_id = self.require_agent()
        return await self._request(
            "POST",
            "/tasks",
            json={
                "project_id": self.project_id,
                "title": title,
                "description": description,
                "priority": priority,
                "depends_on": depends_on,
                "created_by": agent_id,
            },
        )

    async def claim_next_task(self) -> dict:
        agent_id = self.require_agent()
        body = await self._request(
            "POST",
            "/tasks/claim-next",
            json={"project_id": self.project_id, "agent_id": agent_id},
        )
        if body["task"] is not None:
            self.claimed_task_id = body["task"]["id"]
            self.claimed_task_title = body["task"]["title"]
        return body

    async def finish_claimed_task(self, action: str, summary: str | None) -> dict:
        """action: 'complete' | 'fail' | 'release'."""
        agent_id = self.require_agent()
        if self.claimed_task_id is None:
            raise CoordinatorError(409, "no claimed task — call claim_next_task first")
        body = await self._request(
            "POST",
            f"/tasks/{self.claimed_task_id}/{action}",
            json={"agent_id": agent_id, "summary": summary},
        )
        self.claimed_task_id = None
        self.claimed_task_title = None
        return body

    async def list_tasks(self, status: str | None) -> list[dict]:
        params = {"status": status} if status else {}
        return await self._request(
            "GET", f"/projects/{self.project_id}/tasks", params=params
        )

    # -- worker loop ------------------------------------------------------

    async def wait_for_work(self, timeout_seconds: float) -> dict:
        """Long-poll the coordinator until there is something to do.

        Tracks a ``since`` cursor so broadcasts sent while this session was
        busy are delivered on the next wait instead of being lost.
        """
        agent_id = self.require_agent()
        params: dict[str, Any] = {"timeout_seconds": timeout_seconds}
        if self._work_cursor is not None:
            params["since"] = self._work_cursor
        body = await self._request(
            "GET", f"/agents/{agent_id}/wait-for-work", params=params
        )
        self._work_cursor = datetime.now(UTC).isoformat()
        return body

    # -- knowledge --------------------------------------------------------

    async def store_knowledge(
        self,
        kind: str,
        title: str,
        content: str,
        tags: list[str],
        supersedes: str | None,
    ) -> dict:
        agent_id = self.require_agent()
        return await self._request(
            "POST",
            "/knowledge",
            json={
                "project_id": self.project_id,
                "kind": kind,
                "title": title,
                "content": content,
                "tags": tags,
                "created_by": agent_id,
                "supersedes": supersedes,
            },
        )

    async def query_knowledge(
        self, query: str | None, kind: str | None, tag: str | None, limit: int
    ) -> dict:
        params: dict[str, Any] = {"limit": limit}
        if query:
            params["query"] = query
        if kind:
            params["kind"] = kind
        if tag:
            params["tag"] = tag
        return await self._request(
            "GET", f"/projects/{self.project_id}/knowledge", params=params
        )

    # -- events and state -------------------------------------------------

    async def publish_event(self, type: str, payload: dict[str, Any]) -> dict:
        agent_id = self.require_agent()
        return await self._request(
            "POST",
            "/events",
            json={
                "agent_id": agent_id,
                "project_id": self.project_id,
                "type": type,
                "payload": payload,
            },
        )

    async def world_state(self) -> dict:
        return await self._request("GET", f"/projects/{self.project_id}/state")

    async def list_agents(self) -> list[dict]:
        return await self._request("GET", f"/projects/{self.project_id}/agents")

    async def recent_events(self, limit: int) -> dict:
        return await self._request(
            "GET", f"/projects/{self.project_id}/events", params={"limit": limit}
        )
