"""Modular hard-constraint checks for half-open [start_time, end_time) intervals."""
from __future__ import annotations

from .models import Program, ScheduledProgram, Venue
from .problem import SchedulingProblem


def intervals_overlap_with_gap(
    s1: int, e1: int, s2: int, e2: int, gap_1_to_2: int = 0, gap_2_to_1: int = 0
) -> bool:
    """True when two half-open intervals conflict given directional transition gaps.

    Two programs [s1, e1) and [s2, e2) do NOT conflict iff either:
      - p1 finishes + gap_1_to_2 <= s2, OR
      - p2 finishes + gap_2_to_1 <= s1.
    """
    return not (e1 + gap_1_to_2 <= s2 or e2 + gap_2_to_1 <= s1)


def check_venue_eligibility(program: Program, venue: Venue) -> str | None:
    """Verify venue eligibility, capacity, stage compatibility, and program type."""
    if program.eligible_venue_ids is not None and venue.id not in program.eligible_venue_ids:
        return f"Venue '{venue.id}' is not eligible for program '{program.id}'."
    needed = program.effective_capacity
    if needed > venue.capacity:
        return (
            f"Program '{program.id}' requires capacity {needed}, "
            f"exceeding venue '{venue.id}' capacity ({venue.capacity})."
        )
    if program.non_stage and not venue.supports_non_stage:
        return f"Non-stage program '{program.id}' cannot use stage-only venue '{venue.id}'."
    if not program.non_stage and not venue.supports_stage:
        return f"Stage program '{program.id}' cannot use non-stage-only venue '{venue.id}'."
    if venue.allowed_program_types and program.program_type not in venue.allowed_program_types:
        return (
            f"Program '{program.id}' type '{program.program_type}' is not allowed in venue '{venue.id}'."
        )
    return None


def check_assignment_windows(
    program: Program,
    venue: Venue,
    start_time: int,
    end_time: int,
    problem: SchedulingProblem,
) -> str | None:
    """Verify [start_time, end_time) fits festival, program, venue, participant, and team windows."""
    if end_time - start_time != program.duration:
        return (
            f"Program '{program.id}' has duration {program.duration}, "
            f"but interval [{start_time}, {end_time}) has length {end_time - start_time}."
        )
    if start_time < problem.festival.horizon_start or end_time > problem.festival.horizon_end:
        return (
            f"Program '{program.id}' [{start_time}, {end_time}) falls outside festival horizon "
            f"[{problem.festival.horizon_start}, {problem.festival.horizon_end})."
        )
    if program.earliest_start is not None and start_time < program.earliest_start:
        return (
            f"Program '{program.id}' starts at {start_time}, before earliest_start {program.earliest_start}."
        )
    if program.latest_finish is not None and end_time > program.latest_finish:
        return (
            f"Program '{program.id}' finishes at {end_time}, after latest_finish {program.latest_finish}."
        )
    if program.availability and not any(
        w.contains_interval(start_time, end_time) for w in program.availability
    ):
        return f"Program '{program.id}' [{start_time}, {end_time}) is outside program availability."

    if venue.availability and not any(
        w.contains_interval(start_time, end_time) for w in venue.availability
    ):
        return (
            f"Program '{program.id}' [{start_time}, {end_time}) is outside venue '{venue.id}' availability."
        )

    for pid in sorted(program.participant_ids):
        part = problem.participants.get(pid)
        if part and part.availability and not any(
            w.contains_interval(start_time, end_time) for w in part.availability
        ):
            return (
                f"Program '{program.id}' [{start_time}, {end_time}) violates availability of "
                f"participant '{pid}'."
            )

    for tid in sorted(program.all_team_ids):
        team = problem.teams.get(tid)
        if team and team.availability and not any(
            w.contains_interval(start_time, end_time) for w in team.availability
        ):
            return (
                f"Program '{program.id}' [{start_time}, {end_time}) violates availability of "
                f"team '{tid}'."
            )

    return None


def check_venue_pair_conflict(
    a1: ScheduledProgram,
    a2: ScheduledProgram,
    problem: SchedulingProblem,
    p1: Program | None = None,
    p2: Program | None = None,
) -> str | None:
    """Enforce venue non-overlap and same-venue changeover buffer (plus setup_minutes if any)."""
    if a1.venue_id != a2.venue_id:
        return None
    changeover = problem.get_venue_changeover(a1.venue_id)
    gap_1_to_2 = changeover + (p2.setup_minutes if p2 else 0)
    gap_2_to_1 = changeover + (p1.setup_minutes if p1 else 0)
    if intervals_overlap_with_gap(
        a1.start_time, a1.end_time, a2.start_time, a2.end_time, gap_1_to_2, gap_2_to_1
    ):
        return (
            f"Venue conflict/changeover violation at '{a1.venue_id}': "
            f"'{a1.program_id}' [{a1.start_time}, {a1.end_time}) and "
            f"'{a2.program_id}' [{a2.start_time}, {a2.end_time}) require changeover {changeover}m."
        )
    return None


def check_participant_pair_conflict(
    p1: Program,
    a1: ScheduledProgram,
    p2: Program,
    a2: ScheduledProgram,
    problem: SchedulingProblem,
) -> str | None:
    """Enforce participant non-overlap and directional inter-venue walking/travel time."""
    shared = p1.participant_ids & p2.participant_ids
    if not shared:
        return None
    travel_1_to_2 = problem.get_travel_time(a1.venue_id, a2.venue_id)
    travel_2_to_1 = problem.get_travel_time(a2.venue_id, a1.venue_id)
    if intervals_overlap_with_gap(
        a1.start_time, a1.end_time, a2.start_time, a2.end_time, travel_1_to_2, travel_2_to_1
    ):
        sample = sorted(shared)[:5]
        return (
            f"Participant/travel conflict between '{p1.id}' [{a1.start_time}, {a1.end_time})@{a1.venue_id} "
            f"and '{p2.id}' [{a2.start_time}, {a2.end_time})@{a2.venue_id} "
            f"(travel {travel_1_to_2}/{travel_2_to_1}m) for participant(s) {sample}."
        )
    return None


def check_team_pair_conflict(
    p1: Program,
    a1: ScheduledProgram,
    p2: Program,
    a2: ScheduledProgram,
) -> str | None:
    """Enforce team non-overlap across programs."""
    shared = p1.all_team_ids & p2.all_team_ids
    if not shared:
        return None
    if intervals_overlap_with_gap(a1.start_time, a1.end_time, a2.start_time, a2.end_time, 0, 0):
        sample = sorted(shared)[:5]
        return (
            f"Team overlap between '{p1.id}' [{a1.start_time}, {a1.end_time}) and "
            f"'{p2.id}' [{a2.start_time}, {a2.end_time}) for team(s) {sample}."
        )
    return None
