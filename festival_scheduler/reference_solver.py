"""Exhaustive brute-force reference solver for small-instance differential testing."""
from __future__ import annotations

import time

from .candidate_generator import CandidateGenerator
from .constraints import (
    check_participant_pair_conflict,
    check_team_pair_conflict,
    check_venue_pair_conflict,
)
from .models import Program, Schedule, ScheduledProgram, SolverConfig
from .problem import SchedulingProblem
from .results import SearchStatistics, SolverResult, SolverStatus
from .validator import ScheduleValidator


class BruteForceReferenceSolver:
    """Simple exhaustive reference solver (zero bitmasks, zero AC-3, zero LCV)."""

    @classmethod
    def solve(
        cls,
        problem: SchedulingProblem,
        *,
        time_step_minutes: int = 1,
        max_time_seconds: float = 5.0,
    ) -> SolverResult:
        """Exhaustively search all assignments until the first valid schedule is found."""
        t0 = time.perf_counter()
        problem.validate_integrity()
        cfg = SolverConfig(
            time_step_minutes=time_step_minutes,
            include_boundary_candidates=True,
            max_candidates_per_program=None,
            max_time_seconds=max_time_seconds,
        )
        cset = CandidateGenerator.generate(problem, cfg)
        stats = SearchStatistics(
            candidate_counts={p.id: len(cset.candidates_by_program[p.id]) for p in problem.programs}
        )
        stats.total_candidates = sum(stats.candidate_counts.values())

        programs: list[Program] = list(problem.programs)
        chosen: list[tuple[Program, ScheduledProgram]] = []
        timed_out = False

        def backtrack(depth: int) -> bool:
            nonlocal timed_out
            if time.perf_counter() - t0 >= max_time_seconds:
                timed_out = True
                return False
            if depth == len(programs):
                return True

            prog = programs[depth]
            stats.max_depth = max(stats.max_depth, depth + 1)
            for cand in cset.candidates_by_program[prog.id]:
                stats.nodes_explored += 1
                conflict = False
                for prev_prog, prev_cand in chosen:
                    if (
                        check_venue_pair_conflict(prev_cand, cand, problem, p1=prev_prog, p2=prog) is not None
                        or check_participant_pair_conflict(prev_prog, prev_cand, prog, cand, problem) is not None
                        or check_team_pair_conflict(prev_prog, prev_cand, prog, cand) is not None
                    ):
                        conflict = True
                        break
                if conflict:
                    continue
                chosen.append((prog, cand))
                if backtrack(depth + 1):
                    return True
                chosen.pop()
                if timed_out:
                    return False
                stats.backtracks += 1
            return False

        found = backtrack(0)
        stats.elapsed_seconds = time.perf_counter() - t0

        if timed_out:
            return SolverResult(
                status=SolverStatus.SEARCH_LIMIT_REACHED,
                schedule=None,
                explanation=None,
                statistics=stats,
                config=cfg,
                message="Brute-force reference solver exceeded time limit.",
            )
        if found:
            sched = Schedule(assignments={p.id: a for p, a in chosen})
            val = ScheduleValidator.validate(problem, sched)
            return SolverResult(
                status=SolverStatus.FEASIBLE,
                schedule=sched,
                explanation=None,
                statistics=stats,
                config=cfg,
                validation=val,
                message="Brute-force found validated feasible schedule.",
            )
        return SolverResult(
            status=SolverStatus.PROVEN_INFEASIBLE if time_step_minutes <= 1 else SolverStatus.SEARCH_LIMIT_REACHED,
            schedule=None,
            explanation=None,
            statistics=stats,
            config=cfg,
            message="Brute-force exhausted all candidate combinations.",
        )
