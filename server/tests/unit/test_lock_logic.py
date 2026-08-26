"""Pure lock-manager logic: no database, no network."""

from __future__ import annotations

import uuid

import pytest

from agentmesh.domain.paths import normalize_path
from agentmesh.services.locks import wait_would_deadlock

A, B, C, D = (uuid.uuid4() for _ in range(4))


class TestNormalizePath:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("backend/auth.py", "backend/auth.py"),
            ("./backend/auth.py", "backend/auth.py"),
            ("backend//auth.py", "backend/auth.py"),
            ("backend\\auth.py", "backend/auth.py"),
            ("  src/main.ts  ", "src/main.ts"),
            ("a/./b/c", "a/b/c"),
        ],
    )
    def test_canonical_forms_collide(self, raw: str, expected: str) -> None:
        assert normalize_path(raw) == expected

    @pytest.mark.parametrize(
        "bad",
        ["", "   ", "/etc/passwd", "C:\\repo\\file.py", "../secrets.txt", "a/../../b", "./", "."],
    )
    def test_rejects_unsafe_paths(self, bad: str) -> None:
        with pytest.raises(ValueError):
            normalize_path(bad)


class TestDeadlockDetection:
    def test_no_waiters_no_deadlock(self) -> None:
        assert not wait_would_deadlock(A, {B}, {})

    def test_direct_cycle(self) -> None:
        # B waits on something A holds; A now wants what B holds.
        assert wait_would_deadlock(A, {B}, {B: {A}})

    def test_transitive_cycle(self) -> None:
        # C waits on B, B waits on A; A wants what C holds.
        assert wait_would_deadlock(A, {C}, {C: {B}, B: {A}})

    def test_chain_without_cycle(self) -> None:
        # B waits on C; A wants what B holds — no path back to A.
        assert not wait_would_deadlock(A, {B}, {B: {C}})

    def test_self_hold_is_not_deadlock(self) -> None:
        # Requester among holders (shared reentrant) is filtered out.
        assert not wait_would_deadlock(A, {A}, {})

    def test_diamond_no_cycle(self) -> None:
        assert not wait_would_deadlock(A, {B, C}, {B: {D}, C: {D}})

    def test_diamond_with_cycle(self) -> None:
        assert wait_would_deadlock(A, {B, C}, {B: {D}, C: {D}, D: {A}})
