"""Standalone constraint-based festival scheduling engine."""

from .engine import ConstraintScheduler
from .exceptions import (
    InvalidInputError,
    SchedulerError,
    SearchLimitExceededError,
    UnsatisfiableScheduleError,
)
from .models import (
    Assignment,
    ProgramSpec,
    ScheduleProblem,
    ScheduleResult,
    SolverConfig,
    SolverStats,
    TimeSlot,
    ValidationReport,
    VenueSpec,
    Violation,
)
from .validator import ScheduleValidator

__all__ = [
    "Assignment",
    "ConstraintScheduler",
    "InvalidInputError",
    "ProgramSpec",
    "ScheduleProblem",
    "ScheduleResult",
    "ScheduleValidator",
    "SchedulerError",
    "SearchLimitExceededError",
    "SolverConfig",
    "SolverStats",
    "TimeSlot",
    "UnsatisfiableScheduleError",
    "ValidationReport",
    "VenueSpec",
    "Violation",
]
