"""Structured verdict, statistics, validation, and explanation result models."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .models import Schedule, SolverConfig


class SolverStatus(str, Enum):
    """Exact three-way solver verdict."""

    FEASIBLE = "FEASIBLE"
    PROVEN_INFEASIBLE = "PROVEN_INFEASIBLE"
    SEARCH_LIMIT_REACHED = "SEARCH_LIMIT_REACHED"


@dataclass
class SearchStatistics:
    """Telemetry recorded during constraint propagation and backtracking search."""

    nodes_explored: int = 0
    backtracks: int = 0
    pruned_candidates: int = 0
    propagation_operations: int = 0
    max_depth: int = 0
    elapsed_seconds: float = 0.0
    candidate_counts: dict[str, int] = field(default_factory=dict)
    total_candidates: int = 0
    peak_memory_kb: float = 0.0


@dataclass(frozen=True)
class ValidationErrorItem:
    """Single hard-constraint violation detected by the independent validator."""

    constraint: str
    program_ids: tuple[str, ...]
    description: str


@dataclass
class ValidationResult:
    """Structured result returned by ScheduleValidator."""

    is_valid: bool
    errors: list[ValidationErrorItem] = field(default_factory=list)
    checked_constraints: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class InfeasibilityExplanation:
    """Subset-minimal infeasibility explanation with explicit minimality verification."""

    conflicting_program_ids: list[str]
    involved_participants: list[str] = field(default_factory=list)
    involved_teams: list[str] = field(default_factory=list)
    involved_venues: list[str] = field(default_factory=list)
    constraint_summary: list[str] = field(default_factory=list)
    human_readable: str = ""
    reduced_problem_program_count: int = 0
    reduced_subproblem_infeasible: bool = False
    minimality_verified: bool = False
    minimality_check_details: str = ""
    explanation_budget_exhausted: bool = False


@dataclass
class SolverResult:
    """Structured output returned by every solver execution."""

    status: SolverStatus
    schedule: Schedule | None
    explanation: InfeasibilityExplanation | None
    statistics: SearchStatistics
    config: SolverConfig
    validation: ValidationResult | None = None
    warnings: list[str] = field(default_factory=list)
    message: str = ""
