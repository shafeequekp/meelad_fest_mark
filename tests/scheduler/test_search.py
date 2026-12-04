"""Phase 3 tests for backtracking search, budgets, cancellation, and odd-minute precision."""
from festival_scheduler.candidate_generator import CandidateGenerator
from festival_scheduler.models import (
    AvailabilityWindow,
    Festival,
    Program,
    SolverConfig,
    Venue,
    VenueTransition,
)
from festival_scheduler.problem import SchedulingProblem
from festival_scheduler.results import SolverStatus
from festival_scheduler.search import BacktrackingSearch


def test_search_finds_exact_odd_minute_solution():
    fest = Festival(horizon_start=0, horizon_end=60)
    v1 = Venue(id="v1", capacity=20, availability=(AvailabilityWindow(0, 30),))
    v2 = Venue(id="v2", capacity=20)
    p1 = Program(id="p1", name="First", duration=17, eligible_venue_ids=frozenset({"v1"}), participant_ids=frozenset({"s1"}))
    # p2 starts after 17 + 6 travel = 23, ends at 23 + 19 = 42
    p2 = Program(id="p2", name="Second", duration=19, eligible_venue_ids=frozenset({"v2"}), participant_ids=frozenset({"s1"}))
    problem = SchedulingProblem(
        festival=fest,
        programs=[p1, p2],
        venues=[v1, v2],
        transitions=[VenueTransition("v1", "v2", travel_minutes=6)],
    )
    cfg = SolverConfig(time_step_minutes=1)
    cset = CandidateGenerator.generate(problem, cfg)
    outcome = BacktrackingSearch.run(problem, cset, cfg)

    assert outcome.status == SolverStatus.FEASIBLE
    assert outcome.schedule is not None
    a1 = outcome.schedule.assignments["p1"]
    a2 = outcome.schedule.assignments["p2"]
    assert a1.end_time + 6 <= a2.start_time or a2.end_time <= a1.start_time


def test_search_respects_node_limit_and_reports_search_limit_reached():
    fest = Festival(horizon_start=0, horizon_end=100)
    v1 = Venue(id="v1", capacity=50)
    progs = [Program(id=f"p{i}", name=f"P{i}", duration=30) for i in range(4)]
    problem = SchedulingProblem(festival=fest, programs=progs, venues=[v1])
    cfg = SolverConfig(
        time_step_minutes=1,
        max_nodes=2,
        use_ac3_propagation=False,  # force DFS nodes to hit limit
        use_forward_checking=False,
    )
    cset = CandidateGenerator.generate(problem, cfg)
    outcome = BacktrackingSearch.run(problem, cset, cfg)
    assert outcome.status == SolverStatus.SEARCH_LIMIT_REACHED
    assert outcome.schedule is None
    assert outcome.limit_reason is not None


def test_search_respects_cancellation_callback():
    fest = Festival(horizon_start=0, horizon_end=120)
    v1 = Venue(id="v1", capacity=50)
    progs = [Program(id=f"p{i}", name=f"P{i}", duration=20) for i in range(4)]
    problem = SchedulingProblem(festival=fest, programs=progs, venues=[v1])
    calls = 0

    def cancel_immediately() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 1

    cfg = SolverConfig(cancel_check=cancel_immediately)
    cset = CandidateGenerator.generate(problem, cfg)
    outcome = BacktrackingSearch.run(problem, cset, cfg)
    assert outcome.status == SolverStatus.SEARCH_LIMIT_REACHED
    assert "cancelled" in (outcome.limit_reason or "").lower()
