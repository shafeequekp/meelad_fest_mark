"""Independent hard-constraint validator inspecting only Problem and Schedule."""
from __future__ import annotations

from .constraints import (
    check_assignment_windows,
    check_participant_pair_conflict,
    check_team_pair_conflict,
    check_venue_eligibility,
    check_venue_pair_conflict,
)
from .exceptions import InvalidProblemError
from .models import Program, Schedule, Venue
from .problem import SchedulingProblem
from .results import ValidationErrorItem, ValidationResult


class ScheduleValidator:
    """Zero-trust validator verifying every constraint directly from the input Problem."""

    CHECKED_CONSTRAINTS = [
        "problem_integrity",
        "completeness_and_unknown_programs",
        "venue_eligibility_and_capacity",
        "availability_windows_and_duration",
        "venue_overlap_changeover_and_setup",
        "participant_overlap_and_travel_time",
        "team_overlap",
    ]

    @classmethod
    def validate(cls, problem: SchedulingProblem, schedule: Schedule) -> ValidationResult:
        """Validate ``schedule`` independently against all hard constraints of ``problem``."""
        errors: list[ValidationErrorItem] = []

        try:
            problem.validate_integrity()
        except InvalidProblemError as exc:
            errors.append(
                ValidationErrorItem(
                    constraint="problem_integrity",
                    program_ids=(),
                    description=str(exc),
                )
            )
            return ValidationResult(
                is_valid=False,
                errors=errors,
                checked_constraints=list(cls.CHECKED_CONSTRAINTS),
                summary=f"Invalid problem definition: {exc}",
            )

        program_map: dict[str, Program] = {p.id: p for p in problem.programs}
        venue_map: dict[str, Venue] = {v.id: v for v in problem.venues}
        assignments = schedule.assignments

        # 1. Missing and extraneous programs
        for prog in problem.programs:
            if prog.id not in assignments:
                errors.append(
                    ValidationErrorItem(
                        constraint="completeness_and_unknown_programs",
                        program_ids=(prog.id,),
                        description=f"Program '{prog.id}' is missing from the schedule.",
                    )
                )
        for pid in sorted(assignments.keys()):
            if pid not in program_map:
                errors.append(
                    ValidationErrorItem(
                        constraint="completeness_and_unknown_programs",
                        program_ids=(pid,),
                        description=f"Schedule contains unknown program '{pid}'.",
                    )
                )

        # 2. Unary checks per scheduled program
        valid_pairs: list[tuple[Program, object]] = []
        for prog in problem.programs:
            assign = assignments.get(prog.id)
            if assign is None:
                continue
            if assign.program_id != prog.id:
                errors.append(
                    ValidationErrorItem(
                        constraint="completeness_and_unknown_programs",
                        program_ids=(prog.id,),
                        description=(
                            f"Assignment key '{prog.id}' mismatches payload program_id '{assign.program_id}'."
                        ),
                    )
                )
                continue
            venue = venue_map.get(assign.venue_id)
            if venue is None:
                errors.append(
                    ValidationErrorItem(
                        constraint="venue_eligibility_and_capacity",
                        program_ids=(prog.id,),
                        description=f"Program '{prog.id}' assigned to unknown venue '{assign.venue_id}'.",
                    )
                )
                continue

            elig_err = check_venue_eligibility(prog, venue)
            if elig_err is not None:
                errors.append(
                    ValidationErrorItem(
                        constraint="venue_eligibility_and_capacity",
                        program_ids=(prog.id,),
                        description=elig_err,
                    )
                )

            win_err = check_assignment_windows(
                prog, venue, assign.start_time, assign.end_time, problem
            )
            if win_err is not None:
                errors.append(
                    ValidationErrorItem(
                        constraint="availability_windows_and_duration",
                        program_ids=(prog.id,),
                        description=win_err,
                    )
                )
            valid_pairs.append((prog, assign))

        # 3. Pairwise resource, changeover, travel, and team checks
        n = len(valid_pairs)
        for i in range(n):
            p1, a1 = valid_pairs[i]
            for j in range(i + 1, n):
                p2, a2 = valid_pairs[j]

                v_err = check_venue_pair_conflict(a1, a2, problem, p1=p1, p2=p2)
                if v_err is not None:
                    errors.append(
                        ValidationErrorItem(
                            constraint="venue_overlap_changeover_and_setup",
                            program_ids=(p1.id, p2.id),
                            description=v_err,
                        )
                    )

                p_err = check_participant_pair_conflict(p1, a1, p2, a2, problem)
                if p_err is not None:
                    errors.append(
                        ValidationErrorItem(
                            constraint="participant_overlap_and_travel_time",
                            program_ids=(p1.id, p2.id),
                            description=p_err,
                        )
                    )

                t_err = check_team_pair_conflict(p1, a1, p2, a2)
                if t_err is not None:
                    errors.append(
                        ValidationErrorItem(
                            constraint="team_overlap",
                            program_ids=(p1.id, p2.id),
                            description=t_err,
                        )
                    )

        is_valid = len(errors) == 0
        summary = (
            f"Valid schedule for {len(problem.programs)} program(s) across {len(problem.venues)} venue(s)."
            if is_valid
            else f"Validation failed with {len(errors)} constraint violation(s)."
        )
        return ValidationResult(
            is_valid=is_valid,
            errors=errors,
            checked_constraints=list(cls.CHECKED_CONSTRAINTS),
            summary=summary,
        )
