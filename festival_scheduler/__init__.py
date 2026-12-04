"""Standalone constraint-based festival scheduling library (zero Django dependencies)."""

from .candidate_generator import CandidateGenerator, CandidateSet
from .exceptions import CancelledError, InvalidProblemError, SchedulerError, ValidationError
from .explanations import InfeasibilityExplainer
from .models import (
    AvailabilityWindow,
    Festival,
    Participant,
    Program,
    Schedule,
    ScheduledProgram,
    SolverConfig,
    Team,
    Venue,
    VenueTransition,
    format_minute,
)
from .problem import SchedulingProblem
from .results import (
    InfeasibilityExplanation,
    SearchStatistics,
    SolverResult,
    SolverStatus,
    ValidationErrorItem,
    ValidationResult,
)
from .solver import FestivalSolver
from .validator import ScheduleValidator

__all__ = [
    "AvailabilityWindow",
    "CancelledError",
    "CandidateGenerator",
    "CandidateSet",
    "Festival",
    "FestivalSolver",
    "InfeasibilityExplainer",
    "InfeasibilityExplanation",
    "InvalidProblemError",
    "Participant",
    "Program",
    "Schedule",
    "ScheduledProgram",
    "ScheduleValidator",
    "SchedulerError",
    "SchedulingProblem",
    "SearchStatistics",
    "SolverConfig",
    "SolverResult",
    "SolverStatus",
    "Team",
    "ValidationError",
    "ValidationErrorItem",
    "ValidationResult",
    "Venue",
    "VenueTransition",
    "format_minute",
]
