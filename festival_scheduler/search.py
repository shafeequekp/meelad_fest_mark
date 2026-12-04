"""Trail-backed iterative backtracking search engine with explicit budget enforcement."""
from __future__ import annotations

import time
import tracemalloc
from dataclasses import dataclass

from .candidate_generator import CandidateSet
from .heuristics import order_candidates, select_unassigned_variable
from .models import Schedule, SolverConfig
from .problem import SchedulingProblem
from .propagation import forward_check, propagate_ac3
from .results import SearchStatistics, SolverStatus
from .state import SearchState


@dataclass(slots=True)
class SearchOutcome:
    """Raw search outcome returned before external validation or MUS extraction."""

    status: SolverStatus
    schedule: Schedule | None
    statistics: SearchStatistics
    limit_reason: str | None = None
    empty_candidate_programs: list[str] | None = None


@dataclass(slots=True)
class _Frame:
    prog_idx: int
    candidates: list[int]
    cursor: int
    checkpoint: int
    depth: int


class BacktrackingSearch:
    """Complete backtracking CSP search (within budget) over finite candidate domains."""

    @classmethod
    def run(
        cls,
        problem: SchedulingProblem,
        candidate_set: CandidateSet,
        config: SolverConfig,
        *,
        allow_proven_infeasible: bool = True,
    ) -> SearchOutcome:
        """Run MRV + LCV + forward checking + AC-3 iterative DFS with reversible trail."""
        t0 = time.perf_counter()
        mem_started = False
        if config.track_memory and not tracemalloc.is_tracing():
            tracemalloc.start()
            mem_started = True

        stats = SearchStatistics(
            candidate_counts={
                p.id: len(candidate_set.candidates_by_program.get(p.id, []))
                for p in problem.programs
            }
        )
        stats.total_candidates = sum(stats.candidate_counts.values())

        def finish(
            status: SolverStatus,
            schedule: Schedule | None,
            limit_reason: str | None = None,
            empty_programs: list[str] | None = None,
        ) -> SearchOutcome:
            stats.elapsed_seconds = time.perf_counter() - t0
            if config.track_memory and tracemalloc.is_tracing():
                _, peak = tracemalloc.get_traced_memory()
                stats.peak_memory_kb = peak / 1024.0
                if mem_started:
                    tracemalloc.stop()
            return SearchOutcome(
                status=status,
                schedule=schedule,
                statistics=stats,
                limit_reason=limit_reason,
                empty_candidate_programs=empty_programs,
            )

        # Trivial 0-program schedule is feasible immediately
        if not problem.programs:
            return finish(SolverStatus.FEASIBLE, Schedule())

        # Any program with 0 candidates before search immediately proves infeasibility
        # (unless candidate space itself was discretized/truncated).
        empty_progs = [
            p.id
            for p in problem.programs
            if not candidate_set.candidates_by_program.get(p.id)
        ]
        if empty_progs:
            status = (
                SolverStatus.PROVEN_INFEASIBLE
                if allow_proven_infeasible
                else SolverStatus.SEARCH_LIMIT_REACHED
            )
            reason = (
                None
                if allow_proven_infeasible
                else "Discretized/truncated candidate domain exhausted for one or more programs."
            )
            return finish(status, None, limit_reason=reason, empty_programs=empty_progs)

        state = SearchState(problem, candidate_set)

        def check_budget() -> str | None:
            if config.cancel_check is not None and config.cancel_check():
                return "Solver execution was cancelled."
            if config.max_nodes is not None and stats.nodes_explored >= config.max_nodes:
                return f"Node budget reached ({config.max_nodes} nodes)."
            if (
                config.max_time_seconds is not None
                and (time.perf_counter() - t0) >= config.max_time_seconds
            ):
                return f"Time limit reached ({config.max_time_seconds}s)."
            return None

        budget_msg = check_budget()
        if budget_msg is not None:
            return finish(SolverStatus.SEARCH_LIMIT_REACHED, None, limit_reason=budget_msg)

        # Root AC-3 propagation
        if config.use_ac3_propagation:
            ok, pruned, ops = propagate_ac3(state, seed_changed=None)
            stats.pruned_candidates += pruned
            stats.propagation_operations += ops
            if not ok:
                status = (
                    SolverStatus.PROVEN_INFEASIBLE
                    if allow_proven_infeasible
                    else SolverStatus.SEARCH_LIMIT_REACHED
                )
                reason = (
                    None
                    if allow_proven_infeasible
                    else "Discretized/truncated domain wiped out during root AC-3 propagation."
                )
                return finish(status, None, limit_reason=reason)

        # Iterative DFS stack
        first_var = select_unassigned_variable(state, config)
        if first_var == -1:
            return finish(SolverStatus.FEASIBLE, state.build_schedule())

        root_cands = order_candidates(state, first_var, config)
        stack: list[_Frame] = [
            _Frame(
                prog_idx=first_var,
                candidates=root_cands,
                cursor=0,
                checkpoint=state.checkpoint(),
                depth=1,
            )
        ]

        while stack:
            frame = stack[-1]

            if frame.cursor >= len(frame.candidates):
                # Exhausted all values for this variable -> backtrack to parent
                state.rollback(frame.checkpoint)
                stack.pop()
                if stack:
                    stats.backtracks += 1
                    # Roll back the parent's trial assignment before moving to its next cursor
                    state.rollback(stack[-1].checkpoint)
                continue

            budget_msg = check_budget()
            if budget_msg is not None:
                return finish(SolverStatus.SEARCH_LIMIT_REACHED, None, limit_reason=budget_msg)

            cand_idx = frame.candidates[frame.cursor]
            frame.cursor += 1
            stats.nodes_explored += 1
            if frame.depth > stats.max_depth:
                stats.max_depth = frame.depth

            # Save checkpoint before this candidate trial (already at frame.checkpoint)
            state.assign(frame.prog_idx, cand_idx)

            consistent = True
            changed: list[int] = [frame.prog_idx]

            if config.use_forward_checking:
                ok, pruned, ops, fc_changed = forward_check(state, frame.prog_idx, cand_idx)
                stats.pruned_candidates += pruned
                stats.propagation_operations += ops
                if not ok:
                    consistent = False
                else:
                    changed.extend(fc_changed)
            else:
                # Even without forward checking, validate consistency against already-assigned neighbors
                ok_assigned, ops_assigned = _check_against_assigned(state, frame.prog_idx, cand_idx)
                stats.propagation_operations += ops_assigned
                if not ok_assigned:
                    consistent = False

            if consistent and config.use_ac3_propagation and len(changed) > 1:
                ok_ac3, pruned_ac3, ops_ac3 = propagate_ac3(state, seed_changed=changed)
                stats.pruned_candidates += pruned_ac3
                stats.propagation_operations += ops_ac3
                if not ok_ac3:
                    consistent = False

            if not consistent:
                stats.backtracks += 1
                state.rollback(frame.checkpoint)
                continue

            next_var = select_unassigned_variable(state, config)
            if next_var == -1:
                return finish(SolverStatus.FEASIBLE, state.build_schedule())

            next_cands = order_candidates(state, next_var, config)
            stack.append(
                _Frame(
                    prog_idx=next_var,
                    candidates=next_cands,
                    cursor=0,
                    checkpoint=state.checkpoint(),
                    depth=frame.depth + 1,
                )
            )

        status = (
            SolverStatus.PROVEN_INFEASIBLE
            if allow_proven_infeasible
            else SolverStatus.SEARCH_LIMIT_REACHED
        )
        reason = (
            None
            if allow_proven_infeasible
            else "Exhausted discretized/truncated search space; full 1-minute search required to prove infeasibility."
        )
        return finish(status, None, limit_reason=reason)


def _check_against_assigned(
    state: SearchState, prog_idx: int, cand_idx: int
) -> tuple[bool, int]:
    """Minimal pairwise consistency check against already-assigned neighbors when FC is disabled."""
    cand1 = state.candidates[prog_idx][cand_idx]
    dur1 = state.programs[prog_idx].duration
    ops = 0
    for rel in state.neighbors[prog_idx]:
        other_idx = rel.other_idx
        other_cand_idx = state.assigned[other_idx]
        if other_cand_idx < 0:
            continue
        ops += 1
        cand2 = state.candidates[other_idx][other_cand_idx]
        gap_pair = rel.pair_gaps.get((cand1.venue_id, cand2.venue_id))
        if gap_pair is None:
            continue
        g12, g21 = gap_pair
        dur2 = state.programs[other_idx].duration
        if not (cand1.start_time + dur1 + g12 <= cand2.start_time or cand2.start_time + dur2 + g21 <= cand1.start_time):
            return False, ops
    return True, ops
