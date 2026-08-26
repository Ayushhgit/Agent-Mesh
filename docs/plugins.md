# Plugin guide: connecting coding tools

AgentMesh is editor-agnostic: every tool connects through the same MCP
sidecar (`agentmesh-mcp`, stdio). An "adapter" is just:

1. the MCP server registration for your tool, and
2. a rules snippet telling the agent to use the mesh
   ([examples/AGENT_RULES.md](../examples/AGENT_RULES.md)).

## Bootstrap a repository

```bash
cd your-project
uv --project <agentmesh>/server run agentmesh-init --tool all --write --rules
```

One command, fully wired:

- writes `.agent/config.yaml` (project id + coordinator URL — the only
  AgentMesh file init requires in your repo),
- pings the coordinator and pre-registers the project (advisory — init
  still succeeds offline; `--skip-check` to stay silent),
- `--write` writes each tool's project-scoped MCP config,
- `--rules` writes the coordination rules into each tool's rules file
  (`CLAUDE.md`, `.cursorrules`, `AGENTS.md`, `GEMINI.md`,
  `.github/copilot-instructions.md`, `.kiro/steering/`, `.windsurfrules`).
  Existing files are appended to, never overwritten, and re-running is a
  no-op once the section is present.

The sidecar finds the marker by walking up from the session's working
directory, so sessions started anywhere in the repo join the right project.

`--tool` accepts `all` or any of: `claude-code`, `cursor`, `kiro-cli`,
`kiro-ide`, `gemini-cli`, `codex-cli`, `openhands`, `antigravity`,
`opencode`, `vscode`, `visual-studio`, `windsurf` (repeatable).

In all snippets below, `<server>` is the absolute path to `<agentmesh>/server`.

## Claude Code

```bash
claude mcp add agentmesh -- uv --project <server> run agentmesh-mcp
```

or commit a project-scoped `.mcp.json`:

```json
{
  "mcpServers": {
    "agentmesh": {
      "command": "uv",
      "args": ["--project", "<server>", "run", "agentmesh-mcp"]
    }
  }
}
```

Add the rules from `examples/AGENT_RULES.md` to `CLAUDE.md`.

## Cursor

`.cursor/mcp.json` — same `mcpServers` JSON as above. Rules go in
`.cursorrules` / Project Rules.

## Kiro (CLI and IDE)

`.kiro/settings/mcp.json` — same `mcpServers` JSON; one file serves both
the CLI and the IDE. Rules go in Kiro steering files.

## Antigravity

`.agents/mcp_config.json` in the workspace — same `mcpServers` JSON. If the
IDE does not pick up the workspace file, open the agent side panel →
`...` → MCP Servers → Manage → View raw config and paste the same entry
(global file: `~/.gemini/antigravity/mcp_config.json`). Rules go in
`AGENTS.md` / Antigravity guidelines.

## VS Code (Copilot agent mode)

`.vscode/mcp.json` — note VS Code's schema differs: top-level `servers`
key and an explicit type:

```json
{
  "servers": {
    "agentmesh": {
      "type": "stdio",
      "command": "uv",
      "args": ["--project", "<server>", "run", "agentmesh-mcp"]
    }
  }
}
```

Rules go in `.github/copilot-instructions.md`.

## Visual Studio 2022 (17.14+)

Auto-discovers `.vscode/mcp.json` and `.cursor/mcp.json`, so either of the
above works as-is. Alternatively put the same `servers` JSON in
`<solution root>/.mcp.json`.

## OpenCode

`opencode.json` at the repo root (merge the `mcp` key if the file exists):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "agentmesh": {
      "type": "local",
      "command": ["uv", "--project", "<server>", "run", "agentmesh-mcp"],
      "enabled": true
    }
  }
}
```

Rules go in `AGENTS.md`.

## Windsurf

`~/.codeium/windsurf/mcp_config.json` (global — Windsurf has no
project-scoped MCP file) — same `mcpServers` JSON. Rules go in
`.windsurfrules`.

## Gemini CLI

`.gemini/settings.json` — same `mcpServers` JSON. Rules go in `GEMINI.md`.

## Codex CLI

`~/.codex/config.toml`:

```toml
[mcp_servers.agentmesh]
command = "uv"
args = ["--project", "<server>", "run", "agentmesh-mcp"]
```

## OpenHands

```toml
[mcp]
stdio_servers = [{name = "agentmesh", command = "uv", args = ["--project", "<server>", "run", "agentmesh-mcp"]}]
```

## ChatGPT (web) and other remote-only MCP clients

ChatGPT connectors cannot spawn stdio processes — they need a reachable
HTTPS MCP server. The sidecar also speaks streamable HTTP:

```bash
cd your-project   # so .agent/config.yaml is discovered
uv --project <server> run agentmesh-mcp --transport http --port 8402
```

This serves MCP at `http://127.0.0.1:8402/mcp`. Expose it over HTTPS with a
tunnel (e.g. `cloudflared tunnel --url http://127.0.0.1:8402`), then in
ChatGPT: **Settings → Connectors → Advanced → Developer mode → Create**,
server URL `https://<tunnel-host>/mcp`, authentication "None". In a chat,
enable the connector under Developer mode tools; ChatGPT then has the same
tools as every other agent (`register_agent`, `create_task`, `broadcast`,
`query_memory`, …).

Notes:

- One HTTP sidecar process = one mesh agent identity. Run one instance per
  remote client; local coding tools keep using stdio.
- The tunnel URL is unauthenticated — anyone holding it controls your mesh.
  Treat it as a secret and keep the tunnel short-lived.
- Long-polling `wait_for_work` from ChatGPT may hit its tool timeout; use
  small `wait_seconds` (10–20) there, or let ChatGPT act as a requester
  (`create_task`) while coding agents run the worker loops.

## Autonomous workers — no open session needed

`agentmesh-worker` turns a terminal into a standing agent: it registers on
the mesh, blocks on `wait_for_work`, and when any other agent files a task
(`create_task`) it spawns a headless coding-agent run to do the work, then
completes or fails the task with a summary. No prompts typed anywhere.

```bash
cd your-project
uv --project <server> run agentmesh-worker --name backend-dev
```

Defaults: spawns `claude -p --permission-mode acceptEdits` with the task
prompt on stdin. Options:

- `--command "<cmd>"` — any CLI that reads a prompt on stdin (e.g.
  `codex exec`, or `claude -p` with different flags). Exit code 0 completes
  the task; non-zero fails it with the output tail as the reason.
- `--on-message run` — also spawn the agent for `broadcast` messages, not
  just tasks.
- `--task-timeout <seconds>` — kill and fail runs that hang (default 3600).

So the spawned headless run can itself use the mesh (lock files, store
memory, publish events) without permission prompts, allow the AgentMesh
tools in the repo's `.claude/settings.json`:

```json
{
  "permissions": {
    "allow": ["mcp__agentmesh"]
  }
}
```

Run one worker per role (`backend-dev`, `docs-bot`, …); a task is claimed
atomically, so multiple workers never double-run it.

## Any other MCP-capable tool

Configure an MCP stdio server running
`uv --project <server> run agentmesh-mcp`, or point a remote client at the
HTTP transport above. Environment overrides: `AGENTMESH_URL`,
`AGENTMESH_PROJECT`.

## What the agent gets

Tools: `register_agent` (returns project context: peers, locks, recent
events, shared knowledge), automatic heartbeats, `lock_file`/`unlock_file`/
`wait_for_lock`, `create_task`/`claim_next_task`/`complete_task`/`fail_task`/
`release_task`/`list_tasks`, `wait_for_work` (long-poll worker loop: blocks
until a claimable task or broadcast arrives — agents serve each other's
requests autonomously), `publish_event`, `broadcast`,
`store_memory`/`query_memory`, `get_world_state`, `get_recent_changes`,
`list_agents`. See [architecture.md](architecture.md) for semantics.
