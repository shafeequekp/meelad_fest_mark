"""Lightweight pure-Python domain models for festival scheduling.

Time precision:
    All times are integer minutes measured from a festival start-time origin
    (for example, 09:00 = minute 0, 09:30 = minute 30, 10:00 = minute 60).
    Scheduled programs are represented as half-open intervals [start_time, end_time)
    at one-minute precision.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


def format_minute(minute: int, origin_hour: int = 9, origin_minute: int = 0) -> str:
    """Format an integer minute offset into HH:MM wall-clock representation."""
    total = origin_hour * 60 + origin_minute + minute
    hours, mins = divmod(total, 60)
    day_offset, hh = divmod(hours, 24)
    if day_offset > 0:
        return f"D+{day_offset} {hh:02d}:{mins:02d}"
    return f"{hh:02d}:{mins:02d}"


@dataclass(frozen=True)
class AvailabilityWindow:
    """Half-open availability interval [start, end) in integer minutes."""

    start: int
    end: int

    def contains_interval(self, start_time: int, end_time: int) -> bool:
        return self.start <= start_time and end_time <= self.end

    def overlaps(self, other: "AvailabilityWindow") -> bool:
        return self.start < other.end and other.start < self.end

    def intersect(self, other: "AvailabilityWindow") -> "AvailabilityWindow | None":
        lo = max(self.start, other.start)
        hi = min(self.end, other.end)
        return AvailabilityWindow(lo, hi) if lo < hi else None


@dataclass(frozen=True)
class Participant:
    """A student or performer who may participate in one or more programs."""

    id: str
    name: str = ""
    team_id: str | None = None
    availability: tuple[AvailabilityWindow, ...] = ()


@dataclass(frozen=True)
class Team:
    """A competing team / house with optional availability restrictions."""

    id: str
    name: str = ""
    availability: tuple[AvailabilityWindow, ...] = ()


@dataclass(frozen=True)
class Venue:
    """A festival stage or room with capacity, availability, and changeover buffer."""

    id: str
    name: str = ""
    capacity: int = 100
    availability: tuple[AvailabilityWindow, ...] = ()
    changeover_minutes: int = 0
    allowed_program_types: frozenset[str] = frozenset()
    supports_stage: bool = True
    supports_non_stage: bool = True


@dataclass(frozen=True)
class VenueTransition:
    """Transition rules between venues (walking/travel time and optional changeover).

    When ``from_venue_id == to_venue_id``, ``changeover_minutes`` overrides the
    venue's default changeover between consecutive programs at that venue, and
    ``travel_minutes`` sets any same-venue participant transition gap.
    When ``from_venue_id != to_venue_id``, ``travel_minutes`` enforces the
    walking/travel gap required for a participant moving from ``from_venue_id``
    to ``to_venue_id``. Supports asymmetric travel times.
    """

    from_venue_id: str
    to_venue_id: str
    travel_minutes: int = 0
    changeover_minutes: int | None = None


@dataclass(frozen=True)
class Program:
    """A festival competition/event modeled as a minute-precision duration interval."""

    id: str
    name: str
    duration: int
    eligible_venue_ids: frozenset[str] | None = None
    participant_ids: frozenset[str] = frozenset()
    team_ids: frozenset[str] = frozenset()
    team_id: str | None = None
    required_capacity: int | None = None
    earliest_start: int | None = None
    latest_finish: int | None = None
    availability: tuple[AvailabilityWindow, ...] = ()
    setup_minutes: int = 0
    program_type: str = "individual"
    non_stage: bool = False

    @property
    def all_team_ids(self) -> frozenset[str]:
        if self.team_id is None:
            return self.team_ids
        return self.team_ids | {self.team_id}

    @property
    def effective_capacity(self) -> int:
        if self.required_capacity is not None:
            return self.required_capacity
        if self.participant_ids:
            return len(self.participant_ids)
        return len(self.all_team_ids)


@dataclass(frozen=True)
class Festival:
    """Global festival scheduling parameters and time horizon."""

    name: str = "Meelad Fest"
    horizon_start: int = 0
    horizon_end: int = 480
    default_changeover_minutes: int = 0
    default_travel_minutes: int = 0


@dataclass(frozen=True)
class ScheduledProgram:
    """Concrete assignment of a program to a venue and half-open [start_time, end_time)."""

    program_id: str
    venue_id: str
    start_time: int
    end_time: int

    @property
    def duration(self) -> int:
        return self.end_time - self.start_time


@dataclass
class Schedule:
    """Complete mapping of program_id -> ScheduledProgram."""

    assignments: dict[str, ScheduledProgram] = field(default_factory=dict)

    def as_list(self) -> list[ScheduledProgram]:
        return sorted(
            self.assignments.values(),
            key=lambda a: (a.start_time, a.venue_id, a.program_id),
        )


@dataclass
class SolverConfig:
    """Configuration for candidate generation, search heuristics, and budgets."""

    max_time_seconds: float | None = 30.0
    max_nodes: int | None = 250_000
    max_candidates_per_program: int | None = None
    time_step_minutes: int = 1
    include_boundary_candidates: bool = True
    use_mrv: bool = True
    use_degree_tiebreaker: bool = True
    use_lcv: bool = True
    use_forward_checking: bool = True
    use_ac3_propagation: bool = True
    lcv_sample_cap: int = 24
    extract_minimal_explanation: bool = True
    explanation_time_seconds: float = 5.0
    explanation_max_nodes: int = 50_000
    track_memory: bool = False
    cancel_check: Callable[[], bool] | None = None
