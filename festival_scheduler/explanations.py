"""Subset-minimal infeasibility explanation extractor with explicit minimality verification."""
from __future__ import annotations

import time
from dataclasses import replace

from .candidate_generator import CandidateGenerator, CandidateSet
from .models import SolverConfig
from .problem import SchedulingProblem
from .results import InfeasibilityExplanation, SolverStatus
from .search import BacktrackingSearch


class InfeasibilityExplainer:
    """Extracts and independently verifies Minimal Unsatisfiable Subsets (MUS) under a budget."""

    BUDGET_MESSAGE = (
        "PROVEN_INFEASIBLE — minimal explanation not completed within the explanation budget."
    )

    @classmethod
    def explain(
        cls,
        problem: SchedulingProblem,
        candidate_set: CandidateSet,
        config: SolverConfig,
    ) -> InfeasibilityExplanation:
        """Compute and verify a subset-minimal infeasible program subset within explanation budget."""
        t0 = time.perf_counter()
        deadline = t0 + max(0.01, float(config.explanation_time_seconds))
        remaining_nodes = max(1, int(config.explanation_max_nodes))

        def check_subproblem(prog_ids: list[str]) -> tuple[SolverStatus, int]:
            nonlocal remaining_nodes
            rem_time = deadline - time.perf_counter()
            if rem_time <= 0 or remaining_nodes <= 0:
                return SolverStatus.SEARCH_LIMIT_REACHED, 0
            if config.cancel_check is not None and config.cancel_check():
                return SolverStatus.SEARCH_LIMIT_REACHED, 0

            sub_prob = problem.subproblem(prog_ids)
            sub_cfg = replace(
                config,
                time_step_minutes=1,
                max_candidates_per_program=None,
                max_time_seconds=rem_time,
                max_nodes=remaining_nodes,
                extract_minimal_explanation=False,
                track_memory=False,
            )
            cset = CandidateGenerator.generate(sub_prob, sub_cfg)
            outcome = BacktrackingSearch.run(
                sub_prob,
                cset,
                sub_cfg,
                allow_proven_infeasible=True,
            )
            used_nodes = max(1, outcome.statistics.nodes_explored)
            remaining_nodes = max(0, remaining_nodes - used_nodes)
            return outcome.status, used_nodes

        # Fast-path 1: unary impossibility (0 valid candidates for a single program).
        # Removing that 1 program leaves an empty 0-program problem (trivially feasible),
        # so that 1 program is guaranteed subset-minimal immediately.
        empty_progs = [
            p.id
            for p in problem.programs
            if not candidate_set.candidates_by_program.get(p.id)
        ]
        if empty_progs:
            culprit_id = empty_progs[0]
            reason = candidate_set.empty_reasons.get(
                culprit_id,
                f"Program '{culprit_id}' has no valid venue/time candidates.",
            )
            return cls._build_explanation(
                problem=problem,
                subset_ids=[culprit_id],
                reduced_infeasible=True,
                minimality_verified=True,
                minimality_details=f"Verified 1-program MUS ['{culprit_id}']: {reason}",
                budget_exhausted=False,
                extra_summary=[reason],
            )

        all_ids = [p.id for p in problem.programs]
        if not all_ids:
            return cls._build_explanation(
                problem=problem,
                subset_ids=[],
                reduced_infeasible=False,
                minimality_verified=False,
                minimality_details="Empty problem cannot be infeasible.",
                budget_exhausted=False,
            )

        # Iterative chunk shrinking + single-deletion refinement -> Deletion MUS
        working = list(all_ids)
        budget_exhausted = False

        # Phase A: Coarse block drops when problem is larger than 12 programs
        # Try keeping half at a time; if a half is infeasible, jump straight to it!
        if len(working) > 12:
            improved = True
            while improved and len(working) > 6 and not budget_exhausted:
                improved = False
                mid = len(working) // 2
                left = working[:mid]
                right = working[mid:]
                st_left, _ = check_subproblem(left)
                if st_left == SolverStatus.SEARCH_LIMIT_REACHED:
                    budget_exhausted = True
                    break
                if st_left == SolverStatus.PROVEN_INFEASIBLE:
                    working = left
                    improved = True
                    continue
                st_right, _ = check_subproblem(right)
                if st_right == SolverStatus.SEARCH_LIMIT_REACHED:
                    budget_exhausted = True
                    break
                if st_right == SolverStatus.PROVEN_INFEASIBLE:
                    working = right
                    improved = True

        # Phase B: Deletion-based MUS pass (exact element removal test)
        if not budget_exhausted:
            idx = 0
            while idx < len(working) and len(working) > 1:
                trial = working[:idx] + working[idx + 1 :]
                st, _ = check_subproblem(trial)
                if st == SolverStatus.SEARCH_LIMIT_REACHED:
                    budget_exhausted = True
                    break
                if st == SolverStatus.PROVEN_INFEASIBLE:
                    # Element at idx is redundant to infeasibility
                    working = trial
                else:
                    idx += 1

        if budget_exhausted:
            return cls._build_explanation(
                problem=problem,
                subset_ids=working,
                reduced_infeasible=False,
                minimality_verified=False,
                minimality_details=cls.BUDGET_MESSAGE,
                budget_exhausted=True,
                override_human=cls.BUDGET_MESSAGE,
            )

        # Phase C: Mandatory Independent Verification Audit of subset-minimality
        # 1) Verify reduced subset is PROVEN_INFEASIBLE
        st_full, _ = check_subproblem(working)
        if st_full == SolverStatus.SEARCH_LIMIT_REACHED:
            return cls._build_explanation(
                problem=problem,
                subset_ids=working,
                reduced_infeasible=False,
                minimality_verified=False,
                minimality_details=cls.BUDGET_MESSAGE,
                budget_exhausted=True,
                override_human=cls.BUDGET_MESSAGE,
            )
        if st_full != SolverStatus.PROVEN_INFEASIBLE:
            return cls._build_explanation(
                problem=problem,
                subset_ids=working,
                reduced_infeasible=False,
                minimality_verified=False,
                minimality_details="Verification check failed: candidate conflict subset was unexpectedly feasible.",
                budget_exhausted=False,
            )

        # 2) Verify EVERY 1-program removal is FEASIBLE
        for i, removed_id in enumerate(working):
            without_one = working[:i] + working[i + 1 :]
            if not without_one:
                continue
            st_rem, _ = check_subproblem(without_one)
            if st_rem == SolverStatus.SEARCH_LIMIT_REACHED:
                return cls._build_explanation(
                    problem=problem,
                    subset_ids=working,
                    reduced_infeasible=True,
                    minimality_verified=False,
                    minimality_details=cls.BUDGET_MESSAGE,
                    budget_exhausted=True,
                    override_human=cls.BUDGET_MESSAGE,
                )
            if st_rem != SolverStatus.FEASIBLE:
                return cls._build_explanation(
                    problem=problem,
                    subset_ids=working,
                    reduced_infeasible=True,
                    minimality_verified=False,
                    minimality_details=(
                        f"Removal of '{removed_id}' remained infeasible; subset is not proven minimal."
                    ),
                    budget_exhausted=False,
                )

        return cls._build_explanation(
            problem=problem,
            subset_ids=working,
            reduced_infeasible=True,
            minimality_verified=True,
            minimality_details=(
                f"Verified subset-minimal conflict of {len(working)} program(s): "
                f"subproblem is PROVEN_INFEASIBLE and all {len(working)} single-program removals are FEASIBLE."
            ),
            budget_exhausted=False,
        )

    @classmethod
    def _build_explanation(
        cls,
        problem: SchedulingProblem,
        subset_ids: list[str],
        reduced_infeasible: bool,
        minimality_verified: bool,
        minimality_details: str,
        budget_exhausted: bool,
        extra_summary: list[str] | None = None,
        override_human: str | None = None,
    ) -> InfeasibilityExplanation:
        prog_map = {p.id: p for p in problem.programs}
        subset_progs = [prog_map[pid] for pid in subset_ids if pid in prog_map]

        participants = sorted({pid for p in subset_progs for pid in p.participant_ids})
        teams = sorted({tid for p in subset_progs for tid in p.all_team_ids})

        # Determine eligible venues involved
        eligible_venues: set[str] = set()
        for p in subset_progs:
            if p.eligible_venue_ids is not None:
                eligible_venues.update(p.eligible_venue_ids)
            else:
                for v in problem.venues:
                    if p.effective_capacity <= v.capacity:
                        if (p.non_stage and v.supports_non_stage) or (not p.non_stage and v.supports_stage):
                            eligible_venues.add(v.id)
        venues = sorted(eligible_venues)

        summary: list[str] = list(extra_summary or [])
        total_dur = sum(p.duration for p in subset_progs)
        horizon_len = problem.festival.horizon_end - problem.festival.horizon_start
        if subset_progs:
            summary.append(
                f"{len(subset_progs)} conflicting program(s) requiring {total_dur} total minutes "
                f"within horizon {horizon_len} minutes across {len(venues)} eligible venue(s)."
            )
        # Identify shared resources among subset
        if len(subset_progs) > 1:
            part_counts: dict[str, int] = {}
            team_counts: dict[str, int] = {}
            for p in subset_progs:
                for pid in p.participant_ids:
                    part_counts[pid] = part_counts.get(pid, 0) + 1
                for tid in p.all_team_ids:
                    team_counts[tid] = team_counts.get(tid, 0) + 1
            hot_parts = [pid for pid, c in sorted(part_counts.items()) if c > 1]
            hot_teams = [tid for tid, c in sorted(team_counts.items()) if c > 1]
            if hot_parts:
                summary.append(f"Shared conflicting participant(s): {', '.join(hot_parts[:10])}.")
            if hot_teams:
                summary.append(f"Shared conflicting team(s): {', '.join(hot_teams[:10])}.")

        if override_human:
            human = override_human
        else:
            prog_desc = ", ".join(f"{p.name} ({p.id})" for p in subset_progs)
            status_phrase = (
                "Verified minimal unsatisfiable subset"
                if minimality_verified
                else "Infeasible subset (minimality unverified)"
            )
            human = f"{status_phrase} [{len(subset_progs)} program(s)]: {prog_desc}. " + " ".join(summary)

        return InfeasibilityExplanation(
            conflicting_program_ids=list(subset_ids),
            involved_participants=participants,
            involved_teams=teams,
            involved_venues=venues,
            constraint_summary=summary,
            human_readable=human,
            reduced_problem_program_count=len(subset_ids),
            reduced_subproblem_infeasible=reduced_infeasible,
            minimality_verified=minimality_verified,
            minimality_check_details=minimality_details,
            explanation_budget_exhausted=budget_exhausted,
        )
