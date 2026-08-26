"""Entry point: ``agentmesh-mcp``.

Coding assistants configure this as an MCP server, e.g. for Claude Code:

    claude mcp add agentmesh -- uv run agentmesh-mcp

Two transports:

- ``stdio`` (default): one sidecar process per coding session, spawned by
  the tool itself.
- ``http``: a standalone streamable-HTTP MCP server for clients that can
  only reach remote servers (ChatGPT web connectors, hosted agents). One
  process = one mesh agent identity, so run one instance per remote client.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from agentmesh.mcp_server.bridge import CoordinatorBridge
from agentmesh.mcp_server.config import load_config
from agentmesh.mcp_server.server import build_server

DEFAULT_HTTP_PORT = 8402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="agentmesh-mcp", description="AgentMesh MCP sidecar")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="stdio for local coding tools; http serves streamable-HTTP at /mcp",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT)
    return parser.parse_args(argv)


def run() -> None:
    # stdout carries the MCP protocol in stdio mode — logs go to stderr only.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

    args = parse_args()
    config = load_config()
    bridge = CoordinatorBridge(config)
    server = build_server(bridge)
    try:
        if args.transport == "http":
            server.settings.host = args.host
            server.settings.port = args.port
            # Remote clients (ChatGPT connectors) reconnect freely; the mesh
            # identity lives in the bridge, not the MCP session.
            server.settings.stateless_http = True
            server.run(transport="streamable-http")
        else:
            server.run()  # stdio; blocks until the client disconnects
    finally:
        # Best-effort goodbye so locks free immediately instead of via TTL.
        asyncio.run(bridge.disconnect())


if __name__ == "__main__":
    run()
