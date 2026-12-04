"""Independent schedule validator that verifies all hard and soft constraints."""
from __future__ import annotations

from typing import Iterable

from .constraints import compile_problem, evaluate_soft_metrics
from .models import (
    Assignment,
    ScheduleProblem,
    ValidationReport,
    Violation,
)


def _times_overlap(a: Assignment, b: Assignment) -> bool:
    """True when two assignments overlap in wall-clock minutes on the same day."""
    if a.day_id != b.day_id:
        return False
    return a.start_minute < b.end_minute and b.start_minute < a.end_minute


class ScheduleValidator:
    """Independent verifier that inspects a completed schedule without trusting the solver."""

    @classmethod
    def validate(
        cls,
        problem: ScheduleProblem,
        assignments: dict[int, Assignment] | Iterable[Assignment],
        require_complete: bool = True,
    ) -> ValidationReport:
        """Validate a schedule against every hard constraint and report violations."""
        if isinstance(assignments, dict):
            assignment_list = list(assignments.values())
        else:
            assignment_list = list(assignments)

        program_map = problem.program_map()
        venue_map = problem.venue_map()
        slot_map = problem.slot_map()

        violations: list[Violation] = []
        valid_assignments: list[Assignment] = []
        assigned_program_ids: set[int] = set()

        # 1. Per-assignment structural & unary constraint checks (D, E, F, G, H, I)
        for a in assignment_list:
            prog = program_map.get(a.program_id)
            if prog is None:
                violations.append(
                    Violation(
                        constraint="invalid_reference",
                        program_ids=(a.program_id,),
                        description=f"Assignment references unknown program_id={a.program_id}.",
                    )
                )
                continue

            if a.program_id in assigned_program_ids:
                violations.append(
                    Violation(
                        constraint="data_consistency",
                        program_ids=(a.program_id,),
                        description=f"Program '{prog.title}' is scheduled more than once.",
                    )
                )
                continue
            assigned_program_ids.add(a.program_id)

            venue = venue_map.get(a.venue_id)
            if venue is None:
                violations.append(
                    Violation(
                        constraint="invalid_reference",
                        program_ids=(prog.program_id,),
                        description=f"Program '{prog.title}' references unknown venue_id={a.venue_id}.",
                    )
                )
                continue

            # Constraint D: Venue capacity
            needed = prog.effective_participant_count
            if needed > venue.capacity:
                violations.append(
                    Violation(
                        constraint="venue_capacity",
                        program_ids=(prog.program_id,),
                        description=(
                            f"Program '{prog.title}' has {needed} participant(s), "
                            f"exceeding '{venue.name}' capacity ({venue.capacity})."
                        ),
                    )
                )

            # Constraint E: Program duration & contiguous slot occupancy
            occupied_slots = list(range(a.start_slot_index, a.end_slot_index))
            if len(occupied_slots) != prog.duration_slots or a.end_slot_index <= a.start_slot_index:
                violations.append(
                    Violation(
                        constraint="program_duration",
                        program_ids=(prog.program_id,),
                        description=(
                            f"Program '{prog.title}' requires {prog.duration_slots} slot(s), "
                            f"but assignment occupies [{a.start_slot_index}, {a.end_slot_index})."
                        ),
                    )
                )

            if (a.end_minute - a.start_minute) != prog.duration_minutes:
                violations.append(
                    Violation(
                        constraint="program_duration",
                        program_ids=(prog.program_id,),
                        description=(
                            f"Program '{prog.title}' requires {prog.duration_minutes} minutes, "
                            f"but assignment spans {a.end_minute - a.start_minute} minutes."
                        ),
                    )
                )

            missing_slots = [idx for idx in occupied_slots if idx not in slot_map]
            if missing_slots:
                violations.append(
                    Violation(
                        constraint="invalid_reference",
                        program_ids=(prog.program_id,),
                        description=(
                            f"Program '{prog.title}' references non-existent slot indices {missing_slots}."
                        ),
                    )
                )
            else:
                # Verify contiguity & single day
                for i, idx in enumerate(occupied_slots):
                    slot_obj = slot_map[idx]
                    if slot_obj.day_id != a.day_id:
                        violations.append(
                            Violation(
                                constraint="program_duration",
                                program_ids=(prog.program_id,),
                                description=(
                                    f"Program '{prog.title}' spans across multiple days "
                                    f"(slot {idx} on day {slot_obj.day_id} != {a.day_id})."
                                ),
                            )
                        )
                        break
                    if i > 0 and slot_obj.start_minute != slot_map[occupied_slots[i - 1]].end_minute:
                        violations.append(
                            Violation(
                                constraint="program_duration",
                                program_ids=(prog.program_id,),
                                description=(
                                    f"Program '{prog.title}' occupies non-contiguous slots "
                                    f"between {occupied_slots[i - 1]} and {idx}."
                                ),
                            )
                        )
                        break

            # Constraint F: Venue availability
            unavailable = [idx for idx in occupied_slots if idx not in venue.available_slot_indices]
            if unavailable:
                violations.append(
                    Violation(
                        constraint="venue_availability",
                        program_ids=(prog.program_id,),
                        description=(
                            f"Program '{prog.title}' is assigned to '{venue.name}' during "
                            f"unavailable slot(s) {unavailable}."
                        ),
                    )
                )
            if prog.non_stage and not venue.supports_non_stage:
                violations.append(
                    Violation(
                        constraint="venue_availability",
                        program_ids=(prog.program_id,),
                        description=f"Non-stage program '{prog.title}' assigned to stage-only venue '{venue.name}'.",
                    )
                )
            if not prog.non_stage and not venue.supports_stage:
                violations.append(
                    Violation(
                        constraint="venue_availability",
                        program_ids=(prog.program_id,),
                        description=f"Stage program '{prog.title}' assigned to non-stage-only venue '{venue.name}'.",
                    )
                )

            # Constraint G: Program availability
            if prog.allowed_day_ids is not None and a.day_id not in prog.allowed_day_ids:
                violations.append(
                    Violation(
                        constraint="program_availability",
                        program_ids=(prog.program_id,),
                        description=f"Program '{prog.title}' scheduled on disallowed day {a.day_id}.",
                    )
                )
            if prog.earliest_start_minute is not None and a.start_minute < prog.earliest_start_minute:
                violations.append(
                    Violation(
                        constraint="program_availability",
                        program_ids=(prog.program_id,),
                        description=(
                            f"Program '{prog.title}' starts at minute {a.start_minute}, "
                            f"earlier than allowed {prog.earliest_start_minute}."
                        ),
                    )
                )
            if prog.latest_end_minute is not None and a.end_minute > prog.latest_end_minute:
                violations.append(
                    Violation(
                        constraint="program_availability",
                        program_ids=(prog.program_id,),
                        description=(
                            f"Program '{prog.title}' ends at minute {a.end_minute}, "
                            f"later than allowed {prog.latest_end_minute}."
                        ),
                    )
                )
            if prog.allowed_slot_indices is not None:
                disallowed = [idx for idx in occupied_slots if idx not in prog.allowed_slot_indices]
                if disallowed:
                    violations.append(
                        Violation(
                            constraint="program_availability",
                            program_ids=(prog.program_id,),
                            description=(
                                f"Program '{prog.title}' occupies restricted slot(s) {disallowed}."
                            ),
                        )
                    )

            # Constraint H: Group program relationship consistency
            if prog.is_group and prog.student_team_map and prog.team_ids:
                bad_students = [
                    sid
                    for sid in prog.student_ids
                    if sid in prog.student_team_map and prog.student_team_map[sid] not in prog.team_ids
                ]
                if bad_students:
                    violations.append(
                        Violation(
                            constraint="group_consistency",
                            program_ids=(prog.program_id,),
                            description=(
                                f"Group program '{prog.title}' includes student(s) {bad_students} "
                                "whose team is not registered in the program."
                            ),
                        )
                    )

            valid_assignments.append(a)

        # 2. Missing / unscheduled programs check
        unscheduled_ids = [p.program_id for p in problem.programs if p.program_id not in assigned_program_ids]
        if require_complete and unscheduled_ids:
            for pid in unscheduled_ids:
                prog = program_map[pid]
                violations.append(
                    Violation(
                        constraint="missing_assignment",
                        program_ids=(pid,),
                        description=f"Program '{prog.title}' is not assigned to any venue/time slot.",
                    )
                )

        # 3. Pairwise overlap checks (A: Venue, B: Participant, C: Team)
        n = len(valid_assignments)
        for i in range(n):
            a = valid_assignments[i]
            prog_a = program_map[a.program_id]
            for j in range(i + 1, n):
                b = valid_assignments[j]
                if not _times_overlap(a, b):
                    continue
                prog_b = program_map[b.program_id]

                # A. Venue conflict
                if a.venue_id == b.venue_id:
                    v_name = venue_map[a.venue_id].name
                    violations.append(
                        Violation(
                            constraint="venue_overlap",
                            program_ids=(a.program_id, b.program_id),
                            description=(
                                f"Venue clash at '{v_name}' on day {a.day_id}: "
                                f"'{prog_a.title}' and '{prog_b.title}' overlap."
                            ),
                        )
                    )

                # B. Participant conflict
                shared_students = prog_a.student_ids & prog_b.student_ids
                if shared_students:
                    sample = sorted(shared_students)[:5]
                    violations.append(
                        Violation(
                            constraint="participant_overlap",
                            program_ids=(a.program_id, b.program_id),
                            description=(
                                f"Participant clash between '{prog_a.title}' and '{prog_b.title}' "
                                f"on day {a.day_id} for {len(shared_students)} student(s) (e.g. {sample})."
                            ),
                        )
                    )

                # C. Team conflict
                shared_teams = prog_a.team_ids & prog_b.team_ids
                if shared_teams:
                    sample_t = sorted(shared_teams)[:5]
                    violations.append(
                        Violation(
                            constraint="team_overlap",
                            program_ids=(a.program_id, b.program_id),
                            description=(
                                f"Team clash between '{prog_a.title}' and '{prog_b.title}' "
                                f"on day {a.day_id} for team(s) {sample_t}."
                            ),
                        )
                    )

        # Compute soft metrics safely if all references are valid
        soft_metrics: dict[str, float] = {}
        try:
            compiled = compile_problem(problem)
            clean_refs = [
                a for a in valid_assignments
                if a.program_id in compiled.program_by_id and a.venue_id in compiled.venue_by_id
            ]
            soft_metrics = evaluate_soft_metrics(compiled, clean_refs)
        except Exception:
            soft_metrics = {}

        total_programs = len(problem.programs)
        scheduled_programs = len(assigned_program_ids)
        unscheduled_programs = len(unscheduled_ids)
        hard_count = len(violations)
        is_valid = hard_count == 0 and (not require_complete or unscheduled_programs == 0)

        if is_valid:
            summary = f"Valid schedule: {scheduled_programs}/{total_programs} programs scheduled with 0 hard violations."
        else:
            summary = (
                f"Invalid schedule: {scheduled_programs}/{total_programs} scheduled, "
                f"{unscheduled_programs} unscheduled, {hard_count} hard violation(s)."
            )

        return ValidationReport(
            total_programs=total_programs,
            scheduled_programs=scheduled_programs,
            unscheduled_programs=unscheduled_programs,
            hard_violation_count=hard_count,
            violations=violations,
            soft_metrics=soft_metrics,
            is_valid=is_valid,
            summary=summary,
        )
