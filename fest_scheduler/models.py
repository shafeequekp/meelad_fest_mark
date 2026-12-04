"""Domain data models for the pure-Python scheduling engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def format_minutes(minutes: int) -> str:
    """Format minutes-since-midnight as 24-hour HH:MM."""
    hours, mins = divmod(minutes, 60)
    return f"{hours:02d}:{mins:02d}"


@dataclass(frozen=True)
class TimeSlot:
    """A single discrete scheduling slot belonging to a festival day."""

    slot_index: int
    day_id: int
    day_label: str
    start_minute: int
    end_minute: int

    @property
    def duration_minutes(self) -> int:
        return self.end_minute - self.start_minute

    @property
    def label(self) -> str:
        return f"{format_minutes(self.start_minute)}–{format_minutes(self.end_minute)}"


@dataclass(frozen=True)
class VenueSpec:
    """Venue specification including capacity, availability, and soft preferences."""

    venue_id: int
    name: str
    capacity: int
    available_slot_indices: frozenset[int]
    preferred_categories: frozenset[str] = field(default_factory=frozenset)
    supports_stage: bool = True
    supports_non_stage: bool = True


@dataclass(frozen=True)
class ProgramSpec:
    """Program specification with duration, participants, teams, and availability."""

    program_id: int
    title: str
    duration_slots: int
    duration_minutes: int
    student_ids: frozenset[int] = field(default_factory=frozenset)
    team_ids: frozenset[int] = field(default_factory=frozenset)
    participant_count: int = 0
    is_group: bool = False
    is_general: bool = False
    non_stage: bool = False
    category: str = ""
    allowed_day_ids: frozenset[int] | None = None
    earliest_start_minute: int | None = None
    latest_end_minute: int | None = None
    allowed_slot_indices: frozenset[int] | None = None
    preferred_venue_ids: frozenset[int] = field(default_factory=frozenset)
    student_team_map: dict[int, int] = field(default_factory=dict)

    @property
    def effective_participant_count(self) -> int:
        if self.participant_count > 0:
            return self.participant_count
        if self.student_ids:
            return len(self.student_ids)
        return len(self.team_ids)


@dataclass(frozen=True)
class Assignment:
    """A concrete assignment of one program to a venue and contiguous slot span."""

    program_id: int
    venue_id: int
    day_id: int
    start_slot_index: int
    end_slot_index: int  # exclusive
    start_minute: int
    end_minute: int


@dataclass
class ScheduleProblem:
    """Complete input specification for the constraint-based scheduler."""

    programs: list[ProgramSpec]
    venues: list[VenueSpec]
    slots: list[TimeSlot]
    slot_minutes: int = 30
    fixed_assignments: dict[int, Assignment] = field(default_factory=dict)

    def program_map(self) -> dict[int, ProgramSpec]:
        return {p.program_id: p for p in self.programs}

    def venue_map(self) -> dict[int, VenueSpec]:
        return {v.venue_id: v for v in self.venues}

    def slot_map(self) -> dict[int, TimeSlot]:
        return {s.slot_index: s for s in self.slots}


@dataclass
class SolverConfig:
    """Configuration for backtracking search, heuristics, and bounded limits."""

    max_nodes: int = 250_000
    time_limit_seconds: float = 15.0
    use_mrv: bool = True
    use_degree: bool = True
    use_lcv: bool = True
    use_forward_checking: bool = True
    enable_bounded_fallback: bool = True
    optimize_soft_constraints: bool = True
    soft_optimization_steps: int = 300
    lcv_candidate_cap: int = 24
    track_memory: bool = False
    random_seed: int = 42


@dataclass
class SolverStats:
    """Telemetry captured during a scheduling run."""

    status: str  # "feasible" | "unsatisfiable" | "search_limit_reached"
    nodes_explored: int = 0
    backtracks: int = 0
    pruned_branches: int = 0
    elapsed_seconds: float = 0.0
    peak_memory_kb: float = 0.0
    soft_penalty: float = 0.0
    hard_violations: int = 0
    fallback_used: bool = False


@dataclass(frozen=True)
class Violation:
    """Single hard-constraint violation reported by the independent validator."""

    constraint: str
    program_ids: tuple[int, ...]
    description: str
    severity: str = "hard"


@dataclass
class ValidationReport:
    """Structured report produced by the independent schedule validator."""

    total_programs: int
    scheduled_programs: int
    unscheduled_programs: int
    hard_violation_count: int
    violations: list[Violation] = field(default_factory=list)
    soft_metrics: dict[str, float] = field(default_factory=dict)
    is_valid: bool = False
    summary: str = ""


@dataclass
class ScheduleResult:
    """Complete output returned by the scheduling engine."""

    status: str  # "feasible" | "unsatisfiable" | "search_limit_reached"
    assignments: dict[int, Assignment]
    unscheduled_program_ids: list[int]
    stats: SolverStats
    explanation: str
    soft_metrics: dict[str, float] = field(default_factory=dict)
    validation_report: ValidationReport | None = None
