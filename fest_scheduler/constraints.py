"""Constraint modeling, conflict-graph construction, and soft-cost evaluation."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from .exceptions import InvalidInputError
from .models import (
    Assignment,
    ProgramSpec,
    ScheduleProblem,
    TimeSlot,
    VenueSpec,
)


@dataclass
class CompiledProblem:
    """Precomputed bitmask and graph structures for fast constraint propagation."""

    problem: ScheduleProblem
    program_by_id: dict[int, ProgramSpec]
    venue_by_id: dict[int, VenueSpec]
    slot_by_index: dict[int, TimeSlot]
    conflict_neighbors: dict[int, set[int]]
    initial_domains: dict[int, dict[int, int]]  # program_id -> {venue_id: start_slot_bitmask}
    span_masks: dict[tuple[int, int], int]      # (start_slot, duration_slots) -> occupied_slot_bitmask
    forbid_masks: dict[tuple[int, int, int], int]  # (start_s, dur_p, dur_q) -> forbidden start mask for q
    domain_empty_reasons: dict[int, str]
    day_slot_masks: dict[int, int]              # day_id -> bitmask of all slots on that day


def span_mask(start_slot: int, duration_slots: int) -> int:
    """Return bitmask with bits [start_slot, start_slot + duration_slots) set."""
    return ((1 << duration_slots) - 1) << start_slot


def forbid_start_mask(start_s: int, dur_p: int, dur_q: int) -> int:
    """Return bitmask of start slots s2 for program q (duration dur_q) that overlap [start_s, start_s + dur_p)."""
    low = max(0, start_s - dur_q + 1)
    high = start_s + dur_p
    return ((1 << (high - low)) - 1) << low


def validate_problem_inputs(problem: ScheduleProblem) -> None:
    """Verify structural integrity of inputs before building solver domains."""
    if not problem.slots:
        raise InvalidInputError("Schedule problem must define at least one time slot.")
    if not problem.venues and problem.programs:
        raise InvalidInputError("Schedule problem must define at least one venue.")

    seen_slots: set[int] = set()
    for slot in problem.slots:
        if slot.slot_index < 0:
            raise InvalidInputError(f"Slot index must be non-negative, got {slot.slot_index}.")
        if slot.slot_index in seen_slots:
            raise InvalidInputError(f"Duplicate slot index {slot.slot_index}.")
        if slot.end_minute <= slot.start_minute:
            raise InvalidInputError(f"Slot {slot.slot_index} must have end_minute > start_minute.")
        seen_slots.add(slot.slot_index)

    seen_venues: set[int] = set()
    for venue in problem.venues:
        if venue.venue_id in seen_venues:
            raise InvalidInputError(f"Duplicate venue_id {venue.venue_id}.")
        if venue.capacity < 0:
            raise InvalidInputError(f"Venue {venue.name} has negative capacity {venue.capacity}.")
        seen_venues.add(venue.venue_id)

    seen_progs: set[int] = set()
    for prog in problem.programs:
        if prog.program_id in seen_progs:
            raise InvalidInputError(f"Duplicate program_id {prog.program_id}.")
        if prog.duration_slots < 1:
            raise InvalidInputError(f"Program '{prog.title}' must occupy at least 1 slot.")
        if prog.duration_minutes < 1:
            raise InvalidInputError(f"Program '{prog.title}' must have positive duration_minutes.")
        if prog.student_team_map:
            for sid, tid in prog.student_team_map.items():
                if prog.is_group and prog.team_ids and sid in prog.student_ids and tid not in prog.team_ids:
                    raise InvalidInputError(
                        f"Group program '{prog.title}' has student {sid} from team {tid} "
                        "which is not in the program's team_ids."
                    )
        seen_progs.add(prog.program_id)


def build_conflict_graph(programs: list[ProgramSpec]) -> dict[int, set[int]]:
    """Build adjacency map of programs sharing at least one student or team."""
    by_student: dict[int, list[int]] = defaultdict(list)
    by_team: dict[int, list[int]] = defaultdict(list)
    neighbors: dict[int, set[int]] = {p.program_id: set() for p in programs}

    for prog in programs:
        for sid in prog.student_ids:
            by_student[sid].append(prog.program_id)
        for tid in prog.team_ids:
            by_team[tid].append(prog.program_id)

    for group in list(by_student.values()) + list(by_team.values()):
        if len(group) < 2:
            continue
        for i, pid in enumerate(group):
            for other in group[i + 1 :]:
                neighbors[pid].add(other)
                neighbors[other].add(pid)

    return neighbors


def _slot_span_is_contiguous(
    slot_by_index: dict[int, TimeSlot],
    start_idx: int,
    duration_slots: int,
) -> bool:
    """True when slots [start_idx, start_idx + duration_slots) exist contiguously on one day."""
    first = slot_by_index.get(start_idx)
    if first is None:
        return False
    prev = first
    for offset in range(1, duration_slots):
        nxt = slot_by_index.get(start_idx + offset)
        if nxt is None:
            return False
        if nxt.day_id != first.day_id:
            return False
        if nxt.start_minute != prev.end_minute:
            return False
        prev = nxt
    return True


def compile_problem(problem: ScheduleProblem) -> CompiledProblem:
    """Precompute domains, bitmasks, and conflict graph for a ScheduleProblem."""
    validate_problem_inputs(problem)

    program_by_id = problem.program_map()
    venue_by_id = problem.venue_map()
    slot_by_index = problem.slot_map()
    conflict_neighbors = build_conflict_graph(problem.programs)

    day_slot_masks: dict[int, int] = defaultdict(int)
    for slot in problem.slots:
        day_slot_masks[slot.day_id] |= (1 << slot.slot_index)

    sorted_slot_indices = sorted(slot_by_index.keys())
    initial_domains: dict[int, dict[int, int]] = {}
    domain_empty_reasons: dict[int, str] = {}
    span_masks: dict[tuple[int, int], int] = {}
    forbid_masks: dict[tuple[int, int, int], int] = {}

    durations_present = {p.duration_slots for p in problem.programs}
    # Precompute valid contiguous start slots per duration
    contiguous_starts_by_dur: dict[int, list[int]] = {}
    for dur in durations_present:
        valid_starts = []
        for s_idx in sorted_slot_indices:
            if _slot_span_is_contiguous(slot_by_index, s_idx, dur):
                valid_starts.append(s_idx)
                span_masks[(s_idx, dur)] = span_mask(s_idx, dur)
        contiguous_starts_by_dur[dur] = valid_starts

    # Precompute forbid_masks for fast forward checking
    for dur_p in durations_present:
        for s_idx in contiguous_starts_by_dur[dur_p]:
            for dur_q in durations_present:
                forbid_masks[(s_idx, dur_p, dur_q)] = forbid_start_mask(s_idx, dur_p, dur_q)

    max_venue_capacity = max((v.capacity for v in problem.venues), default=0)

    for prog in problem.programs:
        dur = prog.duration_slots
        needed_cap = prog.effective_participant_count
        prog_domains: dict[int, int] = {}

        # Filter contiguous starts by program availability (Constraint G)
        prog_valid_starts: list[int] = []
        for s_idx in contiguous_starts_by_dur[dur]:
            start_slot = slot_by_index[s_idx]
            end_slot = slot_by_index[s_idx + dur - 1]
            if prog.allowed_day_ids is not None and start_slot.day_id not in prog.allowed_day_ids:
                continue
            if prog.earliest_start_minute is not None and start_slot.start_minute < prog.earliest_start_minute:
                continue
            if prog.latest_end_minute is not None and end_slot.end_minute > prog.latest_end_minute:
                continue
            if prog.allowed_slot_indices is not None:
                if any((s_idx + off) not in prog.allowed_slot_indices for off in range(dur)):
                    continue
            prog_valid_starts.append(s_idx)

        if not prog_valid_starts:
            domain_empty_reasons[prog.program_id] = (
                f"Program '{prog.title}' (duration {dur} slot(s) / {prog.duration_minutes}m) "
                "has no valid contiguous time window respecting its availability restrictions."
            )
            initial_domains[prog.program_id] = {}
            continue

        cap_venues = [v for v in problem.venues if needed_cap <= v.capacity]
        if not cap_venues:
            domain_empty_reasons[prog.program_id] = (
                f"Program '{prog.title}' requires capacity for {needed_cap} participants, "
                f"exceeding the largest venue capacity ({max_venue_capacity})."
            )
            initial_domains[prog.program_id] = {}
            continue

        for venue in cap_venues:
            # Stage/non-stage hard support if explicitly disallowed
            if prog.non_stage and not venue.supports_non_stage:
                continue
            if not prog.non_stage and not venue.supports_stage:
                continue
            mask = 0
            avail = venue.available_slot_indices
            for s_idx in prog_valid_starts:
                if all((s_idx + off) in avail for off in range(dur)):
                    mask |= (1 << s_idx)
            if mask:
                prog_domains[venue.venue_id] = mask

        if not prog_domains:
            domain_empty_reasons[prog.program_id] = (
                f"Program '{prog.title}' has no venue with sufficient capacity ({needed_cap}) "
                f"and {dur} contiguous available slot(s) within the program's allowed window."
            )
        initial_domains[prog.program_id] = prog_domains

    return CompiledProblem(
        problem=problem,
        program_by_id=program_by_id,
        venue_by_id=venue_by_id,
        slot_by_index=slot_by_index,
        conflict_neighbors=conflict_neighbors,
        initial_domains=initial_domains,
        span_masks=span_masks,
        forbid_masks=forbid_masks,
        domain_empty_reasons=domain_empty_reasons,
        day_slot_masks=dict(day_slot_masks),
    )


def evaluate_soft_metrics(
    compiled: CompiledProblem,
    assignments: Iterable[Assignment],
) -> dict[str, float]:
    """Compute soft-constraint optimization metrics (lower penalty is better).

    Metrics tracked:
    - ``participant_gap_minutes``: total idle gap minutes between consecutive programs for students.
    - ``team_gap_minutes``: total idle gap minutes between consecutive programs for teams.
    - ``team_venue_switches``: number of venue changes across consecutive same-day team programs.
    - ``venue_suitability_penalty``: mismatches with preferred venues or categories.
    - ``venue_utilization_imbalance``: standard-deviation-like spread of venue usage.
    - ``total_soft_penalty``: weighted sum used for solver ranking.
    """
    assignment_list = list(assignments)
    student_events: dict[tuple[int, int], list[tuple[int, int, int]]] = defaultdict(list)
    team_events: dict[tuple[int, int], list[tuple[int, int, int]]] = defaultdict(list)
    venue_slots: dict[int, int] = {v.venue_id: 0 for v in compiled.problem.venues}
    suitability_penalty = 0.0

    for a in assignment_list:
        prog = compiled.program_by_id[a.program_id]
        venue = compiled.venue_by_id[a.venue_id]
        venue_slots[a.venue_id] = venue_slots.get(a.venue_id, 0) + prog.duration_slots

        if prog.preferred_venue_ids and a.venue_id not in prog.preferred_venue_ids:
            suitability_penalty += 5.0
        if venue.preferred_categories and prog.category and prog.category not in venue.preferred_categories:
            suitability_penalty += 2.0

        for sid in prog.student_ids:
            student_events[(sid, a.day_id)].append((a.start_minute, a.end_minute, a.venue_id))
        for tid in prog.team_ids:
            team_events[(tid, a.day_id)].append((a.start_minute, a.end_minute, a.venue_id))

    participant_gap_minutes = 0.0
    excess_wait_penalty = 0.0
    for events in student_events.values():
        if len(events) < 2:
            continue
        events.sort()
        for i in range(1, len(events)):
            gap = max(0, events[i][0] - events[i - 1][1])
            participant_gap_minutes += gap
            if gap > 120:
                excess_wait_penalty += (gap - 120) * 0.5

    team_gap_minutes = 0.0
    team_venue_switches = 0.0
    for events in team_events.values():
        if len(events) < 2:
            continue
        events.sort()
        for i in range(1, len(events)):
            gap = max(0, events[i][0] - events[i - 1][1])
            team_gap_minutes += gap
            if events[i][2] != events[i - 1][2]:
                team_venue_switches += 1.0

    counts = list(venue_slots.values())
    imbalance = 0.0
    if counts:
        mean = sum(counts) / len(counts)
        imbalance = sum((c - mean) ** 2 for c in counts) / len(counts)

    total = (
        participant_gap_minutes * 0.05
        + excess_wait_penalty * 0.1
        + team_gap_minutes * 0.02
        + team_venue_switches * 2.0
        + suitability_penalty
        + imbalance * 0.5
    )

    return {
        "participant_gap_minutes": round(participant_gap_minutes, 2),
        "team_gap_minutes": round(team_gap_minutes, 2),
        "team_venue_switches": round(team_venue_switches, 2),
        "venue_suitability_penalty": round(suitability_penalty, 2),
        "venue_utilization_imbalance": round(imbalance, 2),
        "total_soft_penalty": round(total, 2),
    }
