"""Phase 2 tests for deterministic minute-precision CandidateGenerator."""
from festival_scheduler.candidate_generator import CandidateGenerator
from festival_scheduler.models import (
    AvailabilityWindow,
    Festival,
    Participant,
    Program,
    SolverConfig,
    Venue,
    VenueTransition,
)
from festival_scheduler.problem import SchedulingProblem


def test_candidate_generation_deterministic_and_minute_precision():
    fest = Festival(horizon_start=0, horizon_end=90)
    venues = [
        Venue(id="v1", capacity=50, availability=(AvailabilityWindow(15, 75),)),
        Venue(id="v2", capacity=10, availability=(AvailabilityWindow(0, 90),)),
    ]
    participants = {
        "s1": Participant(id="s1", availability=(AvailabilityWindow(20, 80),)),
    }
    prog = Program(
        id="p1",
        name="Speech",
        duration=25,
        participant_ids=frozenset({"s1"}),
        required_capacity=20,  # excludes v2 (capacity 10)
    )
    problem = SchedulingProblem(festival=fest, programs=[prog], venues=venues, participants=participants)
    cfg = SolverConfig(time_step_minutes=10)

    c1 = CandidateGenerator.generate(problem, cfg)
    c2 = CandidateGenerator.generate(problem, cfg)
    assert c1.candidates_by_program["p1"] == c2.candidates_by_program["p1"]

    starts = [c.start_time for c in c1.candidates_by_program["p1"]]
    # Intersecting availability: [15,75) & [20,80) = [20, 75), latest start = 75 - 25 = 50
    assert all(c.venue_id == "v1" for c in c1.candidates_by_program["p1"])
    assert min(starts) == 20
    assert max(starts) == 50
    assert 50 in starts  # exact end boundary included


def test_candidate_generation_includes_boundary_transition_offsets():
    fest = Festival(horizon_start=0, horizon_end=100)
    v1 = Venue(id="v1", capacity=50)
    v2 = Venue(id="v2", capacity=50)
    p1 = Program(id="p1", name="P1", duration=23, participant_ids=frozenset({"s1"}))
    p2 = Program(id="p2", name="P2", duration=20, participant_ids=frozenset({"s1"}))
    problem = SchedulingProblem(
        festival=fest,
        programs=[p1, p2],
        venues=[v1, v2],
        transitions=[VenueTransition("v1", "v2", travel_minutes=7)],
    )
    # Even with step=15, boundary offset 23 + 7 = 30 and 23 are included
    cset = CandidateGenerator.generate(problem, SolverConfig(time_step_minutes=15, include_boundary_candidates=True))
    p2_starts = {c.start_time for c in cset.candidates_by_program["p2"]}
    assert 30 in p2_starts
