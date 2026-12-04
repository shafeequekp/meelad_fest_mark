"""Phase 2 tests for modular hard constraints (venue, changeover, travel, team, windows)."""
from festival_scheduler.constraints import (
    check_assignment_windows,
    check_participant_pair_conflict,
    check_team_pair_conflict,
    check_venue_eligibility,
    check_venue_pair_conflict,
)
from festival_scheduler.models import (
    AvailabilityWindow,
    Festival,
    Participant,
    Program,
    ScheduledProgram,
    Team,
    Venue,
    VenueTransition,
)
from festival_scheduler.problem import SchedulingProblem


def test_venue_changeover_and_boundary():
    fest = Festival(horizon_start=0, horizon_end=200)
    v1 = Venue(id="v1", capacity=50, changeover_minutes=15)
    p1 = Program(id="p1", name="A", duration=30)
    p2 = Program(id="p2", name="B", duration=30)
    problem = SchedulingProblem(festival=fest, programs=[p1, p2], venues=[v1])

    a1 = ScheduledProgram("p1", "v1", 0, 30)
    a2_bad = ScheduledProgram("p2", "v1", 40, 70)   # gap 10 < 15
    a2_ok = ScheduledProgram("p2", "v1", 45, 75)    # gap 15 == 15

    assert check_venue_pair_conflict(a1, a2_bad, problem, p1, p2) is not None
    assert check_venue_pair_conflict(a1, a2_ok, problem, p1, p2) is None


def test_asymmetric_travel_between_venues():
    fest = Festival(horizon_start=0, horizon_end=200)
    v1 = Venue(id="v1", capacity=50)
    v2 = Venue(id="v2", capacity=50)
    p1 = Program(id="p1", name="A", duration=30, participant_ids=frozenset({"s1"}))
    p2 = Program(id="p2", name="B", duration=30, participant_ids=frozenset({"s1"}))
    # Walking v1 -> v2 takes 20 min, v2 -> v1 takes 5 min
    transitions = [
        VenueTransition("v1", "v2", travel_minutes=20),
        VenueTransition("v2", "v1", travel_minutes=5),
    ]
    problem = SchedulingProblem(festival=fest, programs=[p1, p2], venues=[v1, v2], transitions=transitions)

    # s1 goes v1 -> v2 with 10 min gap -> invalid (needs 20)
    assert check_participant_pair_conflict(
        p1, ScheduledProgram("p1", "v1", 0, 30),
        p2, ScheduledProgram("p2", "v2", 40, 70),
        problem,
    ) is not None
    # s1 goes v1 -> v2 with 20 min gap -> valid
    assert check_participant_pair_conflict(
        p1, ScheduledProgram("p1", "v1", 0, 30),
        p2, ScheduledProgram("p2", "v2", 50, 80),
        problem,
    ) is None
    # s1 goes v2 -> v1 with 5 min gap -> valid
    assert check_participant_pair_conflict(
        p2, ScheduledProgram("p2", "v2", 0, 30),
        p1, ScheduledProgram("p1", "v1", 35, 65),
        problem,
    ) is None


def test_team_and_availability_constraints():
    fest = Festival(horizon_start=0, horizon_end=200)
    v1 = Venue(id="v1", capacity=20)
    v2 = Venue(id="v2", capacity=20)
    p1 = Program(id="p1", name="Quiz", duration=30, team_id="t1")
    p2 = Program(id="p2", name="Debate", duration=30, team_id="t1")
    teams = {"t1": Team(id="t1", availability=(AvailabilityWindow(0, 100),))}
    participants = {"s1": Participant(id="s1", availability=(AvailabilityWindow(20, 80),))}
    problem = SchedulingProblem(
        festival=fest, programs=[p1, p2], venues=[v1, v2], teams=teams, participants=participants
    )

    assert check_venue_eligibility(p1, Venue(id="small", capacity=0)) is not None
    assert check_venue_eligibility(p1, Venue(id="exact", capacity=1)) is None
    assert check_venue_eligibility(Program("px", "X", 30, required_capacity=25), v1) is not None
    assert check_team_pair_conflict(
        p1, ScheduledProgram("p1", "v1", 0, 30),
        p2, ScheduledProgram("p2", "v2", 29, 59),
    ) is not None
    assert check_team_pair_conflict(
        p1, ScheduledProgram("p1", "v1", 0, 30),
        p2, ScheduledProgram("p2", "v2", 30, 60),
    ) is None
    assert check_assignment_windows(p1, v1, 80, 110, problem) is not None  # outside team window [0, 100)
