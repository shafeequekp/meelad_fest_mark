"""Custom exceptions for the constraint-based festival scheduling engine."""
from __future__ import annotations

from typing import Any


class SchedulerError(Exception):
    """Base exception for all scheduling engine errors."""


class InvalidInputError(SchedulerError):
    """Raised when the scheduling problem definition itself is malformed."""


class UnsatisfiableScheduleError(SchedulerError):
    """Raised when the problem is proven to have no valid schedule."""

    def __init__(
        self,
        message: str,
        conflicting_programs: list[str] | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.conflicting_programs = conflicting_programs or []
        self.diagnostics = diagnostics or {}


class SearchLimitExceededError(SchedulerError):
    """Raised when node or time search limits expire before proving feasibility/infeasibility."""

    def __init__(
        self,
        message: str,
        nodes_explored: int = 0,
        elapsed_seconds: float = 0.0,
        best_partial_count: int = 0,
        total_programs: int = 0,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.nodes_explored = nodes_explored
        self.elapsed_seconds = elapsed_seconds
        self.best_partial_count = best_partial_count
        self.total_programs = total_programs
