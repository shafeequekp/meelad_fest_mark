"""Phase 3 tests for forward checking and AC-3 propagation."""
from festival_scheduler.candidate_generator import CandidateGenerator
from festival_scheduler.models import (
    Festival,
    Program,
    SolverConfig,
    Venue,
    VenueTransition,
)
from festival_scheduler.problem import SchedulingProblem
from festival_scheduler.propagation import forward_check, propagate_ac3
from festival_scheduler.state import SearchState


def test_forward_checking_respects_changeover_and_travel():
    fest = Festival(horizon_start=0, horizon_end=100)
    v1 = Venue(id="v1", capacity=50, changeover_minutes=10)
    v2 = Venue(id="v2", capacity=50)
    p1 = Program(id="p1", name="A", duration=20, participant_ids=frozenset({"s1"}))
    p2 = Program(id="p2", name="B", duration=20, participant_ids=frozenset({"s1"}))
    problem = SchedulingProblem(
        festival=fest,
        programs=[p1, p2],
        venues=[v1, v2],
        transitions=[VenueTransition("v1", "v2", travel_minutes=15)],
    )
    cset = CandidateGenerator.generate(problem, SolverConfig(time_step_minutes=1))
    state = SearchState(problem, cset)

    # Find candidate for p1 at v1 starting at 0 -> ends at 20
    p1_cand_idx = next(
        i for i, c in enumerate(state.candidates[0]) if c.venue_id == "v1" and c.start_time == 0
    )
    cp = state.checkpoint()
    state.assign(0, p1_cand_idx)
    ok, pruned, ops, _ = forward_check(state, 0, p1_cand_idx)
    assert ok is True
    assert pruned > 0
    assert ops >= 1

    # Verify remaining p2 starts at v1 are >= 20 + 10 = 30
    v1_slice = state.venue_slices[1]["v1"]
    min_v1, _ = state.active_venue_minmax(1, v1_slice)
    assert min_v1 == 30

    # Verify remaining p2 starts at v2 are >= 20 + 15 = 35
    v2_slice = state.venue_slices[1]["v2"]
    min_v2, _ = state.active_venue_minmax(1, v2_slice)
    assert min_v2 == 35

    # Rollback restores untouched domain
    state.rollback(cp)
    assert state.domain_counts[1] == len(state.candidates[1])


def test_ac3_detects_infeasible_pigeonhole_at_root():
    fest = Festival(horizon_start=0, horizon_end=35)
    v1 = Venue(id="v1", capacity=50)
    # 3 programs of duration 20 on 1 venue in 35 minutes -> impossible even pairwise/chained!
    progs = [
        Program(id="p1", name="A", duration=20, participant_ids=frozenset({"s1"})),
        Program(id="p2", name="B", duration=20, participant_ids=frozenset({"s1"})),
        Program(id="p3", name="C", duration=20, participant_ids=frozenset({"s1"})),
    ]
    problem = SchedulingProblem(festival=fest, programs=progs, venues=[v1])
    cset = CandidateGenerator.generate(problem, SolverConfig(time_step_minutes=1))
    state = SearchState(problem, cset)

    ok, _, _ = propagate_ac3(state)
    # Wait: 35m with dur=20 -> each program's domain is [0, 15].
    # For any pair: earliest is 0 -> min_s + 20 = 20 > 15!
    # Wait: max_s = 15 -> max_s - dur = -5!
    # Forbidden interval: [15 - 20 + 1, 0 + 20 - 1] = [-4, 19], which covers ALL of [0, 15]!
    # So root AC-3 wipes out EVERY domain in step 1 without even starting search!
    assert ok is False
