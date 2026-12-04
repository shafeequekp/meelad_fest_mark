"""Phase 4 tests for independent ScheduleValidator zero-trust checks."""
from festival_scheduler import (
    AvailabilityWindow,
    Festival,
    Participant,
    Program,
    Schedule,
    ScheduledProgram,
    ScheduleValidator,
    Team,
    Venue,
    VenueTransition,
)
from festival_scheduler.problem import SchedulingProblem


def _base_problem():
    fest = Festival(horizon_start=0, horizon_end=120)
    v1 = Venue(id="v1", capacity=30, changeover_minutes=10, supports_stage=True, supports_non_stage=False)
    v2 = Venue(id="v2", capacity=10, supports_stage=False, supports_non_stage=True)
    parts = {"s1": Participant(id="s1", availability=(AvailabilityWindow(0, 100),))}
    teams = {"t1": Team(id="t1", availability=(AvailabilityWindow(0, 110),))}
    p1 = Program(id="p1", name="P1", duration=20, participant_ids=frozenset({"s1"}), team_id="t1", non_stage=False)
    p2 = Program(id="p2", name="P2", duration=20, participant_ids=frozenset({"s1"}), non_stage=False)
    return SchedulingProblem(
        festival=fest,
        programs=[p1, p2],
        venues=[v1, v2],
        participants=parts,
        teams=teams,
        transitions=[VenueTransition("v1", "v2", travel_minutes=15)],
    )


def test_validator_catches_missing_and_extra_programs():
    prob = _base_problem()
    sched = Schedule(assignments={"p1": ScheduledProgram("p1", "v1", 0, 20), "ghost": ScheduledProgram("ghost", "v1", 40, 60)})
    res = ScheduleValidator.validate(prob, sched)
    assert not res.is_valid
    descs = " | ".join(e.description for e in res.errors)
    assert "missing" in descs and "unknown program" in descs


def test_validator_catches_venue_changeover_and_stage_violations():
    prob = _base_problem()
    # p1 ends 20, changeover 10 -> earliest p2 on v1 is 30; placing p2 at 25 violates changeover!
    # Also try placing p2 on non-stage-only v2
    sched1 = Schedule(assignments={"p1": ScheduledProgram("p1", "v1", 0, 20), "p2": ScheduledProgram("p2", "v1", 25, 45)})
    res1 = ScheduleValidator.validate(prob, sched1)
    assert not res1.is_valid
    assert any(e.constraint == "venue_overlap_changeover_and_setup" for e in res1.errors)

    sched2 = Schedule(assignments={"p1": ScheduledProgram("p1", "v1", 0, 20), "p2": ScheduledProgram("p2", "v2", 40, 60)})
    res2 = ScheduleValidator.validate(prob, sched2)
    assert not res2.is_valid
    assert any(e.constraint == "venue_eligibility_and_capacity" for e in res2.errors)


def test_validator_catches_participant_window_team_and_travel_violations():
    fest = Festival(horizon_start=0, horizon_end=120)
    v1 = Venue(id="v1", capacity=30)
    v2 = Venue(id="v2", capacity=30)
    p1 = Program(id="p1", name="P1", duration=20, participant_ids=frozenset({"s1"}), team_id="t1")
    p2 = Program(id="p2", name="P2", duration=20, participant_ids=frozenset({"s1"}), team_id="t1")
    prob = SchedulingProblem(
        festival=fest,
        programs=[p1, p2],
        venues=[v1, v2],
        participants={"s1": Participant(id="s1", availability=(AvailabilityWindow(0, 45),))},
        teams={"t1": Team(id="t1", availability=(AvailabilityWindow(0, 60),))},
        transitions=[VenueTransition("v1", "v2", travel_minutes=10)],
    )
    # p1 finishes 20, travel 10 -> p2 at 25 violates travel; p2 finishes 45 fits s1, start 25 violates travel!
    bad = Schedule(assignments={"p1": ScheduledProgram("p1", "v1", 0, 20), "p2": ScheduledProgram("p2", "v2", 25, 45)})
    res = ScheduleValidator.validate(prob, bad)
    assert not res.is_valid
    assert any(e.constraint == "participant_overlap_and_travel_time" for e in res.errors)

    # Overlapping team only (different participants, same team_id)
    p3 = Program(id="p3", name="P3", duration=20, team_id="t1")
    p4 = Program(id="p4", name="P4", duration=20, team_id="t1")
    prob_team = SchedulingProblem(fest, [p3, p4], [v1, v2])
    bad_team = Schedule(assignments={"p3": ScheduledProgram("p3", "v1", 0, 20), "p4": ScheduledProgram("p4", "v2", 10, 30)})
    res_team = ScheduleValidator.validate(prob_team, bad_team)
    assert not res_team.is_valid
    assert any(e.constraint == "team_overlap" for e in res_team.errors)
