"""Phase 4 tests for subset-minimal infeasibility explanations and minimality checks."""
from festival_scheduler import (
    AvailabilityWindow,
    Festival,
    FestivalSolver,
    Program,
    SolverConfig,
    SolverStatus,
    Venue,
)
from festival_scheduler.explanations import InfeasibilityExplainer
from festival_scheduler.problem import SchedulingProblem


def test_mus_extracts_exact_minimal_subset_and_verifies_removals():
    fest = Festival(horizon_start=0, horizon_end=500)
    v1 = Venue(id="v1", capacity=50)
    v2 = Venue(id="v2", capacity=50)
    v3 = Venue(id="v3", capacity=50)

    # 15 unrelated easy programs + 3 tightly conflicting programs sharing participant s_hot in [0, 50)
    programs = [
        Program(id=f"easy_{i}", name=f"Easy {i}", duration=15)
        for i in range(15)
    ]
    programs.extend([
        Program(
            id="conflict_a",
            name="Conflict A",
            duration=20,
            participant_ids=frozenset({"s_hot"}),
            availability=(AvailabilityWindow(0, 50),),
        ),
        Program(
            id="conflict_b",
            name="Conflict B",
            duration=20,
            participant_ids=frozenset({"s_hot"}),
            availability=(AvailabilityWindow(0, 50),),
        ),
        Program(
            id="conflict_c",
            name="Conflict C",
            duration=20,
            participant_ids=frozenset({"s_hot"}),
            availability=(AvailabilityWindow(0, 50),),
        ),
    ])

    problem = SchedulingProblem(festival=fest, programs=programs, venues=[v1, v2, v3])
    res = FestivalSolver.solve(problem)

    assert res.status == SolverStatus.PROVEN_INFEASIBLE
    assert res.explanation is not None
    exp = res.explanation
    assert exp.reduced_subproblem_infeasible is True
    assert exp.minimality_verified is True
    assert exp.explanation_budget_exhausted is False
    assert set(exp.conflicting_program_ids) == {"conflict_a", "conflict_b", "conflict_c"}
    assert "s_hot" in exp.involved_participants

    # Independent check: removing any 1 program renders the subset feasible
    for pid in exp.conflicting_program_ids:
        reduced = problem.subproblem(set(exp.conflicting_program_ids) - {pid})
        r_res = FestivalSolver.solve(reduced)
        assert r_res.status == SolverStatus.FEASIBLE


def test_unary_impossible_program_gives_verified_1_program_mus():
    fest = Festival(horizon_start=0, horizon_end=100)
    v1 = Venue(id="v1", capacity=10)
    p1 = Program(id="ok", name="OK", duration=20)
    p2 = Program(id="too_big", name="Too Big", duration=20, required_capacity=50)
    problem = SchedulingProblem(festival=fest, programs=[p1, p2], venues=[v1])

    res = FestivalSolver.solve(problem)
    assert res.status == SolverStatus.PROVEN_INFEASIBLE
    assert res.explanation is not None
    assert res.explanation.conflicting_program_ids == ["too_big"]
    assert res.explanation.minimality_verified is True
    assert res.explanation.reduced_subproblem_infeasible is True


def test_explanation_budget_exhaustion_is_reported_honestly():
    fest = Festival(horizon_start=0, horizon_end=50)
    v1 = Venue(id="v1", capacity=50)
    programs = [
        Program(id=f"p{i}", name=f"P{i}", duration=20, participant_ids=frozenset({"s1"}))
        for i in range(6)
    ]
    problem = SchedulingProblem(festival=fest, programs=programs, venues=[v1])
    cfg = SolverConfig(
        explanation_time_seconds=0.01,
        explanation_max_nodes=1,  # insufficient to run all MUS checks
    )
    res = FestivalSolver.solve(problem, cfg)
    assert res.status == SolverStatus.PROVEN_INFEASIBLE
    assert res.explanation is not None
    assert res.explanation.explanation_budget_exhausted is True
    assert res.explanation.minimality_verified is False
    assert InfeasibilityExplainer.BUDGET_MESSAGE in res.explanation.human_readable
