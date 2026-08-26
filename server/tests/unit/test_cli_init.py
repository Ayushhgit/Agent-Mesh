from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from agentmesh import cli
from agentmesh.cli import (
    RULES_SENTINEL,
    ensure_coordinator,
    init_main,
    rules_path_for,
    snippet_for,
)
from agentmesh.domain.enums import AgentTool
from agentmesh.mcp_server.config import load_config


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """init pings the coordinator by default — never from unit tests."""
    monkeypatch.setattr(
        cli, "ensure_coordinator", lambda url, project_id, name: "coordinator stubbed"
    )


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "My Service"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.delenv("AGENTMESH_URL", raising=False)
    monkeypatch.delenv("AGENTMESH_PROJECT", raising=False)
    return root


def test_init_writes_marker_readable_by_mcp_config(repo: Path, capsys) -> None:
    init_main(["--url", "http://mesh:8400"])
    marker = repo / ".agent" / "config.yaml"
    assert marker.is_file()

    data = yaml.safe_load(marker.read_text(encoding="utf-8"))
    assert data["project"]["id"] == "my-service"  # slugified directory name
    assert data["project"]["name"] == "My Service"
    assert data["coordinator"]["url"] == "http://mesh:8400"

    # The MCP sidecar resolves the same file.
    config = load_config(repo)
    assert config.project_id == "my-service"
    assert config.coordinator_url == "http://mesh:8400"


def test_init_refuses_overwrite_without_force(repo: Path) -> None:
    init_main([])
    with pytest.raises(SystemExit):
        init_main([])
    init_main(["--force", "--project-id", "renamed"])
    data = yaml.safe_load((repo / ".agent" / "config.yaml").read_text(encoding="utf-8"))
    assert data["project"]["id"] == "renamed"


def test_write_creates_project_scoped_configs(repo: Path) -> None:
    init_main(["--tool", "claude-code", "--tool", "cursor", "--write"])

    for path in (".mcp.json", ".cursor/mcp.json"):
        config = json.loads((repo / path).read_text(encoding="utf-8"))
        server = config["mcpServers"]["agentmesh"]
        assert server["command"] == "uv"
        assert server["args"][-1] == "agentmesh-mcp"


@pytest.mark.parametrize("tool", [t for t in AgentTool if t != AgentTool.OTHER])
def test_every_tool_has_a_snippet(tool: AgentTool) -> None:
    instructions, _path, content = snippet_for(tool, "/srv/agentmesh/server")
    assert instructions
    assert "agentmesh" in content
    assert "agentmesh-mcp" in content or "agentmesh-mcp" in instructions


def test_vscode_uses_servers_key_with_stdio_type(repo: Path) -> None:
    init_main(["--tool", "vscode", "--write"])
    config = json.loads((repo / ".vscode" / "mcp.json").read_text(encoding="utf-8"))
    server = config["servers"]["agentmesh"]
    assert server["type"] == "stdio"
    assert server["command"] == "uv"
    assert "mcpServers" not in config


def test_opencode_uses_local_mcp_block(repo: Path) -> None:
    init_main(["--tool", "opencode", "--write"])
    config = json.loads((repo / "opencode.json").read_text(encoding="utf-8"))
    server = config["mcp"]["agentmesh"]
    assert server["type"] == "local"
    assert server["enabled"] is True
    assert server["command"][0] == "uv"
    assert server["command"][-1] == "agentmesh-mcp"


def test_antigravity_writes_workspace_mcp_config(repo: Path) -> None:
    init_main(["--tool", "antigravity", "--write"])
    config = json.loads((repo / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    assert config["mcpServers"]["agentmesh"]["command"] == "uv"


def test_tool_all_expands_to_every_tool(repo: Path, capsys) -> None:
    init_main(["--tool", "all"])
    out = capsys.readouterr().out
    for tool in AgentTool:
        if tool != AgentTool.OTHER:
            assert f"--- {tool.value} ---" in out


@pytest.mark.parametrize("tool", [t for t in AgentTool if t != AgentTool.OTHER])
def test_every_tool_has_a_rules_file(tool: AgentTool) -> None:
    assert rules_path_for(tool) is not None


def test_rules_written_fresh_and_appended_and_idempotent(repo: Path, capsys) -> None:
    # Fresh file for cursor; CLAUDE.md pre-exists with user content.
    (repo / "CLAUDE.md").write_text("# My project\n\nBuild with pnpm.\n", encoding="utf-8")
    init_main(["--tool", "claude-code", "--tool", "cursor", "--rules"])
    out = capsys.readouterr().out
    assert "appended to CLAUDE.md" in out
    assert "wrote .cursorrules" in out

    claude_md = (repo / "CLAUDE.md").read_text(encoding="utf-8")
    assert claude_md.startswith("# My project")  # user content preserved
    assert RULES_SENTINEL in claude_md
    assert RULES_SENTINEL in (repo / ".cursorrules").read_text(encoding="utf-8")

    # Second run touches nothing and duplicates nothing.
    init_main(["--tool", "claude-code", "--rules", "--force"])
    out = capsys.readouterr().out
    assert "already present CLAUDE.md" in out
    assert (repo / "CLAUDE.md").read_text(encoding="utf-8").count(RULES_SENTINEL) == 1


def test_shared_rules_file_written_once(repo: Path, capsys) -> None:
    init_main(["--tool", "codex-cli", "--tool", "opencode", "--rules"])
    out = capsys.readouterr().out
    assert out.count("AGENTS.md") == 1  # codex + opencode share it; second skipped
    assert RULES_SENTINEL in (repo / "AGENTS.md").read_text(encoding="utf-8")


def test_ensure_coordinator_offline_is_advisory() -> None:
    message = ensure_coordinator("http://127.0.0.1:9", "demo", "Demo")
    assert "not reachable" in message
    assert "docker compose up" in message


def test_kiro_cli_and_ide_share_one_config(repo: Path, capsys) -> None:
    init_main(["--tool", "kiro-cli", "--tool", "kiro-ide", "--write"])
    out = capsys.readouterr().out
    assert "wrote .kiro/settings/mcp.json" in out
    assert ".kiro/settings/mcp.json already up to date" in out
    config = json.loads((repo / ".kiro" / "settings" / "mcp.json").read_text(encoding="utf-8"))
    assert "agentmesh" in config["mcpServers"]
