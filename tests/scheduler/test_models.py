"""Phase 2 tests for domain models and SchedulingProblem integrity validation."""
import pytest

from festival_scheduler.exceptions import InvalidProblemError
from festival_scheduler.models import (
    AvailabilityWindow,
    Festival,
    Participant,
    Program,
    Team,
    Venue,
    VenueTransition,
)
from festival_scheduler.problem import SchedulingProblem


def test_availability_window_half_open_semantics():
    w1 = AvailabilityWindow(0, 60)
    w2 = AvailabilityWindow(60, 120)
    assert not w1.overlaps(w2)
    assert w1.contains_interval(0, 60)
    assert not w1.contains_interval(0, 61)
    assert w1.intersect(AvailabilityWindow(30, 90)) == AvailabilityWindow(30, 60)
    assert w1.intersect(w2) is None


def test_problem_integrity_rejects_invalid_inputs():
    fest = Festival(horizon_start=0, horizon_end=120)
    v1 = Venue(id="v1", name="Hall 1", capacity=50)

    # Invalid duration
    with pytest.raises(InvalidProblemError):
        SchedulingProblem(
            festival=fest,
            programs=[Program(id="p1", name="Bad", duration=0)],
            venues=[v1],
        ).validate_integrity()

    # Unknown venue
    with pytest.raises(InvalidProblemError):
        SchedulingProblem(
            festival=fest,
            programs=[Program(id="p1", name="P1", duration=30, eligible_venue_ids=frozenset({"missing"}))],
            venues=[v1],
        ).validate_integrity()

    # Unknown participant
    with pytest.raises(InvalidProblemError):
        SchedulingProblem(
            festival=fest,
            programs=[Program(id="p1", name="P1", duration=30, participant_ids=frozenset({"s99"}))],
            venues=[v1],
            participants={"s1": Participant(id="s1", name="A")},
        ).validate_integrity()

    # Unknown team
    with pytest.raises(InvalidProblemError):
        SchedulingProblem(
            festival=fest,
            programs=[Program(id="p1", name="P1", duration=30, team_id="t99")],
            venues=[v1],
            teams={"t1": Team(id="t1", name="T1")},
        ).validate_integrity()

    # Negative travel
    with pytest.raises(InvalidProblemError):
        SchedulingProblem(
            festival=fest,
            programs=[],
            venues=[v1],
            transitions=[VenueTransition("v1", "v1", travel_minutes=-5)],
        ).validate_integrity()
