"""Primary solver entry point unifying candidate generation, search, validation, and explanations."""
from __future__ import annotations

from .candidate_generator import CandidateGenerator
from .exceptions import ValidationError
from .explanations import InfeasibilityExplainer
from .models import SolverConfig
from .problem import SchedulingProblem
from .results import SolverResult, SolverStatus
from .search import BacktrackingSearch
from .validator import ScheduleValidator


class FestivalSolver:
    """Facade orchestrating integrity checks, CP search, validation, and MUS explanation."""

    @classmethod
    def solve(
        cls,
        problem: SchedulingProblem,
        config: SolverConfig | None = None,
    ) -> SolverResult:
        """Solve ``problem`` under ``config`` returning an exact three-way verdict."""
        cfg = config if config is not None else SolverConfig()
        problem.validate_integrity()

        candidate_set = CandidateGenerator.generate(problem, cfg)
        complete_space = cfg.time_step_minutes <= 1 and not candidate_set.truncated_programs
        warnings: list[str] = []
        if cfg.time_step_minutes > 1:
            warnings.append(
                f"Discretized time_step_minutes={cfg.time_step_minutes} used; infeasibility cannot be proven."
            )
        if candidate_set.truncated_programs:
            warnings.append(
                f"Candidate domains truncated at {cfg.max_candidates_per_program} entries for "
                f"{len(candidate_set.truncated_programs)} program(s); infeasibility cannot be proven."
            )

        outcome = BacktrackingSearch.run(
            problem,
            candidate_set,
            cfg,
            allow_proven_infeasible=complete_space,
        )

        if outcome.status == SolverStatus.FEASIBLE:
            assert outcome.schedule is not None
            validation = ScheduleValidator.validate(problem, outcome.schedule)
            if not validation.is_valid:
                detail = "; ".join(err.description for err in validation.errors[:5])
                raise ValidationError(
                    f"Internal error: solver produced an invalid schedule: {detail}"
                )
            return SolverResult(
                status=SolverStatus.FEASIBLE,
                schedule=outcome.schedule,
                explanation=None,
                statistics=outcome.statistics,
                config=cfg,
                validation=validation,
                warnings=warnings,
                message=(
                    f"Feasible validated schedule found for {len(problem.programs)} program(s) "
                    f"in {outcome.statistics.elapsed_seconds:.4f}s "
                    f"({outcome.statistics.nodes_explored} nodes)."
                ),
            )

        if outcome.status == SolverStatus.PROVEN_INFEASIBLE:
            explanation = None
            if cfg.extract_minimal_explanation:
                explanation = InfeasibilityExplainer.explain(problem, candidate_set, cfg)
                message = explanation.human_readable
            else:
                message = "PROVEN_INFEASIBLE (minimal explanation extraction disabled)."
            return SolverResult(
                status=SolverStatus.PROVEN_INFEASIBLE,
                schedule=None,
                explanation=explanation,
                statistics=outcome.statistics,
                config=cfg,
                validation=None,
                warnings=warnings,
                message=message,
            )

        # SEARCH_LIMIT_REACHED
        limit_reason = outcome.limit_reason or "Search limit reached before proving infeasibility."
        warnings.append(limit_reason)
        return SolverResult(
            status=SolverStatus.SEARCH_LIMIT_REACHED,
            schedule=None,
            explanation=None,
            statistics=outcome.statistics,
            config=cfg,
            validation=None,
            warnings=warnings,
            message=f"SEARCH_LIMIT_REACHED: {limit_reason}",
        )
