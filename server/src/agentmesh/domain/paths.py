"""Repository-relative path normalization.

Locks key on paths, so two spellings of the same file must collide:
``backend\\auth.py``, ``./backend/auth.py`` and ``backend//auth.py`` all
normalize to ``backend/auth.py``. Absolute paths and traversal are rejected —
lock paths are always relative to the project root.
"""

from __future__ import annotations

MAX_PATH_LENGTH = 500


def normalize_path(raw: str) -> str:
    """Return the canonical form of a repo-relative path.

    Raises ValueError for absolute paths, drive letters, traversal (..),
    or an empty result.
    """
    path = raw.strip().replace("\\", "/")
    if not path:
        raise ValueError("path must not be empty")
    if path.startswith("/") or ":" in path:
        raise ValueError("path must be relative to the project root")

    segments = [seg for seg in path.split("/") if seg not in ("", ".")]
    if not segments:
        raise ValueError("path must not be empty")
    if ".." in segments:
        raise ValueError("path must not contain '..'")

    normalized = "/".join(segments)
    if len(normalized) > MAX_PATH_LENGTH:
        raise ValueError(f"path exceeds {MAX_PATH_LENGTH} characters")
    return normalized
