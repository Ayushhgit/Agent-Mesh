from __future__ import annotations

from pathlib import Path

import pytest

from agentmesh.mcp_server.config import DEFAULT_URL, load_config, slugify
from agentmesh.mcp_server.main import DEFAULT_HTTP_PORT, parse_args


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTMESH_URL", raising=False)
    monkeypatch.delenv("AGENTMESH_PROJECT", raising=False)


def write_marker(root: Path) -> None:
    marker = root / ".agent"
    marker.mkdir()
    (marker / "config.yaml").write_text(
        "project:\n  id: my-app\n  name: My App\ncoordinator:\n  url: http://mesh:9000/\n",
        encoding="utf-8",
    )


def test_reads_marker_from_repo_root(tmp_path: Path) -> None:
    write_marker(tmp_path)
    config = load_config(tmp_path)
    assert config.project_id == "my-app"
    assert config.project_name == "My App"
    assert config.coordinator_url == "http://mesh:9000"  # trailing slash stripped


def test_walks_up_from_nested_directory(tmp_path: Path) -> None:
    write_marker(tmp_path)
    nested = tmp_path / "src" / "backend" / "api"
    nested.mkdir(parents=True)
    assert load_config(nested).project_id == "my-app"


def test_env_overrides_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_marker(tmp_path)
    monkeypatch.setenv("AGENTMESH_URL", "http://other:1234")
    monkeypatch.setenv("AGENTMESH_PROJECT", "Override Me")
    config = load_config(tmp_path)
    assert config.coordinator_url == "http://other:1234"
    assert config.project_id == "override-me"  # slugified


def test_defaults_to_directory_name(tmp_path: Path) -> None:
    repo = tmp_path / "My Cool_Repo"
    repo.mkdir()
    config = load_config(repo)
    assert config.coordinator_url == DEFAULT_URL
    assert config.project_id == "my-cool_repo"
    assert config.project_name is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Hello World", "hello-world"), ("--weird..", "weird"), ("", "default"), ("ÜBER", "ber")],
)
def test_slugify(raw: str, expected: str) -> None:
    assert slugify(raw) == expected


def test_cli_defaults_to_stdio() -> None:
    args = parse_args([])
    assert args.transport == "stdio"
    assert args.port == DEFAULT_HTTP_PORT


def test_cli_http_transport() -> None:
    args = parse_args(["--transport", "http", "--host", "0.0.0.0", "--port", "9000"])
    assert args.transport == "http"
    assert args.host == "0.0.0.0"
    assert args.port == 9000


def test_cli_rejects_unknown_transport() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--transport", "sse"])
