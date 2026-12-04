"""Phase 4 edge-case tests for boundaries, setup times, asymmetric travel, and multi-team rules."""
from festival_scheduler import (
    AvailabilityWindow,
    Festival,
    FestivalSolver,
    Program,
    SolverStatus,
    Venue,
    VenueTransition,
)
from festival_scheduler.problem import SchedulingProblem


def test_empty_problem_is_feasible():
    problem = SchedulingProblem(
        festival=Festival(horizon_start=0, horizon_end=60),
        programs=[],
        venues=[Venue(id="v1", capacity=10)],
    )
    res = FestivalSolver.solve(problem)
    assert res.status == SolverStatus.FEASIBLE
    assert res.schedule is not None and res.schedule.assignments == {}


def test_half_open_boundary_back_to_back_and_setup_minutes():
    fest = Festival(horizon_start=0, horizon_end=60)
    v1 = Venue(id="v1", capacity=20, changeover_minutes=0)
    p1 = Program(id="p1", name="P1", duration=30)
    p2 = Program(id="p2", name="P2", duration=30)
    res_ok = FestivalSolver.solve(SchedulingProblem(fest, [p1, p2], [v1]))
    assert res_ok.status == SolverStatus.FEASIBLE

    # Adding changeover_minutes=5 (or setup_minutes=5 on both) requires 30 + 5 + 30 = 65 > 60
    p1_setup = Program(id="p1", name="P1", duration=30, setup_minutes=5)
    p2_setup = Program(id="p2", name="P2", duration=30, setup_minutes=5)
    res_fail = FestivalSolver.solve(SchedulingProblem(fest, [p1_setup, p2_setup], [v1]))
    assert res_fail.status == SolverStatus.PROVEN_INFEASIBLE


def test_asymmetric_travel_direction_matters():
    # Window allows p1=[0, 20), p2=[25, 45) -> gap p1->p2 is 5, p2->p1 would be 25
    # With v1->v2 = 5 and v2->v1 = 25: p1@v1 then p2@v2 works; swapped order is impossible!
    fest = Festival(horizon_start=0, horizon_end=50)
    v1 = Venue(id="v1", capacity=20, availability=(AvailabilityWindow(0, 25), AvailabilityWindow(30, 50)))
    v2 = Venue(id="v2", capacity=20)
    p1 = Program(
        id="p1",
        name="P1",
        duration=20,
        eligible_venue_ids=frozenset({"v1"}),
        earliest_start=0,
        latest_finish=20,
        participant_ids=frozenset({"s1"}),
    )
    p2 = Program(
        id="p2",
        name="P2",
        duration=20,
        eligible_venue_ids=frozenset({"v2"}),
        earliest_start=25,
        latest_finish=45,
        participant_ids=frozenset({"s1"}),
    )
    res = FestivalSolver.solve(
        SchedulingProblem(
            fest,
            [p1, p2],
            [v1, v2],
            transitions=[VenueTransition("v1", "v2", travel_minutes=5), VenueTransition("v2", "v1", travel_minutes=25)],
        )
    )
    assert res.status == SolverStatus.FEASIBLE

    # Reverse travel times -> v1->v2=10 prevents p2 starting at 25 after p1 finishes at 20
    res_inf = FestivalSolver.solve(
        SchedulingProblem(
            fest,
            [p1, p2],
            [v1, v2],
            transitions=[VenueTransition("v1", "v2", travel_minutes=10), VenueTransition("v2", "v1", travel_minutes=2)],
        )
    )
    assert res_inf.status == SolverStatus.PROVEN_INFEASIBLE


def test_disjoint_venue_windows_respected():
    fest = Festival(horizon_start=0, horizon_end=100)
    v1 = Venue(id="v1", capacity=20, availability=(AvailabilityWindow(0, 25), AvailabilityWindow(60, 100)))
    p1 = Program(id="p1", name="P1", duration=30)
    res = FestivalSolver.solve(SchedulingProblem(fest, [p1], [v1]))
    assert res.status == SolverStatus.FEASIBLE
    assert res.schedule.assignments["p1"].start_time >= 60
