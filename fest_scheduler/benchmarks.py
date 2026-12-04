"""Large-scale synthetic festival generator and benchmark runner."""
from __future__ import annotations

import random
from dataclasses import dataclass

from .engine import ConstraintScheduler
from .models import (
    ProgramSpec,
    ScheduleProblem,
    SolverConfig,
    TimeSlot,
    VenueSpec,
)
from .validator import ScheduleValidator


@dataclass
class BenchmarkReport:
    """Measured results from running a synthetic festival scheduling benchmark."""

    program_count: int
    venue_count: int
    participant_count: int
    team_count: int
    day_count: int
    slots_per_day: int
    status: str
    execution_seconds: float
    nodes_explored: int
    backtracks: int
    pruned_branches: int
    scheduled_programs: int
    unscheduled_programs: int
    hard_violations: int
    peak_memory_kb: float
    soft_penalty: float
    fallback_used: bool


def generate_synthetic_festival(
    num_programs: int = 200,
    num_venues: int = 20,
    num_participants: int = 2000,
    num_teams: int = 10,
    num_days: int = 2,
    slots_per_day: int = 16,
    slot_minutes: int = 30,
    seed: int = 2026,
) -> ScheduleProblem:
    """Build a realistic large-scale festival problem (default: 200 programs, 20 venues, 2000 participants)."""
    rng = random.Random(seed)

    slots: list[TimeSlot] = []
    idx = 0
    for day in range(1, num_days + 1):
        for s in range(slots_per_day):
            start_min = 9 * 60 + s * slot_minutes
            end_min = start_min + slot_minutes
            slots.append(
                TimeSlot(
                    slot_index=idx,
                    day_id=day,
                    day_label=f"Day {day}",
                    start_minute=start_min,
                    end_minute=end_min,
                )
            )
            idx += 1

    all_slot_indices = frozenset(s.slot_index for s in slots)
    categories = ("Senior", "Junior", "Subjunior", "Kiddies", "General")

    venues: list[VenueSpec] = []
    for v_id in range(1, num_venues + 1):
        # Vary venue capacities (40 to 250) and realistic partial availability
        capacity = 40 + (v_id % 6) * 40
        if v_id % 5 == 0:
            # 20% of venues have morning/afternoon partial availability
            avail = frozenset(
                s.slot_index
                for s in slots
                if s.start_minute < 15 * 60
            )
        else:
            avail = all_slot_indices
        venues.append(
            VenueSpec(
                venue_id=v_id,
                name=f"Venue {v_id:02d}",
                capacity=capacity,
                available_slot_indices=avail,
                preferred_categories=frozenset({categories[v_id % len(categories)]}),
            )
        )

    # Assign 2,000 participants across teams
    student_team_map: dict[int, int] = {
        sid: ((sid - 1) % num_teams) + 1 for sid in range(1, num_participants + 1)
    }

    programs: list[ProgramSpec] = []
    # Distribute programs across individual (~70%), group (~20%), and general (~10%)
    for p_id in range(1, num_programs + 1):
        is_general = (p_id % 10 == 0)
        is_group = (not is_general) and (p_id % 5 == 0)
        non_stage = (p_id % 4 == 0)
        cat = categories[p_id % len(categories)]
        # Mix 30, 60, and 90 minute durations (1, 2, or 3 slots)
        dur_slots = 1 if p_id % 3 != 0 else (2 if p_id % 6 != 0 else 3)
        dur_minutes = dur_slots * slot_minutes

        if is_general:
            # 2-4 teams compete in a general program
            chosen_teams = frozenset(rng.sample(range(1, num_teams + 1), k=min(3, num_teams)))
            chosen_students: frozenset[int] = frozenset()
            p_count = 30
        elif is_group:
            # 2-3 teams with 4 students each (8-12 students)
            chosen_teams_list = rng.sample(range(1, num_teams + 1), k=min(2, num_teams))
            chosen_teams = frozenset(chosen_teams_list)
            studs: set[int] = set()
            for t_id in chosen_teams_list:
                team_students = [sid for sid, tid in student_team_map.items() if tid == t_id]
                studs.update(rng.sample(team_students, k=min(4, len(team_students))))
            chosen_students = frozenset(studs)
            p_count = len(chosen_students)
        else:
            # Individual program: 8-18 students sampled from the 2,000 participants
            k = rng.randint(8, 18)
            chosen_students = frozenset(rng.sample(range(1, num_participants + 1), k=k))
            chosen_teams = frozenset()
            p_count = len(chosen_students)

        # Give ~15% of programs an availability window (morning or afternoon)
        earliest = None
        latest = None
        if p_id % 7 == 0:
            earliest = 9 * 60
            latest = 14 * 60

        programs.append(
            ProgramSpec(
                program_id=p_id,
                title=f"Program {p_id:03d}",
                duration_slots=dur_slots,
                duration_minutes=dur_minutes,
                student_ids=chosen_students,
                team_ids=chosen_teams,
                participant_count=p_count,
                is_group=is_group,
                is_general=is_general,
                non_stage=non_stage,
                category=cat,
                earliest_start_minute=earliest,
                latest_end_minute=latest,
                student_team_map=student_team_map if is_group else {},
            )
        )

    return ScheduleProblem(
        programs=programs,
        venues=venues,
        slots=slots,
        slot_minutes=slot_minutes,
    )


def run_benchmark(
    num_programs: int = 200,
    num_venues: int = 20,
    num_participants: int = 2000,
    config: SolverConfig | None = None,
    seed: int = 2026,
) -> BenchmarkReport:
    """Execute the scheduling benchmark and independently validate the resulting schedule."""
    problem = generate_synthetic_festival(
        num_programs=num_programs,
        num_venues=num_venues,
        num_participants=num_participants,
        seed=seed,
    )
    cfg = config or SolverConfig(
        max_nodes=300_000,
        time_limit_seconds=15.0,
        track_memory=True,
    )
    scheduler = ConstraintScheduler(cfg)
    result = scheduler.solve(problem)
    report = ScheduleValidator.validate(problem, result.assignments, require_complete=True)

    return BenchmarkReport(
        program_count=num_programs,
        venue_count=num_venues,
        participant_count=num_participants,
        team_count=10,
        day_count=2,
        slots_per_day=16,
        status=result.status,
        execution_seconds=result.stats.elapsed_seconds,
        nodes_explored=result.stats.nodes_explored,
        backtracks=result.stats.backtracks,
        pruned_branches=result.stats.pruned_branches,
        scheduled_programs=report.scheduled_programs,
        unscheduled_programs=report.unscheduled_programs,
        hard_violations=report.hard_violation_count,
        peak_memory_kb=result.stats.peak_memory_kb,
        soft_penalty=result.stats.soft_penalty,
        fallback_used=result.stats.fallback_used,
    )


if __name__ == "__main__":
    br = run_benchmark()
    print("=== Meelad Fest Scheduler Benchmark (200 Programs / 20 Venues / 2,000 Participants) ===")
    for field_name, val in br.__dict__.items():
        print(f"{field_name}: {val}")
