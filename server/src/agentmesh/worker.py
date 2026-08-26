"""``agentmesh-worker``: an autonomous worker for a repository.

Runs OUTSIDE any coding session. It registers on the mesh, long-polls
``wait_for_work``, and when another agent files a task it spawns a headless
coding-agent run (``claude -p`` by default) to do the work, then completes
or fails the task from the harness. Nothing needs to be typed anywhere:

    cd your-project
    uv --project <agentmesh>/server run agentmesh-worker --name backend-dev

The spawned process inherits the repository working directory, so its own
MCP sidecar joins the same project and can lock files, store memory, and
publish events while it works. The prompt is piped on stdin — any CLI that
reads a prompt from stdin can be used via ``--command``.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import dataclass

from agentmesh.mcp_server.bridge import CoordinatorBridge, CoordinatorError
from agentmesh.mcp_server.config import load_config

logger = logging.getLogger("agentmesh.worker")

DEFAULT_COMMAND = "claude -p --permission-mode acceptEdits"
SUMMARY_CHARS = 600


@dataclass(slots=True)
class WorkerSettings:
    name: str = "worker"
    tool: str = "claude-code"
    command: str = DEFAULT_COMMAND
    task_timeout: float = 3600.0
    poll_seconds: float = 60.0
    on_message: str = "ignore"  # or "run"


class CommandRunner:
    """Executes the coding agent as a subprocess, prompt on stdin."""

    async def run(self, command: str, prompt: str, timeout_seconds: float) -> tuple[int, str]:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(
                proc.communicate(prompt.encode("utf-8")), timeout_seconds
            )
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return 124, f"worker killed the run after {timeout_seconds:.0f}s"
        return proc.returncode or 0, out.decode("utf-8", errors="replace")


def task_prompt(settings: WorkerSettings, task: dict) -> str:
    description = task.get("description") or "(no further description)"
    return (
        f"You are '{settings.name}', an autonomous agent in this repository's "
        "AgentMesh project. Another agent filed this task and it is ALREADY "
        "claimed on your behalf:\n\n"
        f"Title: {task['title']}\n"
        f"Description: {description}\n\n"
        "Do the work now, in this repository.\n"
        "Rules for this run:\n"
        "- Do NOT call claim_next_task, complete_task, fail_task, release_task, "
        "or wait_for_work — the worker harness owns the task lifecycle.\n"
        "- DO use the mesh while working: register_agent, lock_file before "
        "editing, unlock_file after, store_memory for contracts/decisions, "
        "publish_event for API or schema changes.\n"
        "- When the work is done, print a short summary of what you built "
        "(other agents will read it) and exit."
    )


def message_prompt(settings: WorkerSettings, message: str) -> str:
    return (
        f"You are '{settings.name}', an autonomous agent in this repository's "
        "AgentMesh project. Another agent broadcast this message:\n\n"
        f"{message}\n\n"
        "If it asks you to do something in this repository, do it (register on "
        "the mesh, lock files before editing, and broadcast a reply when "
        "done). If it needs no action, reply with `broadcast` explaining why, "
        "then exit. Do NOT call claim_next_task or complete_task — scheduler "
        "tasks are not part of this run."
    )


def summarize(output: str) -> str:
    tail = output.strip()[-SUMMARY_CHARS:]
    return tail or "(no output)"


class Worker:
    def __init__(
        self,
        bridge: CoordinatorBridge,
        settings: WorkerSettings,
        runner: CommandRunner | None = None,
    ) -> None:
        self._bridge = bridge
        self._settings = settings
        self._runner = runner or CommandRunner()

    async def start(self) -> None:
        body = await self._bridge.register(self._settings.name, self._settings.tool, [])
        logger.info(
            "registered as %s (%s) on project '%s'",
            self._settings.name,
            body["agent"]["id"],
            self._bridge.project_id,
        )

    async def run_once(self) -> str:
        """One wait/act cycle. Returns what happened (also used by tests)."""
        body = await self._bridge.wait_for_work(self._settings.poll_seconds)
        if body["status"] == "task_available":
            return await self._handle_task()
        if body["status"] == "message":
            return await self._handle_message(body["event"])
        return "timeout"

    async def run_forever(self) -> None:
        while True:
            try:
                outcome = await self.run_once()
            except CoordinatorError as exc:
                logger.warning("coordinator error (%s); retrying in 5s", exc.detail)
                await asyncio.sleep(5)
                continue
            if outcome != "timeout":
                logger.info("cycle: %s", outcome)

    async def _handle_task(self) -> str:
        claim = await self._bridge.claim_next_task()
        if claim["task"] is None:
            return "missed"  # another worker won the claim — not an error
        task = claim["task"]
        logger.info("claimed task: %s — spawning %r", task["title"], self._settings.command)
        await self._bridge.heartbeat("busy", task["title"])
        code, output = await self._runner.run(
            self._settings.command,
            task_prompt(self._settings, task),
            self._settings.task_timeout,
        )
        if code == 0:
            await self._bridge.finish_claimed_task("complete", summarize(output))
            await self._bridge.heartbeat("idle", clear_task=True)
            return f"completed: {task['title']}"
        await self._bridge.finish_claimed_task("fail", f"runner exited {code}: {summarize(output)}")
        await self._bridge.heartbeat("idle", clear_task=True)
        return f"failed ({code}): {task['title']}"

    async def _handle_message(self, event: dict) -> str:
        message = event.get("payload", {}).get("message") or ""
        if self._settings.on_message != "run":
            logger.info("broadcast (ignored, --on-message ignore): %s", message)
            return "message ignored"
        await self._bridge.heartbeat("busy", "responding to broadcast")
        code, _output = await self._runner.run(
            self._settings.command,
            message_prompt(self._settings, message),
            self._settings.task_timeout,
        )
        await self._bridge.heartbeat("idle", clear_task=True)
        return f"message handled (exit {code})"


def parse_args(argv: list[str] | None = None) -> WorkerSettings:
    parser = argparse.ArgumentParser(
        prog="agentmesh-worker",
        description="Autonomous mesh worker: waits for tasks, spawns a "
        "headless coding agent to do them.",
    )
    parser.add_argument("--name", default="worker", help="agent name on the mesh")
    parser.add_argument("--tool", default="claude-code", help="tool name to register as")
    parser.add_argument(
        "--command",
        default=DEFAULT_COMMAND,
        help=f"shell command run per task; prompt is piped to its stdin "
        f"(default: {DEFAULT_COMMAND!r})",
    )
    parser.add_argument(
        "--task-timeout",
        type=float,
        default=3600.0,
        help="seconds before a run is killed and the task failed (default 3600)",
    )
    parser.add_argument(
        "--on-message",
        choices=["ignore", "run"],
        default="ignore",
        help="also spawn the agent for broadcasts, not just tasks",
    )
    args = parser.parse_args(argv)
    return WorkerSettings(
        name=args.name,
        tool=args.tool,
        command=args.command,
        task_timeout=args.task_timeout,
        on_message=args.on_message,
    )


async def _main(settings: WorkerSettings) -> None:
    config = load_config()
    bridge = CoordinatorBridge(config)
    worker = Worker(bridge, settings)
    print(
        f"agentmesh-worker '{settings.name}' | project '{config.project_id}' "
        f"@ {config.coordinator_url} | runs: {settings.command!r}\n"
        "Waiting for tasks — file one from any session with create_task. Ctrl+C to stop.",
        flush=True,
    )
    try:
        await worker.start()
        await worker.run_forever()
    finally:
        await bridge.disconnect()


def run() -> None:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        asyncio.run(_main(parse_args()))
    except KeyboardInterrupt:
        print("worker stopped", flush=True)


if __name__ == "__main__":
    run()
