"""Constraint-based backtracking & forward-checking scheduling engine."""
from __future__ import annotations

import random
import time
import tracemalloc
from typing import Any

from .constraints import CompiledProblem, compile_problem, evaluate_soft_metrics
from .heuristics import (
    domain_size,
    incremental_soft_cost,
    iter_domain_pairs,
    order_candidate_values,
    select_unassigned_program,
)
from .models import (
    Assignment,
    ScheduleProblem,
    ScheduleResult,
    SolverConfig,
    SolverStats,
)
from .validator import ScheduleValidator


class ConstraintScheduler:
    """Constraint-solving scheduler combining backtracking, MRV, Degree, LCV, and forward checking."""

    def __init__(self, config: SolverConfig | None = None) -> None:
        self.config = config or SolverConfig()

    def solve(self, problem: ScheduleProblem) -> ScheduleResult:
        """Solve the festival scheduling problem and return a validated ScheduleResult."""
        if self.config.track_memory:
            tracemalloc.start()

        start_time = time.monotonic()
        try:
            result = self._solve_internal(problem, start_time)
            if self.config.track_memory:
                _, peak_bytes = tracemalloc.get_traced_memory()
                result.stats.peak_memory_kb = round(peak_bytes / 1024.0, 2)
            return result
        finally:
            if self.config.track_memory:
                tracemalloc.stop()

    def _make_assignment(
        self, compiled: CompiledProblem, pid: int, venue_id: int, start_slot: int
    ) -> Assignment:
        prog = compiled.program_by_id[pid]
        first_slot = compiled.slot_by_index[start_slot]
        last_slot = compiled.slot_by_index[start_slot + prog.duration_slots - 1]
        return Assignment(
            program_id=pid,
            venue_id=venue_id,
            day_id=first_slot.day_id,
            start_slot_index=start_slot,
            end_slot_index=start_slot + prog.duration_slots,
            start_minute=first_slot.start_minute,
            end_minute=last_slot.end_minute,
        )

    def _propagate_assignment(
        self,
        pid: int,
        venue_id: int,
        start_slot: int,
        unassigned: set[int],
        domains: dict[int, dict[int, int]],
        compiled: CompiledProblem,
    ) -> tuple[bool, dict[int, dict[int, int]]]:
        """Forward checking: prune conflicting future assignments from unassigned domains.

        Returns ``(consistent, updated_domains)``. Only copies sub-dicts for programs
        whose domains actually change (copy-on-write).
        """
        dur_p = compiled.program_by_id[pid].duration_slots
        conflict_neighbors = compiled.conflict_neighbors[pid]
        forbid_masks = compiled.forbid_masks
        prog_by_id = compiled.program_by_id

        updated = dict(domains)
        for q_id in unassigned:
            dur_q = prog_by_id[q_id].duration_slots
            f_mask = forbid_masks[(start_slot, dur_p, dur_q)]
            q_dom = updated[q_id]

            if q_id in conflict_neighbors:
                # Must remove overlapping slots across ALL venues for conflict neighbors
                new_q_dom: dict[int, int] = {}
                changed = False
                for v_id, m in q_dom.items():
                    cleaned = m & ~f_mask
                    if cleaned != m:
                        changed = True
                    if cleaned:
                        new_q_dom[v_id] = cleaned
                if changed:
                    if not new_q_dom:
                        return False, domains
                    updated[q_id] = new_q_dom
            elif venue_id in q_dom:
                # Non-conflicting program only loses overlapping slots at the same venue
                old_m = q_dom[venue_id]
                cleaned = old_m & ~f_mask
                if cleaned != old_m:
                    new_q_dom = dict(q_dom)
                    if cleaned:
                        new_q_dom[venue_id] = cleaned
                    else:
                        del new_q_dom[venue_id]
                    if not new_q_dom:
                        return False, domains
                    updated[q_id] = new_q_dom

        return True, updated

    def _is_assignment_consistent_no_fc(
        self,
        pid: int,
        venue_id: int,
        start_slot: int,
        current: dict[int, Assignment],
        compiled: CompiledProblem,
    ) -> bool:
        """Pairwise consistency check used only if forward checking is disabled."""
        dur_p = compiled.program_by_id[pid].duration_slots
        end_slot = start_slot + dur_p
        neighbors = compiled.conflict_neighbors[pid]
        for other_pid, a in current.items():
            if not (start_slot < a.end_slot_index and a.start_slot_index < end_slot):
                continue
            if a.venue_id == venue_id or other_pid in neighbors:
                return False
        return True

    def _capacity_pruning_ok(
        self,
        unassigned: set[int],
        venue_busy_slots: dict[int, int],
        compiled: CompiledProblem,
    ) -> bool:
        """Pigeonhole branch pruning: remaining required slots cannot exceed free venue slots."""
        needed = sum(compiled.program_by_id[pid].duration_slots for pid in unassigned)
        available = 0
        for venue in compiled.problem.venues:
            busy = venue_busy_slots.get(venue.venue_id, 0)
            available += max(0, len(venue.available_slot_indices) - busy)
        return needed <= available

    def _solve_internal(self, problem: ScheduleProblem, start_time: float) -> ScheduleResult:
        compiled = compile_problem(problem)

        # Empty-program shortcut
        if not problem.programs:
            report = ScheduleValidator.validate(problem, {})
            return ScheduleResult(
                status="feasible",
                assignments={},
                unscheduled_program_ids=[],
                stats=SolverStats(
                    status="feasible",
                    elapsed_seconds=round(time.monotonic() - start_time, 6),
                    hard_violations=0,
                ),
                explanation="No programs to schedule.",
                soft_metrics=report.soft_metrics,
                validation_report=report,
            )

        # Fail fast if any program already has an empty unary domain
        if compiled.domain_empty_reasons:
            reasons = list(compiled.domain_empty_reasons.values())
            report = ScheduleValidator.validate(problem, {})
            return ScheduleResult(
                status="unsatisfiable",
                assignments={},
                unscheduled_program_ids=[p.program_id for p in problem.programs],
                stats=SolverStats(
                    status="unsatisfiable",
                    nodes_explored=1,
                    elapsed_seconds=round(time.monotonic() - start_time, 6),
                    hard_violations=report.hard_violation_count,
                ),
                explanation="Unsatisfiable initial constraints: " + " | ".join(reasons[:3]),
                soft_metrics=report.soft_metrics,
                validation_report=report,
            )

        domains: dict[int, dict[int, int]] = {
            pid: dict(v_masks) for pid, v_masks in compiled.initial_domains.items()
        }
        assignments: dict[int, Assignment] = {}
        unassigned: set[int] = set(compiled.program_by_id.keys())
        venue_load: dict[int, int] = {v.venue_id: 0 for v in problem.venues}

        # Apply fixed assignments first (if provided)
        for pid, fixed in problem.fixed_assignments.items():
            if pid not in unassigned:
                continue
            p_dom = domains.get(pid, {})
            if not (p_dom.get(fixed.venue_id, 0) & (1 << fixed.start_slot_index)):
                report = ScheduleValidator.validate(problem, assignments)
                return ScheduleResult(
                    status="unsatisfiable",
                    assignments={},
                    unscheduled_program_ids=list(unassigned),
                    stats=SolverStats(
                        status="unsatisfiable",
                        nodes_explored=1,
                        elapsed_seconds=round(time.monotonic() - start_time, 6),
                        hard_violations=report.hard_violation_count,
                    ),
                    explanation=(
                        f"Fixed assignment for '{compiled.program_by_id[pid].title}' violates "
                        "venue/program availability, capacity, or conflicts with another fixed slot."
                    ),
                    validation_report=report,
                )
            unassigned.remove(pid)
            assignments[pid] = fixed
            venue_load[fixed.venue_id] += compiled.program_by_id[pid].duration_slots
            ok, domains = self._propagate_assignment(
                pid, fixed.venue_id, fixed.start_slot_index, unassigned, domains, compiled
            )
            if not ok:
                report = ScheduleValidator.validate(problem, assignments)
                return ScheduleResult(
                    status="unsatisfiable",
                    assignments=dict(assignments),
                    unscheduled_program_ids=sorted(unassigned),
                    stats=SolverStats(
                        status="unsatisfiable",
                        nodes_explored=1,
                        elapsed_seconds=round(time.monotonic() - start_time, 6),
                        hard_violations=report.hard_violation_count,
                    ),
                    explanation=(
                        f"Fixed assignment for '{compiled.program_by_id[pid].title}' leaves "
                        "another program with no valid slots."
                    ),
                    validation_report=report,
                )

        # Search telemetry
        state: dict[str, Any] = {
            "nodes": 0,
            "backtracks": 0,
            "pruned": 0,
            "limit_reached": False,
            "best_partial": dict(assignments),
        }

        def backtrack(
            cur_unassigned: set[int],
            cur_domains: dict[int, dict[int, int]],
            cur_assignments: dict[int, Assignment],
            cur_load: dict[int, int],
        ) -> bool:
            if not cur_unassigned:
                return True

            if len(cur_assignments) > len(state["best_partial"]):
                state["best_partial"] = dict(cur_assignments)

            if state["nodes"] >= self.config.max_nodes:
                state["limit_reached"] = True
                return False
            if (time.monotonic() - start_time) >= self.config.time_limit_seconds:
                state["limit_reached"] = True
                return False

            if not self._capacity_pruning_ok(cur_unassigned, cur_load, compiled):
                state["pruned"] += 1
                return False

            pid = select_unassigned_program(cur_unassigned, cur_domains, compiled, self.config)
            if domain_size(cur_domains[pid]) == 0:
                state["pruned"] += 1
                return False

            candidates = order_candidate_values(
                pid, cur_domains, cur_unassigned, compiled, cur_assignments, cur_load, self.config
            )
            remaining = cur_unassigned - {pid}
            dur_p = compiled.program_by_id[pid].duration_slots

            for venue_id, start_slot in candidates:
                if state["nodes"] >= self.config.max_nodes:
                    state["limit_reached"] = True
                    return False
                if (time.monotonic() - start_time) >= self.config.time_limit_seconds:
                    state["limit_reached"] = True
                    return False

                state["nodes"] += 1

                if self.config.use_forward_checking:
                    ok, next_domains = self._propagate_assignment(
                        pid, venue_id, start_slot, remaining, cur_domains, compiled
                    )
                    if not ok:
                        state["pruned"] += 1
                        continue
                else:
                    if not self._is_assignment_consistent_no_fc(
                        pid, venue_id, start_slot, cur_assignments, compiled
                    ):
                        state["pruned"] += 1
                        continue
                    next_domains = cur_domains

                cur_assignments[pid] = self._make_assignment(compiled, pid, venue_id, start_slot)
                cur_load[venue_id] = cur_load.get(venue_id, 0) + dur_p

                if backtrack(remaining, next_domains, cur_assignments, cur_load):
                    return True

                del cur_assignments[pid]
                cur_load[venue_id] -= dur_p

                if state["limit_reached"]:
                    return False
                state["backtracks"] += 1

            return False

        solved = backtrack(unassigned, domains, assignments, venue_load)
        fallback_used = False

        # If search limit hit and bounded heuristic fallback is enabled, try randomized greedy+repair
        # strictly enforcing hard constraints (NEVER allowing hard-constraint violations).
        if not solved and state["limit_reached"] and self.config.enable_bounded_fallback:
            fallback_solution = self._bounded_heuristic_search(
                compiled, unassigned, domains, assignments, venue_load, start_time
            )
            if fallback_solution is not None:
                assignments = fallback_solution
                solved = True
                fallback_used = True

        if solved:
            if self.config.optimize_soft_constraints:
                assignments = self._optimize_soft_constraints(
                    compiled,
                    assignments,
                    fixed_ids=set(problem.fixed_assignments.keys()),
                    start_time=start_time,
                )

            report = ScheduleValidator.validate(problem, assignments, require_complete=True)
            if not report.is_valid:
                # Defensive guard: never emit an invalid schedule as feasible.
                return ScheduleResult(
                    status="unsatisfiable",
                    assignments={},
                    unscheduled_program_ids=[p.program_id for p in problem.programs],
                    stats=SolverStats(
                        status="unsatisfiable",
                        nodes_explored=state["nodes"],
                        backtracks=state["backtracks"],
                        pruned_branches=state["pruned"],
                        elapsed_seconds=round(time.monotonic() - start_time, 6),
                        hard_violations=report.hard_violation_count,
                        fallback_used=fallback_used,
                    ),
                    explanation="Internal validation rejected schedule: " + report.summary,
                    soft_metrics=report.soft_metrics,
                    validation_report=report,
                )

            soft_penalty = report.soft_metrics.get("total_soft_penalty", 0.0)
            return ScheduleResult(
                status="feasible",
                assignments=assignments,
                unscheduled_program_ids=[],
                stats=SolverStats(
                    status="feasible",
                    nodes_explored=state["nodes"],
                    backtracks=state["backtracks"],
                    pruned_branches=state["pruned"],
                    elapsed_seconds=round(time.monotonic() - start_time, 6),
                    soft_penalty=soft_penalty,
                    hard_violations=0,
                    fallback_used=fallback_used,
                ),
                explanation=(
                    f"Scheduled all {len(problem.programs)} programs with 0 hard-constraint "
                    f"violations in {time.monotonic() - start_time:.4f}s "
                    f"({state['nodes']} nodes explored, {state['backtracks']} backtracks)."
                ),
                soft_metrics=report.soft_metrics,
                validation_report=report,
            )

        # Not solved: distinguish search-limit reached vs proven unsatisfiable
        elapsed = round(time.monotonic() - start_time, 6)
        best_partial = state["best_partial"]
        partial_unscheduled = sorted(
            pid for pid in compiled.program_by_id if pid not in best_partial
        )
        report = ScheduleValidator.validate(problem, best_partial, require_complete=False)

        if state["limit_reached"]:
            return ScheduleResult(
                status="search_limit_reached",
                assignments=best_partial,
                unscheduled_program_ids=partial_unscheduled,
                stats=SolverStats(
                    status="search_limit_reached",
                    nodes_explored=state["nodes"],
                    backtracks=state["backtracks"],
                    pruned_branches=state["pruned"],
                    elapsed_seconds=elapsed,
                    soft_penalty=report.soft_metrics.get("total_soft_penalty", 0.0),
                    hard_violations=report.hard_violation_count,
                    fallback_used=fallback_used,
                ),
                explanation=(
                    f"Search limit reached ({state['nodes']} nodes / {elapsed:.3f}s) before proving "
                    f"whether a complete schedule exists. Scheduled {len(best_partial)}/"
                    f"{len(problem.programs)} programs validly; increase max_nodes or time_limit_seconds."
                ),
                soft_metrics=report.soft_metrics,
                validation_report=report,
            )

        return ScheduleResult(
            status="unsatisfiable",
            assignments=best_partial,
            unscheduled_program_ids=partial_unscheduled,
            stats=SolverStats(
                status="unsatisfiable",
                nodes_explored=state["nodes"],
                backtracks=state["backtracks"],
                pruned_branches=state["pruned"],
                elapsed_seconds=elapsed,
                soft_penalty=report.soft_metrics.get("total_soft_penalty", 0.0),
                hard_violations=report.hard_violation_count,
            ),
            explanation=(
                f"Proven unsatisfiable after exploring {state['nodes']} node(s) and "
                f"{state['backtracks']} backtrack(s): no conflict-free complete assignment exists "
                "satisfying all hard constraints."
            ),
            soft_metrics=report.soft_metrics,
            validation_report=report,
        )

    def _bounded_heuristic_search(
        self,
        compiled: CompiledProblem,
        base_unassigned: set[int],
        base_domains: dict[int, dict[int, int]],
        base_assignments: dict[int, Assignment],
        base_load: dict[int, int],
        start_time: float,
    ) -> dict[int, Assignment] | None:
        """Randomized MRV + forward-checking restarts within remaining time budget."""
        rng = random.Random(self.config.random_seed)
        restarts = 12
        for attempt in range(restarts):
            if (time.monotonic() - start_time) >= self.config.time_limit_seconds:
                break
            cur_unassigned = set(base_unassigned)
            cur_domains = {pid: dict(m) for pid, m in base_domains.items()}
            cur_assignments = dict(base_assignments)
            cur_load = dict(base_load)
            failed = False

            while cur_unassigned:
                if (time.monotonic() - start_time) >= self.config.time_limit_seconds:
                    failed = True
                    break
                pid = select_unassigned_program(cur_unassigned, cur_domains, compiled, self.config)
                pairs = iter_domain_pairs(cur_domains[pid])
                if not pairs:
                    failed = True
                    break
                if attempt > 0:
                    # Slight tie-break randomization among lowest-cost candidates
                    scored = [
                        (
                            incremental_soft_cost(pid, v, s, compiled, cur_assignments, cur_load)
                            + rng.uniform(0.0, 2.0),
                            v,
                            s,
                        )
                        for v, s in pairs
                    ]
                    scored.sort()
                    candidates = [(v, s) for _, v, s in scored]
                else:
                    candidates = order_candidate_values(
                        pid, cur_domains, cur_unassigned, compiled, cur_assignments, cur_load, self.config
                    )

                remaining = cur_unassigned - {pid}
                placed = False
                for v_id, s_idx in candidates:
                    ok, next_domains = self._propagate_assignment(
                        pid, v_id, s_idx, remaining, cur_domains, compiled
                    )
                    if ok:
                        cur_assignments[pid] = self._make_assignment(compiled, pid, v_id, s_idx)
                        cur_load[v_id] = cur_load.get(v_id, 0) + compiled.program_by_id[pid].duration_slots
                        cur_domains = next_domains
                        cur_unassigned = remaining
                        placed = True
                        break
                if not placed:
                    failed = True
                    break

            if not failed and not cur_unassigned:
                return cur_assignments
        return None

    def _optimize_soft_constraints(
        self,
        compiled: CompiledProblem,
        assignments: dict[int, Assignment],
        fixed_ids: set[int],
        start_time: float,
    ) -> dict[int, Assignment]:
        """Hill-climb single-program moves that strictly preserve hard constraints and reduce soft cost."""
        current = dict(assignments)
        venue_load: dict[int, int] = {v.venue_id: 0 for v in compiled.problem.venues}
        venue_schedule: dict[int, list[Assignment]] = {v.venue_id: [] for v in compiled.problem.venues}
        for a in current.values():
            venue_load[a.venue_id] = venue_load.get(a.venue_id, 0) + (a.end_slot_index - a.start_slot_index)
            venue_schedule[a.venue_id].append(a)

        steps = 0
        max_steps = self.config.soft_optimization_steps
        pids = [pid for pid in current if pid not in fixed_ids]

        for pid in pids:
            if steps >= max_steps or (time.monotonic() - start_time) >= self.config.time_limit_seconds * 0.9:
                break
            steps += 1
            cur_a = current[pid]
            dur_p = compiled.program_by_id[pid].duration_slots
            neighbors = compiled.conflict_neighbors[pid]

            venue_load[cur_a.venue_id] -= dur_p
            cur_cost = incremental_soft_cost(
                pid, cur_a.venue_id, cur_a.start_slot_index, compiled, current, venue_load
            )

            # Build forbidden slot bitmask from conflict neighbors only (O(deg))
            neighbor_busy = 0
            for n_pid in neighbors:
                n_a = current.get(n_pid)
                if n_a is not None:
                    neighbor_busy |= compiled.span_masks[(n_a.start_slot_index, n_a.end_slot_index - n_a.start_slot_index)]

            # Build per-venue busy mask excluding cur_a
            venue_busy: dict[int, int] = {}
            for v_id, v_list in venue_schedule.items():
                vm = 0
                for oa in v_list:
                    if oa.program_id != pid:
                        vm |= compiled.span_masks[(oa.start_slot_index, oa.end_slot_index - oa.start_slot_index)]
                venue_busy[v_id] = vm

            best_move: tuple[float, int, int] | None = None
            for v_id, s_idx in iter_domain_pairs(compiled.initial_domains[pid]):
                if v_id == cur_a.venue_id and s_idx == cur_a.start_slot_index:
                    continue
                s_mask = compiled.span_masks[(s_idx, dur_p)]
                if (s_mask & neighbor_busy) or (s_mask & venue_busy.get(v_id, 0)):
                    continue

                cand_cost = incremental_soft_cost(pid, v_id, s_idx, compiled, current, venue_load)
                if cand_cost + 1e-6 < cur_cost and (best_move is None or cand_cost < best_move[0]):
                    best_move = (cand_cost, v_id, s_idx)

            if best_move is not None:
                _, new_v, new_s = best_move
                new_a = self._make_assignment(compiled, pid, new_v, new_s)
                venue_schedule[cur_a.venue_id] = [x for x in venue_schedule[cur_a.venue_id] if x.program_id != pid]
                venue_schedule[new_v].append(new_a)
                current[pid] = new_a
                venue_load[new_v] = venue_load.get(new_v, 0) + dur_p
            else:
                venue_load[cur_a.venue_id] += dur_p

        return current
