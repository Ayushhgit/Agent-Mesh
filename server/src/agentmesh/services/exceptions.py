"""Domain exceptions. The API layer maps these to HTTP responses centrally."""

from __future__ import annotations


class DomainError(Exception):
    """Base for all coordinator domain errors."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(DomainError):
    """Requested entity does not exist."""


class ConflictError(DomainError):
    """Operation conflicts with current state (e.g. lock held, no-wait)."""


class DeadlockError(ConflictError):
    """Granting the wait would create a cycle; caller must release and retry."""


class ForbiddenError(DomainError):
    """Caller is not allowed to perform this operation on the entity."""
