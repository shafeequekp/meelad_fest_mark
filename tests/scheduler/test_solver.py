"""Phase 4 tests for FestivalSolver end-to-end solving and standalone purity."""
from pathlib import Path

from festival_scheduler import (
    AvailabilityWindow,
    Festival,
    FestivalSolver,
    Participant,
    Program,
    ScheduleValidator,
    SolverConfig,
    SolverStatus,
    Team,
    Venue,
    VenueTransition,
)
from festival_scheduler.problem import SchedulingProblem


def test_festival_scheduler_has_zero_django_imports():
    pkg_dir = Path(__file__).resolve().parents[2] / "festival_scheduler"
    for py_file in pkg_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "import django" not in text
        assert "from django" not in text


def test_solver_solves_realistic_mixed_constraints():
    fest = Festival(horizon_start=0, horizon_end=180, default_changeover_minutes=5, default_travel_minutes=2)
    venues = [
        Venue(id="stage", name="Main Stage", capacity=100, supports_stage=True, supports_non_stage=False),
        Venue(id="room", name="Classroom", capacity=30, supports_stage=False, supports_non_stage=True, changeover_minutes=0),
    ]
    participants = {
        "s1": Participant(id="s1", availability=(AvailabilityWindow(0, 120),)),
        "s2": Participant(id="s2", availability=(AvailabilityWindow(30, 180),)),
    }
    teams = {"t1": Team(id="t1"), "t2": Team(id="t2")}
    programs = [
        Program(id="p1", name="Qiraat", duration=25, participant_ids=frozenset({"s1"}), team_id="t1", non_stage=False),
        Program(id="p2", name="Essay", duration=30, participant_ids=frozenset({"s1"}), team_id="t2", non_stage=True),
        Program(id="p3", name="Song", duration=25, participant_ids=frozenset({"s2"}), team_id="t1", non_stage=False),
        Program(id="p4", name="Quiz", duration=40, team_ids=frozenset({"t1", "t2"}), required_capacity=20, non_stage=True),
    ]
    problem = SchedulingProblem(
        festival=fest,
        programs=programs,
        venues=venues,
        participants=participants,
        teams=teams,
        transitions=[VenueTransition("stage", "room", travel_minutes=10), VenueTransition("room", "stage", travel_minutes=4)],
    )
    res = FestivalSolver.solve(problem)
    assert res.status == SolverStatus.FEASIBLE
    assert res.schedule is not None
    assert res.validation is not None and res.validation.is_valid
    assert ScheduleValidator.validate(problem, res.schedule).is_valid


def test_discretized_search_never_claims_proven_infeasible():
    fest = Festival(horizon_start=0, horizon_end=45)
    v1 = Venue(id="v1", capacity=50)
    # p1 forced [0, 17), p3 forced [27, 45); p2 (dur=10) only fits at exact minute [17, 27)!
    p1 = Program(id="p1", name="P1", duration=17, earliest_start=0, latest_finish=17)
    p2 = Program(id="p2", name="P2", duration=10)
    p3 = Program(id="p3", name="P3", duration=18, earliest_start=27, latest_finish=45)
    problem = SchedulingProblem(festival=fest, programs=[p1, p2, p3], venues=[v1])

    # step=10 generates {0, 10, 20, 30, 35} for p2, missing 17
    res_coarse = FestivalSolver.solve(
        problem, SolverConfig(time_step_minutes=10, include_boundary_candidates=False)
    )
    assert res_coarse.status == SolverStatus.SEARCH_LIMIT_REACHED

    res_exact = FestivalSolver.solve(problem, SolverConfig(time_step_minutes=1))
    assert res_exact.status == SolverStatus.FEASIBLE
    assert res_exact.schedule.assignments["p2"].start_time == 17
