"""Comprehensive automated tests for fest_scheduler (Tests 1-12)."""
from __future__ import annotations

import unittest

from fest_scheduler import (
    Assignment,
    ConstraintScheduler,
    ProgramSpec,
    ScheduleProblem,
    ScheduleValidator,
    SolverConfig,
    TimeSlot,
    VenueSpec,
)
from fest_scheduler.benchmarks import run_benchmark


def _make_slots(num_days: int = 1, slots_per_day: int = 8, slot_minutes: int = 30) -> list[TimeSlot]:
    slots: list[TimeSlot] = []
    idx = 0
    for day in range(1, num_days + 1):
        for s in range(slots_per_day):
            start = 9 * 60 + s * slot_minutes
            slots.append(
                TimeSlot(
                    slot_index=idx,
                    day_id=day,
                    day_label=f"Day {day}",
                    start_minute=start,
                    end_minute=start + slot_minutes,
                )
            )
            idx += 1
    return slots


class SchedulingEngineTests(unittest.TestCase):
    """Tests 1-12 covering hard/soft constraints, solver heuristics, validation, and benchmark."""

    def test_01_basic_scheduling(self) -> None:
        """Test 1: Multiple programs and venues generate a valid conflict-free schedule."""
        slots = _make_slots(num_days=1, slots_per_day=4)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(venue_id=1, name="Main Hall", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=2, name="Annex Hall", capacity=50, available_slot_indices=all_idx),
        ]
        programs = [
            ProgramSpec(1, "Qirath", 1, 30, student_ids=frozenset({1, 2})),
            ProgramSpec(2, "Speech", 1, 30, student_ids=frozenset({3, 4})),
            ProgramSpec(3, "Essay", 2, 60, student_ids=frozenset({5, 6})),
            ProgramSpec(4, "Quiz", 1, 30, team_ids=frozenset({10, 11}), is_general=True),
        ]
        problem = ScheduleProblem(programs=programs, venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)

        self.assertEqual(result.status, "feasible")
        self.assertEqual(len(result.assignments), 4)
        self.assertIsNotNone(result.validation_report)
        self.assertTrue(result.validation_report.is_valid)
        self.assertEqual(result.validation_report.hard_violation_count, 0)

    def test_02_venue_overlap_prevented(self) -> None:
        """Test 2: Two programs never occupy the same venue at overlapping times."""
        slots = _make_slots(num_days=1, slots_per_day=3)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [VenueSpec(venue_id=1, name="Single Hall", capacity=100, available_slot_indices=all_idx)]
        programs = [
            ProgramSpec(1, "P1", 1, 30, student_ids=frozenset({1})),
            ProgramSpec(2, "P2", 1, 30, student_ids=frozenset({2})),
            ProgramSpec(3, "P3", 1, 30, student_ids=frozenset({3})),
        ]
        problem = ScheduleProblem(programs=programs, venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)

        self.assertEqual(result.status, "feasible")
        assigned_slots = [a.start_slot_index for a in result.assignments.values()]
        self.assertEqual(sorted(assigned_slots), [0, 1, 2])

    def test_03_participant_conflict_prevented(self) -> None:
        """Test 3: A student registered in multiple programs is never double-booked."""
        slots = _make_slots(num_days=1, slots_per_day=3)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(venue_id=1, name="Hall A", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=2, name="Hall B", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=3, name="Hall C", capacity=100, available_slot_indices=all_idx),
        ]
        # Student 42 is in all 3 programs -> must be at 3 distinct time slots even with 3 venues
        programs = [
            ProgramSpec(1, "Recitation", 1, 30, student_ids=frozenset({42, 101})),
            ProgramSpec(2, "Elocution", 1, 30, student_ids=frozenset({42, 102})),
            ProgramSpec(3, "Calligraphy", 1, 30, student_ids=frozenset({42, 103})),
        ]
        problem = ScheduleProblem(programs=programs, venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)

        self.assertEqual(result.status, "feasible")
        starts = [a.start_slot_index for a in result.assignments.values()]
        self.assertEqual(len(set(starts)), 3)

    def test_04_team_conflict_prevented(self) -> None:
        """Test 4: A team participating in multiple programs never receives overlapping slots."""
        slots = _make_slots(num_days=1, slots_per_day=3)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(venue_id=1, name="Stage 1", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=2, name="Stage 2", capacity=100, available_slot_indices=all_idx),
        ]
        programs = [
            ProgramSpec(1, "Quiz", 1, 30, team_ids=frozenset({1, 2}), is_general=True),
            ProgramSpec(2, "Debate", 1, 30, team_ids=frozenset({1, 3}), is_general=True),
            ProgramSpec(3, "Nasheed", 1, 30, team_ids=frozenset({1}), is_general=True),
        ]
        problem = ScheduleProblem(programs=programs, venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)

        self.assertEqual(result.status, "feasible")
        starts = [a.start_slot_index for a in result.assignments.values()]
        self.assertEqual(len(set(starts)), 3)

    def test_05_venue_capacity_respected(self) -> None:
        """Test 5: Programs are never assigned to venues with insufficient capacity."""
        slots = _make_slots(num_days=1, slots_per_day=4)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(venue_id=1, name="Small Room", capacity=10, available_slot_indices=all_idx),
            VenueSpec(venue_id=2, name="Large Auditorium", capacity=100, available_slot_indices=all_idx),
        ]
        big_prog = ProgramSpec(
            1, "Mega Choir", 1, 30,
            student_ids=frozenset(range(1, 31)),
            participant_count=30,
        )
        small_prog = ProgramSpec(
            2, "Solo Poem", 1, 30,
            student_ids=frozenset({99, 100}),
            participant_count=2,
        )
        problem = ScheduleProblem(programs=[big_prog, small_prog], venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)

        self.assertEqual(result.status, "feasible")
        self.assertEqual(result.assignments[1].venue_id, 2)

    def test_06_program_duration_reserves_multiple_slots(self) -> None:
        """Test 6: Multi-slot programs reserve the venue and participants across all occupied slots."""
        slots = _make_slots(num_days=1, slots_per_day=4)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(venue_id=1, name="Hall A", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=2, name="Hall B", capacity=100, available_slot_indices=all_idx),
        ]
        # Long program occupies 3 slots (90 min); short program shares student 1 so must go in the 4th slot
        long_prog = ProgramSpec(1, "Drama", 3, 90, student_ids=frozenset({1, 2}))
        short_prog = ProgramSpec(2, "Story", 1, 30, student_ids=frozenset({1}))
        # Third program shares NO students with 1 or 2 -> can run concurrently in Hall B
        other_prog = ProgramSpec(3, "Painting", 2, 60, student_ids=frozenset({3}))

        problem = ScheduleProblem(programs=[long_prog, short_prog, other_prog], venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)

        self.assertEqual(result.status, "feasible")
        a_long = result.assignments[1]
        a_short = result.assignments[2]
        self.assertEqual(a_long.end_slot_index - a_long.start_slot_index, 3)
        self.assertFalse(a_long.start_slot_index < a_short.end_slot_index and a_short.start_slot_index < a_long.end_slot_index)

    def test_07_group_programs_with_multiple_teams_and_students(self) -> None:
        """Test 7: Group programs enforce both student and team conflicts simultaneously."""
        slots = _make_slots(num_days=1, slots_per_day=3)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(venue_id=1, name="Stage 1", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=2, name="Stage 2", capacity=100, available_slot_indices=all_idx),
        ]
        # Group program involves Teams 1 & 2 and Students 10, 11 (Team 1) + 20, 21 (Team 2)
        group_prog = ProgramSpec(
            1, "Group Song", 1, 30,
            student_ids=frozenset({10, 11, 20, 21}),
            team_ids=frozenset({1, 2}),
            is_group=True,
            student_team_map={10: 1, 11: 1, 20: 2, 21: 2},
        )
        # Individual program shares Student 10 -> cannot overlap Group Song
        indiv_prog = ProgramSpec(2, "Solo", 1, 30, student_ids=frozenset({10}))
        # General program shares Team 2 -> cannot overlap Group Song
        gen_prog = ProgramSpec(3, "Team Quiz", 1, 30, team_ids=frozenset({2}), is_general=True)

        problem = ScheduleProblem(programs=[group_prog, indiv_prog, gen_prog], venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)

        self.assertEqual(result.status, "feasible")
        g_slot = result.assignments[1].start_slot_index
        self.assertNotEqual(result.assignments[2].start_slot_index, g_slot)
        self.assertNotEqual(result.assignments[3].start_slot_index, g_slot)

    def test_08_unsatisfiable_scheduling_proven(self) -> None:
        """Test 8: Solver proves unsatisfiability when no conflict-free schedule exists."""
        # Case A: 3 mutually conflicting programs with only 2 time slots (pigeonhole / K3 > 2 colors)
        slots = _make_slots(num_days=1, slots_per_day=2)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(venue_id=1, name="Stage 1", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=2, name="Stage 2", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=3, name="Stage 3", capacity=100, available_slot_indices=all_idx),
        ]
        programs = [
            ProgramSpec(1, "P1", 1, 30, student_ids=frozenset({1, 2})),
            ProgramSpec(2, "P2", 1, 30, student_ids=frozenset({2, 3})),
            ProgramSpec(3, "P3", 1, 30, student_ids=frozenset({1, 3})),
        ]
        problem = ScheduleProblem(programs=programs, venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)

        self.assertEqual(result.status, "unsatisfiable")
        self.assertIn("unsatisfiable", result.explanation.lower())

        # Case B: Insufficient venue capacity
        big = ProgramSpec(10, "Big", 1, 30, student_ids=frozenset(range(1, 50)), participant_count=49)
        small_venue = VenueSpec(1, "Tiny", 10, all_idx)
        res_cap = ConstraintScheduler().solve(ScheduleProblem(programs=[big], venues=[small_venue], slots=slots))
        self.assertEqual(res_cap.status, "unsatisfiable")
        self.assertIn("capacity", res_cap.explanation.lower())

    def test_09_search_limit_distinguished_from_unsatisfiable(self) -> None:
        """Test 9: Search limit reached is reported separately from proven infeasibility."""
        slots = _make_slots(num_days=1, slots_per_day=6)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(venue_id=1, name="Stage 1", capacity=100, available_slot_indices=all_idx),
            VenueSpec(venue_id=2, name="Stage 2", capacity=100, available_slot_indices=all_idx),
        ]
        programs = [
            ProgramSpec(i, f"Prog {i}", 1, 30, student_ids=frozenset({i}))
            for i in range(1, 11)
        ]
        problem = ScheduleProblem(programs=programs, venues=venues, slots=slots)
        cfg = SolverConfig(
            max_nodes=3,
            enable_bounded_fallback=False,
        )
        result = ConstraintScheduler(cfg).solve(problem)

        self.assertEqual(result.status, "search_limit_reached")
        self.assertIn("search limit", result.explanation.lower())

    def test_10_independent_validator_detects_all_deliberate_conflicts(self) -> None:
        """Test 10: Independent validator detects deliberately introduced violations."""
        slots = _make_slots(num_days=1, slots_per_day=4)
        venues = [
            VenueSpec(venue_id=1, name="Small Hall", capacity=5, available_slot_indices=frozenset({0, 1, 2})),
            VenueSpec(venue_id=2, name="Big Hall", capacity=50, available_slot_indices=frozenset({0, 1, 2, 3})),
        ]
        programs = [
            ProgramSpec(1, "P1", 1, 30, student_ids=frozenset({1, 2, 3, 4, 5, 6}), participant_count=6),
            ProgramSpec(2, "P2", 1, 30, student_ids=frozenset({1}), team_ids=frozenset({10}), is_group=True,
                        student_team_map={1: 999}),  # invalid team relation
            ProgramSpec(3, "P3", 2, 60, team_ids=frozenset({10}), is_general=True,
                        earliest_start_minute=10 * 60),
            ProgramSpec(4, "MissingProg", 1, 30, student_ids=frozenset({20})),
        ]
        problem = ScheduleProblem(programs=programs, venues=venues, slots=slots)

        # Deliberately introduce multiple simultaneous violations:
        # - P1 in Small Hall (capacity 6 > 5) AND slot 3 (unavailable in Small Hall)
        # - P2 in Big Hall at slot 0..1 (overlaps P3 on team 10, plus invalid group student_team_map)
        # - P3 in Big Hall at slot 0..1 (venue overlap with P2, wrong duration 1 slot instead of 2, starts 09:00 < 10:00)
        # - P4 missing completely
        bad_assignments = {
            1: Assignment(1, venue_id=1, day_id=1, start_slot_index=3, end_slot_index=4, start_minute=630, end_minute=660),
            2: Assignment(2, venue_id=2, day_id=1, start_slot_index=0, end_slot_index=1, start_minute=540, end_minute=570),
            3: Assignment(3, venue_id=2, day_id=1, start_slot_index=0, end_slot_index=1, start_minute=540, end_minute=570),
        }
        report = ScheduleValidator.validate(problem, bad_assignments, require_complete=True)

        self.assertFalse(report.is_valid)
        self.assertGreaterEqual(report.hard_violation_count, 7)
        kinds = {v.constraint for v in report.violations}
        for expected in (
            "venue_capacity",
            "venue_availability",
            "venue_overlap",
            "team_overlap",
            "program_duration",
            "program_availability",
            "group_consistency",
            "missing_assignment",
        ):
            self.assertIn(expected, kinds, f"Expected violation '{expected}' not detected")

    def test_11_manual_modification_conflict_detection(self) -> None:
        """Test 11: Moving an entry manually into a conflicting slot is rejected by validation."""
        slots = _make_slots(num_days=1, slots_per_day=4)
        all_idx = frozenset(s.slot_index for s in slots)
        venues = [
            VenueSpec(1, "Main", 100, all_idx),
            VenueSpec(2, "Annex", 100, all_idx),
        ]
        programs = [
            ProgramSpec(1, "A", 1, 30, student_ids=frozenset({7})),
            ProgramSpec(2, "B", 1, 30, student_ids=frozenset({7})),
        ]
        problem = ScheduleProblem(programs=programs, venues=venues, slots=slots)
        result = ConstraintScheduler().solve(problem)
        self.assertTrue(result.validation_report.is_valid)

        # Simulate manual edit: move program 2 to the exact same slot as program 1 (different venue)
        a1 = result.assignments[1]
        edited = dict(result.assignments)
        edited[2] = Assignment(
            program_id=2,
            venue_id=2 if a1.venue_id == 1 else 1,
            day_id=a1.day_id,
            start_slot_index=a1.start_slot_index,
            end_slot_index=a1.end_slot_index,
            start_minute=a1.start_minute,
            end_minute=a1.end_minute,
        )
        revalidated = ScheduleValidator.validate(problem, edited, require_complete=True)
        self.assertFalse(revalidated.is_valid)
        self.assertIn("participant_overlap", {v.constraint for v in revalidated.violations})

    def test_12_large_scale_benchmark_200_programs_20_venues_2000_participants(self) -> None:
        """Test 12: Target benchmark (200 programs, 20 venues, 2,000 participants)."""
        report = run_benchmark(num_programs=200, num_venues=20, num_participants=2000)

        self.assertEqual(report.status, "feasible")
        self.assertEqual(report.scheduled_programs, 200)
        self.assertEqual(report.unscheduled_programs, 0)
        self.assertEqual(report.hard_violations, 0)
        self.assertGreater(report.nodes_explored, 0)
        self.assertLess(report.execution_seconds, 15.0)


if __name__ == "__main__":
    unittest.main()
