"""Phase 5 differential tests comparing FestivalSolver against BruteForceReferenceSolver."""
from festival_scheduler import FestivalSolver, ScheduleValidator, SolverConfig, SolverStatus
from festival_scheduler.generators import generate_small_random_problem
from festival_scheduler.reference_solver import BruteForceReferenceSolver


def test_differential_equivalence_against_bruteforce_reference_oracle():
    """Verify exact verdict equivalence on 25 seeded random festival instances."""
    feasible_count = 0
    infeasible_count = 0

    for seed in range(1, 26):
        problem = generate_small_random_problem(
            seed=seed, num_programs=4, num_venues=2, horizon_end=22
        )
        ref = BruteForceReferenceSolver.solve(problem, time_step_minutes=1, max_time_seconds=5.0)
        opt = FestivalSolver.solve(problem, SolverConfig(time_step_minutes=1, extract_minimal_explanation=True))

        assert ref.status in (SolverStatus.FEASIBLE, SolverStatus.PROVEN_INFEASIBLE)
        assert opt.status == ref.status, f"Verdict mismatch on seed={seed}: opt={opt.status}, ref={ref.status}"

        if opt.status == SolverStatus.FEASIBLE:
            feasible_count += 1
            assert opt.schedule is not None
            assert ScheduleValidator.validate(problem, opt.schedule).is_valid
        else:
            infeasible_count += 1
            assert opt.explanation is not None
            assert opt.explanation.reduced_subproblem_infeasible is True
            assert opt.explanation.minimality_verified is True

    assert feasible_count > 0
    assert infeasible_count > 0
