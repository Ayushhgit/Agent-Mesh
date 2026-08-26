"""MCP sidecar configuration.

Resolution order (first hit wins per field):

1. Environment: ``AGENTMESH_URL``, ``AGENTMESH_PROJECT``.
2. ``.agent/config.yaml`` found by walking up from the working directory —
   the only thing AgentMesh puts inside a user's repository.
3. Defaults: local coordinator, project named after the working directory.

So a coding session started anywhere inside a repo with an ``.agent/`` marker
automatically joins that repo's project.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

DEFAULT_URL = "http://localhost:8400"


@dataclass(slots=True)
class MCPConfig:
    coordinator_url: str
    project_id: str
    project_name: str | None


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", name.lower()).strip("-.")
    return slug or "default"


def find_marker(start: Path) -> Path | None:
    """Walk up from ``start`` looking for .agent/config.yaml."""
    for directory in [start, *start.parents]:
        candidate = directory / ".agent" / "config.yaml"
        if candidate.is_file():
            return candidate
    return None


def load_config(cwd: Path | None = None) -> MCPConfig:
    cwd = (cwd or Path.cwd()).resolve()

    url: str | None = None
    project_id: str | None = None
    project_name: str | None = None

    marker = find_marker(cwd)
    if marker is not None:
        data = yaml.safe_load(marker.read_text(encoding="utf-8")) or {}
        project = data.get("project") or {}
        coordinator = data.get("coordinator") or {}
        project_id = project.get("id")
        project_name = project.get("name")
        url = coordinator.get("url")

    url = os.environ.get("AGENTMESH_URL") or url or DEFAULT_URL
    project_id = os.environ.get("AGENTMESH_PROJECT") or project_id or slugify(cwd.name)

    return MCPConfig(
        coordinator_url=url.rstrip("/"),
        project_id=slugify(project_id),
        project_name=project_name,
    )
