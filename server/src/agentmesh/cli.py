"""``agentmesh-init``: connect a repository to AgentMesh.

Writes the ``.agent/config.yaml`` marker (the only thing AgentMesh puts in a
user's repo) and prints — or writes, for project-scoped formats — the MCP
configuration for the chosen coding tools.
"""

from __future__ import annotations

import argparse
import json
from importlib import resources
from pathlib import Path

import httpx
import yaml

from agentmesh.domain.enums import AgentTool
from agentmesh.mcp_server.config import DEFAULT_URL, slugify

RULES_SENTINEL = "AgentMesh coordination rules"
PING_TIMEOUT_SECONDS = 3.0


def server_dir_hint() -> str:
    """Best-effort path to the AgentMesh server project for MCP commands."""
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "pyproject.toml").is_file():
        return str(candidate)
    return "<path-to-agentmesh>/server"


def mcp_command(server_dir: str) -> list[str]:
    # --project (not --directory): resolves the AgentMesh environment while
    # keeping the process cwd in the user's repo, which is what .agent/
    # discovery walks up from.
    return ["uv", "--project", server_dir, "run", "agentmesh-mcp"]


def stdio_config(server_dir: str) -> dict:
    command = mcp_command(server_dir)
    return {"command": command[0], "args": command[1:]}


def snippet_for(tool: str, server_dir: str) -> tuple[str, str | None, str]:
    """Returns (instructions, project-relative config path or None, content)."""
    cfg = stdio_config(server_dir)
    mcp_servers = json.dumps({"mcpServers": {"agentmesh": cfg}}, indent=2)
    # VS Code family uses a top-level "servers" key and an explicit type.
    vs_servers = json.dumps({"servers": {"agentmesh": {"type": "stdio", **cfg}}}, indent=2)
    cmd = " ".join(mcp_command(server_dir))

    match tool:
        case AgentTool.CLAUDE_CODE:
            return (
                f"Run once:  claude mcp add agentmesh -- {cmd}\n"
                "Or commit the project-scoped .mcp.json below.",
                ".mcp.json",
                mcp_servers,
            )
        case AgentTool.CURSOR:
            return ("Commit the config below.", ".cursor/mcp.json", mcp_servers)
        case AgentTool.GEMINI_CLI:
            return ("Commit the config below.", ".gemini/settings.json", mcp_servers)
        case AgentTool.KIRO_CLI | AgentTool.KIRO_IDE:
            return (
                "Commit the config below (shared by Kiro CLI and Kiro IDE).",
                ".kiro/settings/mcp.json",
                mcp_servers,
            )
        case AgentTool.ANTIGRAVITY:
            return (
                "Commit the config below. If the IDE does not pick it up, paste "
                "it via the agent panel: ... > MCP Servers > Manage > View raw "
                "config (global file: ~/.gemini/antigravity/mcp_config.json).",
                ".agents/mcp_config.json",
                mcp_servers,
            )
        case AgentTool.VSCODE:
            return (
                "Commit the config below (VS Code agent mode; note the "
                "'servers' key, not 'mcpServers').",
                ".vscode/mcp.json",
                vs_servers,
            )
        case AgentTool.VISUAL_STUDIO:
            return (
                "Visual Studio 2022 17.14+ auto-discovers .vscode/mcp.json and "
                ".cursor/mcp.json — run with --tool vscode, or put the config "
                "below in <solution root>/.mcp.json.",
                None,
                vs_servers,
            )
        case AgentTool.OPENCODE:
            return (
                "Merge into opencode.json at the repo root (kept as its own "
                "file only if you do not already have one).",
                "opencode.json",
                json.dumps(
                    {
                        "$schema": "https://opencode.ai/config.json",
                        "mcp": {
                            "agentmesh": {
                                "type": "local",
                                "command": mcp_command(server_dir),
                                "enabled": True,
                            }
                        },
                    },
                    indent=2,
                ),
            )
        case AgentTool.WINDSURF:
            return (
                "Add to ~/.codeium/windsurf/mcp_config.json (global; Windsurf "
                "has no project-scoped MCP file):",
                None,
                mcp_servers,
            )
        case AgentTool.CODEX_CLI:
            args = json.dumps(mcp_command(server_dir)[1:])
            return (
                "Add to ~/.codex/config.toml:",
                None,
                f'[mcp_servers.agentmesh]\ncommand = "uv"\nargs = {args}\n',
            )
        case AgentTool.OPENHANDS:
            args = json.dumps(mcp_command(server_dir)[1:])
            return (
                "Add to the OpenHands config.toml:",
                None,
                f'[mcp]\nstdio_servers = [{{name = "agentmesh", command = "uv", args = {args}}}]\n',
            )
        case _:
            return (
                f"Configure an MCP stdio server named 'agentmesh' running:  {cmd}",
                None,
                mcp_servers,
            )


def rules_text() -> str:
    return (resources.files("agentmesh") / "templates" / "agent_rules.md").read_text(
        encoding="utf-8"
    )


def rules_path_for(tool: str) -> str | None:
    """Project-relative rules file each tool reads automatically."""
    match tool:
        case AgentTool.CLAUDE_CODE:
            return "CLAUDE.md"
        case AgentTool.CURSOR:
            return ".cursorrules"
        case AgentTool.GEMINI_CLI:
            return "GEMINI.md"
        case AgentTool.KIRO_CLI | AgentTool.KIRO_IDE:
            return ".kiro/steering/agentmesh.md"
        case AgentTool.CODEX_CLI | AgentTool.OPENCODE | AgentTool.ANTIGRAVITY | AgentTool.OPENHANDS:
            return "AGENTS.md"
        case AgentTool.VSCODE | AgentTool.VISUAL_STUDIO:
            return ".github/copilot-instructions.md"
        case AgentTool.WINDSURF:
            return ".windsurfrules"
        case _:
            return None


def write_rules(root: Path, path: str) -> str:
    """Create the rules file, or append the rules section to an existing one.

    Idempotent: a file already containing the sentinel is left untouched, so
    re-running init never duplicates the section or clobbers user content.
    """
    target = root / path
    if target.exists():
        existing = target.read_text(encoding="utf-8")
        if RULES_SENTINEL in existing:
            return "already present"
        target.write_text(existing.rstrip() + "\n\n" + rules_text(), encoding="utf-8")
        return "appended to"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rules_text(), encoding="utf-8")
    return "wrote"


def ensure_coordinator(url: str, project_id: str, name: str) -> str:
    """Ping the coordinator and pre-register the project (idempotent).

    Purely advisory — init succeeds either way; sessions self-register the
    project on first contact anyway.
    """
    try:
        with httpx.Client(base_url=url, timeout=PING_TIMEOUT_SECONDS) as client:
            ready = client.get("/readyz")
            if ready.status_code != 200:
                return f"coordinator at {url} is up but not ready (readyz={ready.status_code})"
            client.post("/api/v1/projects", json={"id": project_id, "name": name})
            return f"coordinator OK — project '{project_id}' registered"
    except httpx.HTTPError:
        return (
            f"coordinator not reachable at {url} — start it with "
            "'docker compose up -d' in the AgentMesh repo"
        )


def write_marker(root: Path, project_id: str, name: str, url: str, force: bool) -> Path:
    marker = root / ".agent" / "config.yaml"
    if marker.exists() and not force:
        raise SystemExit(f"{marker} already exists (use --force to overwrite)")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        yaml.safe_dump(
            {
                "project": {"id": project_id, "name": name},
                "coordinator": {"url": url},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return marker


def init_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="agentmesh-init",
        description="Connect this repository to an AgentMesh coordinator.",
    )
    parser.add_argument("--project-id", help="project slug (default: directory name)")
    parser.add_argument("--name", help="human project name (default: directory name)")
    parser.add_argument(
        "--url", default=DEFAULT_URL, help=f"coordinator URL (default: {DEFAULT_URL})"
    )
    parser.add_argument(
        "--tool",
        action="append",
        choices=["all", *(t.value for t in AgentTool if t != AgentTool.OTHER)],
        help="coding tool(s) to print MCP setup for (repeatable; 'all' = every tool)",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="also write project-scoped MCP config files where the tool supports them",
    )
    parser.add_argument(
        "--rules",
        action="store_true",
        help="write/append the AgentMesh rules section to each tool's rules file",
    )
    parser.add_argument(
        "--skip-check",
        action="store_true",
        help="do not contact the coordinator",
    )
    parser.add_argument("--force", action="store_true", help="overwrite existing files")
    args = parser.parse_args(argv)

    root = Path.cwd()
    project_id = slugify(args.project_id or root.name)
    name = args.name or root.name

    marker = write_marker(root, project_id, name, args.url, args.force)
    print(f"created {marker.relative_to(root)}  (project '{project_id}' @ {args.url})")
    if not args.skip_check:
        print(ensure_coordinator(args.url, project_id, name))

    tools = list(dict.fromkeys(args.tool or []))  # dedupe, keep order
    if "all" in tools:
        tools = [t.value for t in AgentTool if t != AgentTool.OTHER]

    server_dir = server_dir_hint()
    rules_done: set[str] = set()
    for tool in tools:
        instructions, config_path, content = snippet_for(tool, server_dir)
        print(f"\n--- {tool} ---")
        print(instructions)
        if args.rules:
            rules_path = rules_path_for(tool)
            if rules_path is not None and rules_path not in rules_done:
                rules_done.add(rules_path)
                print(f"  {write_rules(root, rules_path)} {rules_path}")
        if config_path is not None and args.write:
            target = root / config_path
            if target.exists() and target.read_text(encoding="utf-8").strip() == content.strip():
                # e.g. kiro-cli and kiro-ide share .kiro/settings/mcp.json
                print(f"  {config_path} already up to date")
            elif target.exists() and not args.force:
                print(f"  (skipped {config_path}: exists, use --force)")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content + "\n", encoding="utf-8")
                print(f"  wrote {config_path}")
        else:
            print(content)

    print(
        "\nNext: docker compose up -d (in the AgentMesh repo), then start your "
        "coding sessions in this directory. See docs/plugins.md for per-tool "
        "details and the agent rules template."
    )


if __name__ == "__main__":
    init_main()


def run() -> None:  # console-script entry point
    init_main()
