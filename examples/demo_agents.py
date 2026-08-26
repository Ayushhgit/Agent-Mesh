"""Demo traffic for the AgentMesh dashboard.

Simulates three coding agents that register, heartbeat, take and release
file locks, and publish domain events — so the dashboard has something live
to show. Ctrl+C disconnects them gracefully.

Run (uses the server virtualenv for httpx):

    cd server
    uv run python ../examples/demo_agents.py
"""

from __future__ import annotations

import asyncio
import itertools
import random

import httpx

BASE = "http://localhost:8400/api/v1"
PROJECT = "demo"

AGENTS = [
    {
        "name": "backend-dev",
        "tool": "claude-code",
        "capabilities": ["python", "fastapi", "sql"],
        "files": ["backend/auth.py", "backend/models.py", "backend/api/routes.py"],
        "tasks": [
            "Implementing POST /login and session refresh",
            "Adding rate limiting to auth endpoints",
            "Writing migration for refresh tokens",
        ],
        "events": ["api.changed", "schema.changed", "tests.passed"],
    },
    {
        "name": "frontend-dev",
        "tool": "cursor",
        "capabilities": ["react", "typescript"],
        "files": ["frontend/src/Login.tsx", "frontend/src/api/client.ts"],
        "tasks": [
            "Regenerating API client after auth changes",
            "Building login form validation",
        ],
        "events": ["tests.passed", "docs.updated"],
    },
    {
        "name": "docs-writer",
        "tool": "kiro-cli",
        "capabilities": ["markdown"],
        "files": ["docs/api.md", "docs/auth-flow.md"],
        "tasks": ["Documenting the new auth flow"],
        "events": ["docs.updated"],
    },
]


async def post(client: httpx.AsyncClient, url: str, body: dict) -> httpx.Response:
    """POST with one retry — a connection idled out by the server's
    keep-alive timeout surfaces as a transient ReadError on reuse."""
    try:
        return await client.post(url, json=body)
    except httpx.TransportError:
        await asyncio.sleep(0.2)
        return await client.post(url, json=body)


async def run_agent(client: httpx.AsyncClient, spec: dict) -> None:
    resp = await client.post(
        f"{BASE}/agents/register",
        json={
            "project_id": PROJECT,
            "project_name": "Demo Project",
            "name": spec["name"],
            "tool": spec["tool"],
            "capabilities": spec["capabilities"],
        },
    )
    resp.raise_for_status()
    body = resp.json()
    agent_id = body["agent"]["id"]
    interval = body["heartbeat_interval_seconds"]
    print(f"{spec['name']} registered ({agent_id[:8]}), beating every {interval}s")

    held_lock: str | None = None
    try:
        for tick in itertools.count():
            status = "busy" if tick % 7 < 5 else "idle"
            await post(
                client,
                f"{BASE}/agents/{agent_id}/heartbeat",
                {
                    "status": status,
                    "current_task": random.choice(spec["tasks"]) if status == "busy" else None,
                    "eta_seconds": random.choice([300, 600, 900]) if status == "busy" else None,
                },
            )

            roll = random.random()
            if held_lock is None and roll < 0.35:
                resp = await post(
                    client,
                    f"{BASE}/locks/acquire",
                    {
                        "agent_id": agent_id,
                        "project_id": PROJECT,
                        "path": random.choice(spec["files"]),
                        "mode": random.choice(["exclusive", "exclusive", "shared"]),
                    },
                )
                if resp.status_code == 201:
                    held_lock = resp.json()["lock"]["id"]
            elif held_lock is not None and roll < 0.5:
                await post(
                    client, f"{BASE}/locks/{held_lock}/release", {"agent_id": agent_id}
                )
                held_lock = None
            elif roll < 0.6:
                await post(
                    client,
                    f"{BASE}/events",
                    {
                        "agent_id": agent_id,
                        "project_id": PROJECT,
                        "type": random.choice(spec["events"]),
                        "payload": {"endpoint": "POST /login"},
                    },
                )
            await asyncio.sleep(interval / 2)
    finally:
        try:
            await post(client, f"{BASE}/agents/{agent_id}/disconnect", {})
            print(f"{spec['name']} disconnected")
        except Exception:
            pass  # coordinator gone or client closing — reaper cleans up


async def main() -> None:
    # keepalive_expiry below uvicorn's 5 s keep-alive timeout avoids reusing
    # sockets the server has already closed.
    limits = httpx.Limits(keepalive_expiry=4.0)
    async with httpx.AsyncClient(timeout=10, limits=limits) as client:
        try:
            await asyncio.gather(*(run_agent(client, spec) for spec in AGENTS))
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
