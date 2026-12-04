"""Custom exceptions for the standalone festival scheduling library."""
from __future__ import annotations


class SchedulerError(Exception):
    """Base exception for all festival_scheduler errors."""


class InvalidProblemError(SchedulerError):
    """Raised when a SchedulingProblem fails structural or data integrity checks."""


class ValidationError(SchedulerError):
    """Raised when an independent schedule validation check fails unexpectedly."""


class CancelledError(SchedulerError):
    """Raised internally when a search cancellation callback triggers."""
