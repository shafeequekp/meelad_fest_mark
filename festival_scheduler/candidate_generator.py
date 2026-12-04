"""Deterministic minute-precision candidate generator."""
from __future__ import annotations

from dataclasses import dataclass

from .constraints import check_venue_eligibility
from .models import Program, ScheduledProgram, SolverConfig
from .problem import SchedulingProblem


@dataclass(frozen=True)
class CandidateSet:
    """Deterministic finite candidate list per program plus metadata."""

    candidates_by_program: dict[str, list[ScheduledProgram]]
    truncated_programs: list[str]
    empty_reasons: dict[str, str]


class CandidateGenerator:
    """Generates deterministic valid [start, end) candidate intervals per program."""

    @classmethod
    def generate(cls, problem: SchedulingProblem, config: SolverConfig) -> CandidateSet:
        """Build valid unary candidates for every program in ``problem``."""
        step = max(1, int(config.time_step_minutes))
        candidates_by_program: dict[str, list[ScheduledProgram]] = {}
        truncated_programs: list[str] = []
        empty_reasons: dict[str, str] = {}

        # Precompute characteristic shift deltas (durations + transitions) so exact
        # minute boundary transitions (e.g. dur=23 + travel=7 = 30) are generated
        # even when time_step_minutes > 1.
        boundary_offsets: set[int] = {0}
        if config.include_boundary_candidates and step > 1:
            durations = sorted({p.duration for p in problem.programs})
            changeovers = sorted(
                {problem.get_venue_changeover(v.id) for v in problem.venues}
                | {problem.festival.default_changeover_minutes}
            )
            travels = sorted(
                {tr.travel_minutes for tr in problem.transitions}
                | {problem.festival.default_travel_minutes, 0}
            )
            gaps = sorted(set(changeovers) | set(travels))
            for d in durations[:12]:
                boundary_offsets.add(d)
                for g in gaps[:8]:
                    boundary_offsets.add(d + g)

        for prog in problem.programs:
            prog_candidates: list[ScheduledProgram] = []
            eligible_venues = [
                v for v in problem.venues
                if check_venue_eligibility(prog, v) is None
            ]
            if not eligible_venues:
                empty_reasons[prog.id] = (
                    f"Program '{prog.name}' ({prog.id}) has no eligible venue meeting capacity "
                    f"({prog.effective_capacity}) and venue constraints."
                )
                candidates_by_program[prog.id] = []
                continue

            for venue in sorted(eligible_venues, key=lambda v: v.id):
                windows = problem.effective_venue_windows(prog, venue)
                for win in windows:
                    latest_start = win.end - prog.duration
                    if latest_start < win.start:
                        continue
                    # Account for program setup requirement if placed after another
                    start_points: set[int] = set()
                    t = win.start
                    while t <= latest_start:
                        start_points.add(t)
                        t += step
                    start_points.add(latest_start)

                    if config.include_boundary_candidates and step > 1:
                        for off in boundary_offsets:
                            cand_t = win.start + off
                            if win.start <= cand_t <= latest_start:
                                start_points.add(cand_t)

                    for s in sorted(start_points):
                        prog_candidates.append(
                            ScheduledProgram(
                                program_id=prog.id,
                                venue_id=venue.id,
                                start_time=s,
                                end_time=s + prog.duration,
                            )
                        )

            # Deterministic canonical ordering: (start_time, venue_id)
            prog_candidates.sort(key=lambda c: (c.start_time, c.venue_id))

            if (
                config.max_candidates_per_program is not None
                and len(prog_candidates) > config.max_candidates_per_program
            ):
                prog_candidates = prog_candidates[: config.max_candidates_per_program]
                truncated_programs.append(prog.id)

            if not prog_candidates:
                empty_reasons[prog.id] = (
                    f"Program '{prog.name}' ({prog.id}, duration {prog.duration}m) has no valid "
                    "candidate start time inside intersecting program/venue/participant/team availability."
                )
            candidates_by_program[prog.id] = prog_candidates

        return CandidateSet(
            candidates_by_program=candidates_by_program,
            truncated_programs=truncated_programs,
            empty_reasons=empty_reasons,
        )
