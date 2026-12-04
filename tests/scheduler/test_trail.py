"""Phase 3 tests for Trail and SearchState exact rollback behavior."""
from festival_scheduler.candidate_generator import CandidateGenerator
from festival_scheduler.models import Festival, Program, SolverConfig, Venue
from festival_scheduler.problem import SchedulingProblem
from festival_scheduler.state import SearchState


def test_trail_nested_checkpoints_exact_rollback():
    fest = Festival(horizon_start=0, horizon_end=60)
    v1 = Venue(id="v1", capacity=50)
    p1 = Program(id="p1", name="P1", duration=20)
    p2 = Program(id="p2", name="P2", duration=20)
    problem = SchedulingProblem(festival=fest, programs=[p1, p2], venues=[v1])
    cset = CandidateGenerator.generate(problem, SolverConfig(time_step_minutes=10))
    state = SearchState(problem, cset)

    snap0 = state.snapshot_domains()
    cp1 = state.checkpoint()
    state.assign(0, 0)
    state.narrow_domain(1, state.domain_masks[1] & ~0b11)
    snap1 = state.snapshot_domains()
    assert snap1 != snap0

    cp2 = state.checkpoint()
    state.assign(1, 2)
    state.narrow_domain(1, 1 << 2)
    assert state.assigned == [0, 2]
    assert state.domain_counts[1] == 1

    # Rollback inner checkpoint restores snap1 exactly
    state.rollback(cp2)
    assert state.snapshot_domains() == snap1

    # Rollback outer checkpoint restores initial snap0 with zero leaks
    state.rollback(cp1)
    assert state.snapshot_domains() == snap0
    assert len(state.trail) == 0
    assert state.trail.rollback_count > 0
