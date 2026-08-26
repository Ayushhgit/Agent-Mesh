"""Worker harness logic against a fake bridge and fake runner."""

from __future__ import annotations

import pytest

from agentmesh.worker import (
    DEFAULT_COMMAND,
    Worker,
    WorkerSettings,
    message_prompt,
    parse_args,
    summarize,
    task_prompt,
)

TASK = {"id": "t1", "title": "build get_stats API", "description": "return todo counts"}


class FakeBridge:
    def __init__(self, wait_results: list[dict], claim_task: dict | None = TASK) -> None:
        self.wait_results = wait_results
        self.claim_task = claim_task
        self.finished: list[tuple[str, str]] = []
        self.heartbeats: list[str] = []
        self.project_id = "demo"

    async def wait_for_work(self, timeout_seconds: float) -> dict:
        return self.wait_results.pop(0)

    async def claim_next_task(self) -> dict:
        return {"task": self.claim_task, "blocked_tasks": 0}

    async def finish_claimed_task(self, action: str, summary: str | None) -> dict:
        self.finished.append((action, summary or ""))
        return {}

    async def heartbeat(self, status=None, current_task=None, **kwargs) -> dict:
        self.heartbeats.append(status)
        return {}


class FakeRunner:
    def __init__(self, code: int = 0, output: str = "built it\n") -> None:
        self.code = code
        self.output = output
        self.calls: list[tuple[str, str, float]] = []

    async def run(self, command: str, prompt: str, timeout_seconds: float) -> tuple[int, str]:
        self.calls.append((command, prompt, timeout_seconds))
        return self.code, self.output


def make_worker(bridge: FakeBridge, runner: FakeRunner, **overrides) -> Worker:
    settings = WorkerSettings(name="backend-dev", **overrides)
    return Worker(bridge, settings, runner)  # type: ignore[arg-type]


async def test_task_run_success_completes_with_summary() -> None:
    bridge = FakeBridge([{"status": "task_available", "tasks": []}])
    runner = FakeRunner(code=0, output="did the thing")
    outcome = await make_worker(bridge, runner).run_once()

    assert outcome == "completed: build get_stats API"
    assert bridge.finished == [("complete", "did the thing")]
    assert bridge.heartbeats == ["busy", "idle"]
    command, prompt, timeout = runner.calls[0]
    assert command == DEFAULT_COMMAND
    assert "build get_stats API" in prompt
    assert "ALREADY claimed" in prompt
    assert timeout == 3600.0


async def test_task_run_failure_fails_with_exit_code() -> None:
    bridge = FakeBridge([{"status": "task_available", "tasks": []}])
    runner = FakeRunner(code=2, output="boom")
    outcome = await make_worker(bridge, runner).run_once()

    assert outcome.startswith("failed (2)")
    action, summary = bridge.finished[0]
    assert action == "fail"
    assert "runner exited 2" in summary and "boom" in summary


async def test_lost_claim_race_is_not_an_error() -> None:
    bridge = FakeBridge([{"status": "task_available", "tasks": []}], claim_task=None)
    runner = FakeRunner()
    assert await make_worker(bridge, runner).run_once() == "missed"
    assert runner.calls == []
    assert bridge.finished == []


async def test_messages_ignored_by_default_but_run_when_enabled() -> None:
    event = {"payload": {"message": "please add docs"}, "agent_id": "a2"}
    bridge = FakeBridge([{"status": "message", "event": event}])
    runner = FakeRunner()
    assert await make_worker(bridge, runner).run_once() == "message ignored"
    assert runner.calls == []

    bridge = FakeBridge([{"status": "message", "event": event}])
    outcome = await make_worker(bridge, runner, on_message="run").run_once()
    assert outcome == "message handled (exit 0)"
    assert "please add docs" in runner.calls[0][1]


async def test_timeout_cycle_is_quiet() -> None:
    bridge = FakeBridge([{"status": "timeout"}])
    assert await make_worker(bridge, FakeRunner()).run_once() == "timeout"


def test_prompts_forbid_double_lifecycle_management() -> None:
    settings = WorkerSettings(name="w")
    for prompt in (task_prompt(settings, TASK), message_prompt(settings, "hi")):
        assert "claim_next_task" in prompt  # explicitly forbidden in both
    assert "complete_task" in task_prompt(settings, TASK)


def test_summarize_keeps_the_tail() -> None:
    assert summarize("x" * 2000).startswith("x")
    assert len(summarize("x" * 2000)) == 600
    assert summarize("   ") == "(no output)"


def test_parse_args_defaults_and_overrides() -> None:
    settings = parse_args([])
    assert settings.command == DEFAULT_COMMAND
    assert settings.on_message == "ignore"

    settings = parse_args(["--name", "docs-bot", "--command", "codex exec", "--on-message", "run"])
    assert (settings.name, settings.command, settings.on_message) == (
        "docs-bot",
        "codex exec",
        "run",
    )
    with pytest.raises(SystemExit):
        parse_args(["--on-message", "sometimes"])
