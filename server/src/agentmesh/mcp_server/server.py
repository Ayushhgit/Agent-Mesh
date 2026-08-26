"""MCP tool definitions: the coordination surface every coding assistant sees.

Tools return plain dicts (FastMCP serializes them). Coordinator rejections
come back as ``{"error": ...}`` instead of protocol failures, so the model
can read the reason and adapt (e.g. a lock conflict or deadlock rejection).
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.fastmcp import FastMCP

from agentmesh.mcp_server.bridge import CoordinatorBridge, CoordinatorError

INSTRUCTIONS = """\
AgentMesh coordinates multiple AI coding sessions working on one repository.
Call register_agent once at the start of a session. Lock files before editing
them (lock_file), release when done (unlock_file), and publish events so
other agents learn about API/schema/doc changes without being prompted.
"""


def _tool(fn: Callable[..., Awaitable[dict]]) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except CoordinatorError as exc:
            return {"error": exc.detail, "status_code": exc.status_code}

    return wrapper


def _compact_agent(agent: dict) -> dict:
    return {
        "name": agent["name"],
        "tool": agent["tool"],
        "status": agent["status"],
        "alive": agent["alive"],
        "current_task": agent["current_task"],
    }


def _context_bundle(state: dict) -> dict:
    """What a joining agent needs to know: kept small on purpose."""
    return {
        "project": state["project"],
        "agents": [_compact_agent(a) for a in state["agents"]],
        "locks": [
            {"path": lk["path"], "mode": lk["mode"], "agent_id": lk["agent_id"]}
            for lk in state["locks"]
        ],
        "recent_events": [
            {"type": e["type"], "payload": e["payload"], "created_at": e["created_at"]}
            for e in state["recent_events"][:10]
        ],
        "presence": state["presence"],
    }


def build_server(bridge: CoordinatorBridge) -> FastMCP:
    mcp = FastMCP("agentmesh", instructions=INSTRUCTIONS)

    @mcp.tool()
    @_tool
    async def register_agent(
        name: str, tool: str = "other", capabilities: list[str] | None = None
    ) -> dict:
        """Join this repository's coordination mesh. Call once per session.

        Returns your agent id plus the current project context: other
        agents, held locks, recent events, and shared project knowledge
        (decisions, conventions, known issues). Heartbeats run automatically
        afterwards.
        """
        result = await bridge.register(name, tool, capabilities or [])
        state = await bridge.world_state()
        knowledge = await bridge.query_knowledge(None, None, None, 10)
        context = _context_bundle(state)
        context["knowledge"] = [
            {"kind": e["kind"], "title": e["title"], "tags": e["tags"]}
            for e in knowledge["entries"]
        ]
        return {
            "agent_id": result["agent"]["id"],
            "project_id": bridge.project_id,
            "context": context,
        }

    @mcp.tool()
    @_tool
    async def heartbeat(
        status: str = "online",
        current_task: str | None = None,
        eta_seconds: int | None = None,
    ) -> dict:
        """Update your status (online/idle/busy/waiting) and current task.

        Liveness itself is automatic; call this when your state changes.
        """
        return await bridge.heartbeat(status, current_task, eta_seconds)

    @mcp.tool()
    @_tool
    async def start_task(description: str, eta_seconds: int | None = None) -> dict:
        """Announce you are starting a task: sets status busy and notifies
        other agents (task.started)."""
        await bridge.heartbeat("busy", description, eta_seconds)
        await bridge.publish_event("task.started", {"title": description})
        return {"status": "busy", "current_task": description}

    @mcp.tool()
    @_tool
    async def complete_task(summary: str | None = None) -> dict:
        """Finish your current work and go idle.

        If you claimed a scheduler task, it is completed there — dependent
        tasks that become unblocked notify their owners automatically.
        Otherwise a task.finished event is published for the ad-hoc task.
        """
        if bridge.claimed_task_id is not None:
            title = bridge.claimed_task_title
            await bridge.finish_claimed_task("complete", summary)
            await bridge.heartbeat("idle", clear_task=True)
            return {"status": "idle", "finished": title, "scheduled": True}
        title = bridge.current_task or "task"
        payload = {"title": title, **({"summary": summary} if summary else {})}
        await bridge.publish_event("task.finished", payload)
        await bridge.heartbeat("idle", clear_task=True)
        return {"status": "idle", "finished": title}

    @mcp.tool()
    @_tool
    async def fail_task(reason: str | None = None) -> dict:
        """Report your current work as failed and go idle. A claimed
        scheduler task stays failed until someone retries it."""
        if bridge.claimed_task_id is not None:
            title = bridge.claimed_task_title
            await bridge.finish_claimed_task("fail", reason)
            await bridge.heartbeat("idle", clear_task=True)
            return {"status": "idle", "failed": title, "scheduled": True}
        title = bridge.current_task or "task"
        payload = {"title": title, **({"reason": reason} if reason else {})}
        await bridge.publish_event("task.failed", payload)
        await bridge.heartbeat("idle", clear_task=True)
        return {"status": "idle", "failed": title}

    @mcp.tool()
    @_tool
    async def create_task(
        title: str,
        description: str = "",
        priority: int = 0,
        depends_on: list[str] | None = None,
    ) -> dict:
        """Add work to the project's shared queue.

        depends_on: task ids that must finish first — the queue holds this
        task as blocked until they are done, then notifies (task.ready).
        """
        task = await bridge.create_task(title, description, priority, depends_on or [])
        return {
            "task_id": task["id"],
            "title": task["title"],
            "blocked": task["blocked"],
        }

    @mcp.tool()
    @_tool
    async def claim_next_task() -> dict:
        """Pull the highest-priority ready task from the queue and start it.

        Returns the task, or nothing_to_do with a count of blocked tasks.
        """
        body = await bridge.claim_next_task()
        if body["task"] is None:
            return {"nothing_to_do": True, "blocked_tasks": body["blocked_tasks"]}
        task = body["task"]
        await bridge.heartbeat("busy", task["title"])
        return {
            "task_id": task["id"],
            "title": task["title"],
            "description": task["description"],
            "priority": task["priority"],
        }

    @mcp.tool()
    @_tool
    async def release_task() -> dict:
        """Hand your claimed task back to the queue (you stop working on it)."""
        title = bridge.claimed_task_title
        await bridge.finish_claimed_task("release", None)
        await bridge.heartbeat("idle", clear_task=True)
        return {"released": title}

    @mcp.tool()
    @_tool
    async def wait_for_work(wait_seconds: float = 60) -> dict:
        """Worker mode: block until there is something to do.

        Returns when a claimable task appears (then call claim_next_task),
        when another agent broadcasts a message, or after wait_seconds with
        status=timeout (then just call wait_for_work again). Heartbeats
        continue automatically while blocked. Use this instead of polling.
        """
        body = await bridge.wait_for_work(wait_seconds)
        if body["status"] == "task_available":
            return {
                "status": "task_available",
                "next_step": "call claim_next_task",
                "tasks": [
                    {"title": t["title"], "priority": t["priority"]}
                    for t in body["tasks"]
                ],
            }
        if body["status"] == "message":
            return {
                "status": "message",
                "from_agent_id": body["event"]["agent_id"],
                "message": body["event"]["payload"].get("message"),
            }
        return {"status": "timeout", "next_step": "call wait_for_work again"}

    @mcp.tool()
    @_tool
    async def list_tasks(status: str | None = None) -> dict:
        """Project task board. status filter: todo, in_progress, done,
        failed, cancelled."""
        tasks = await bridge.list_tasks(status)
        return {
            "tasks": [
                {
                    "task_id": t["id"],
                    "title": t["title"],
                    "status": t["status"],
                    "blocked": t["blocked"],
                    "priority": t["priority"],
                    "assigned_to": t["assigned_to"],
                }
                for t in tasks
            ]
        }

    @mcp.tool()
    @_tool
    async def lock_file(
        path: str, mode: str = "exclusive", wait_seconds: float = 30
    ) -> dict:
        """Lock a file before editing it. mode: exclusive (editing) or
        shared (reading).

        If another agent holds the file you are queued FIFO and this call
        waits up to wait_seconds for the grant. A deadlock-risk rejection
        means: release your locks and retry.
        """
        result = await bridge.acquire_lock(path, mode, wait=wait_seconds > 0)
        if result["status"] == "granted":
            return {"granted": True, "path": result["lock"]["path"], "mode": mode}
        waiter = await bridge.wait_for_waiter(result["waiter_id"], wait_seconds)
        if waiter["status"] == "granted":
            return {"granted": True, "path": waiter["lock"]["path"], "mode": mode}
        return {
            "granted": False,
            "queued": True,
            "waiter_id": result["waiter_id"],
            "position": waiter.get("position"),
            "hint": "still waiting — call wait_for_lock(waiter_id) to keep waiting",
        }

    @mcp.tool()
    @_tool
    async def wait_for_lock(waiter_id: str, wait_seconds: float = 30) -> dict:
        """Keep waiting on a queued lock request from lock_file."""
        waiter = await bridge.wait_for_waiter(waiter_id, wait_seconds)
        granted = waiter["status"] == "granted"
        return {
            "granted": granted,
            **({"path": waiter["lock"]["path"]} if granted else {}),
            "status": waiter["status"],
            "position": waiter.get("position"),
        }

    @mcp.tool()
    @_tool
    async def unlock_file(path: str) -> dict:
        """Release your lock on a file so waiting agents can proceed."""
        await bridge.release_lock(path)
        return {"released": path}

    @mcp.tool()
    @_tool
    async def publish_event(type: str, payload: dict | None = None) -> dict:
        """Notify other agents of a change. Types: api.changed,
        schema.changed, docs.updated, tests.passed, tests.failed,
        security.issue."""
        event = await bridge.publish_event(type, payload or {})
        return {"published": event["type"], "event_id": event["id"]}

    @mcp.tool()
    @_tool
    async def broadcast(message: str) -> dict:
        """Send a message to every agent in the project."""
        event = await bridge.publish_event(
            "message.broadcast", {"message": message, "from": bridge.agent_name}
        )
        return {"broadcast": True, "event_id": event["id"]}

    @mcp.tool()
    @_tool
    async def store_memory(
        kind: str,
        title: str,
        content: str,
        tags: list[str] | None = None,
        supersedes: str | None = None,
    ) -> dict:
        """Save durable project knowledge every agent (and future session)
        can query.

        kind: decision, api_contract, convention, known_bug, todo,
        tech_debt, security, note. Pass supersedes=<id> to replace an
        outdated entry instead of editing it.
        """
        entry = await bridge.store_knowledge(kind, title, content, tags or [], supersedes)
        return {"stored": entry["id"], "kind": entry["kind"], "title": entry["title"]}

    @mcp.tool()
    @_tool
    async def query_memory(
        query: str | None = None,
        kind: str | None = None,
        tag: str | None = None,
        limit: int = 10,
    ) -> dict:
        """Search the project's shared memory (full-text, best match first).

        Without a query, returns the most recent entries. Use before making
        architectural choices — a decision may already exist.
        """
        body = await bridge.query_knowledge(query, kind, tag, limit)
        return {
            "entries": [
                {
                    "id": e["id"],
                    "kind": e["kind"],
                    "title": e["title"],
                    "content": e["content"],
                    "tags": e["tags"],
                    "created_at": e["created_at"],
                }
                for e in body["entries"]
            ]
        }

    @mcp.tool()
    @_tool
    async def list_agents() -> dict:
        """Who else is working on this project right now."""
        return {"agents": [_compact_agent(a) for a in await bridge.list_agents()]}

    @mcp.tool()
    @_tool
    async def get_world_state() -> dict:
        """Full project snapshot: agents, presence, locks, queues, events."""
        return await bridge.world_state()

    @mcp.tool()
    @_tool
    async def get_recent_changes(limit: int = 20) -> dict:
        """Recent project events, newest first — catch up on what changed."""
        body = await bridge.recent_events(limit)
        return {
            "events": [
                {
                    "type": e["type"],
                    "agent_id": e["agent_id"],
                    "payload": e["payload"],
                    "created_at": e["created_at"],
                }
                for e in body["events"]
            ]
        }

    return mcp
