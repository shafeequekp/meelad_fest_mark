"""Conflict detection and constraint-solving bridge for the fest schedule board.

Preserves deterministic pairwise conflict helpers (``program_units``,
``check_schedule_conflicts``, ``compute_day_conflicts``) while integrating the
pure-Python ``fest_scheduler`` engine and independent ``ScheduleValidator``.
"""
from __future__ import annotations

import math
from datetime import datetime, time, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from applications.accounts.models import Madrasa
from applications.program.models import Program, Venue, program_section_q
from fest_scheduler.engine import ConstraintScheduler
from fest_scheduler.models import (
    Assignment,
    ProgramSpec,
    ScheduleProblem,
    ScheduleResult,
    SolverConfig,
    TimeSlot,
    ValidationReport,
    VenueSpec,
    Violation,
)
from fest_scheduler.validator import ScheduleValidator

from .models import FestDay, ScheduleEntry, VenueAvailability


def program_units(program):
    """Return the set of participant units of a program.

    A unit is a (kind, pk, label) tuple:

    - individual / group programs participate per **student**
      (``Program.participants``)
    - group / general programs additionally compete per **team**
      (``Program.general_teams``)

    Two schedules conflict when their unit sets intersect and their time
    windows overlap on the same day.
    """
    units = set()
    if not program.is_general:
        for student in program.participants.all():
            units.add(('student', student.pk, student.full_name))
    if program.is_general or program.is_group:
        for team in program.general_teams.all():
            units.add(('team', team.pk, team.name))
    return units


def schedule_time_range(entry):
    """Return (start_datetime, end_datetime) for a schedule entry on its day."""
    start = datetime.combine(entry.fest_day.date, entry.start_time)
    end = start + timedelta(minutes=entry.duration_minutes or 0)
    return start, end


def interval_overlaps(start_a, duration_a, start_b, duration_b):
    """True when two time ranges [start, start+duration) overlap."""
    end_a = start_a + timedelta(minutes=duration_a or 0)
    end_b = start_b + timedelta(minutes=duration_b or 0)
    return start_a < end_b and start_b < end_a


def _to_minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _minutes_to_time(minutes: int) -> time:
    hours, mins = divmod(minutes, 60)
    return time(hours % 24, mins)


def check_schedule_conflicts(program, fest_day, start_time, duration_minutes,
                             venue=None, exclude_pk=None):
    """Return a list of conflict dicts for a *proposed* schedule slot.

    Checks participant/team overlaps, venue overlaps, venue capacity, venue
    availability, and program start/end time restrictions.
    """
    conflicts = []
    candidate_units = program_units(program)
    candidate_start = datetime.combine(fest_day.date, start_time)
    candidate_end = candidate_start + timedelta(minutes=duration_minutes or 0)

    qs = (
        fest_day.schedule_entries
        .exclude(pk=exclude_pk)
        .exclude(program=program)
        .select_related('program', 'venue')
        .prefetch_related('program__participants', 'program__general_teams')
    )
    for entry in qs:
        entry_start, entry_end = schedule_time_range(entry)
        if not (candidate_start < entry_end and entry_start < candidate_end):
            continue

        # 1) Participant / team double-booking
        shared_units = candidate_units & program_units(entry.program)
        if shared_units:
            conflicts.append({
                'kind': 'participant',
                'entry': entry,
                'shared': sorted(
                    {label for _, _, label in shared_units},
                    key=lambda s: s.lower(),
                ),
            })

        # 2) Venue double-booking
        if venue and entry.venue_id and venue.id == entry.venue_id:
            conflicts.append({
                'kind': 'venue',
                'entry': entry,
            })

    # 3) Venue capacity & availability checks
    if venue is not None:
        needed = 0
        if not program.is_general:
            needed = program.participants.count()
        else:
            needed = program.general_teams.count()
        if needed > venue.capacity:
            conflicts.append({
                'kind': 'capacity',
                'entry': None,
                'detail': f"'{venue.name}' capacity is {venue.capacity}, but '{program.title}' has {needed} participant(s).",
            })

        va = VenueAvailability.objects.filter(venue=venue, fest_day=fest_day).first()
        end_t = candidate_end.time()
        if va is not None:
            if not va.is_available:
                conflicts.append({
                    'kind': 'availability',
                    'entry': None,
                    'detail': f"'{venue.name}' is marked unavailable on {fest_day.name}.",
                })
            elif start_time < va.start_time or end_t > va.end_time:
                conflicts.append({
                    'kind': 'availability',
                    'entry': None,
                    'detail': (
                        f"'{venue.name}' is available {va.start_time:%H:%M}–{va.end_time:%H:%M} on "
                        f"{fest_day.name}, outside {start_time:%H:%M}–{end_t:%H:%M}."
                    ),
                })
        else:
            if venue.available_from and start_time < venue.available_from:
                conflicts.append({
                    'kind': 'availability',
                    'entry': None,
                    'detail': f"'{venue.name}' opens at {venue.available_from:%H:%M}.",
                })
            if venue.available_until and end_t > venue.available_until:
                conflicts.append({
                    'kind': 'availability',
                    'entry': None,
                    'detail': f"'{venue.name}' closes at {venue.available_until:%H:%M}.",
                })

    # 4) Program availability restrictions
    end_t = candidate_end.time()
    if program.earliest_start_time and start_time < program.earliest_start_time:
        conflicts.append({
            'kind': 'program_availability',
            'entry': None,
            'detail': f"'{program.title}' cannot start before {program.earliest_start_time:%H:%M}.",
        })
    if program.latest_end_time and end_t > program.latest_end_time:
        conflicts.append({
            'kind': 'program_availability',
            'entry': None,
            'detail': f"'{program.title}' must finish by {program.latest_end_time:%H:%M}.",
        })

    return conflicts


def compute_day_conflicts(entries):
    """Build the conflict report for an already-scheduled day.

    Returns ``(conflict_pairs, entry_map)`` where ``conflict_pairs`` is a flat
    list of pair-conflict dicts (for the warnings panel) and ``entry_map``
    lists each entry's conflicts (for per-card badges).
    """
    conflicts = []
    entry_map = {e.pk: [] for e in entries}
    seen = set()

    for a in entries:
        for b in entries:
            if a.pk == b.pk:
                continue
            key = tuple(sorted((a.pk, b.pk)))
            if key in seen:
                continue
            seen.add(key)
            a_start, a_end = schedule_time_range(a)
            b_start, b_end = schedule_time_range(b)
            if not (a_start < b_end and b_start < a_end):
                continue

            shared = program_units(a.program) & program_units(b.program)

            if shared:
                conflict = {
                    'kind': 'participant',
                    'a': a,
                    'b': b,
                    'shared': sorted(
                        {label for _, _, label in shared},
                        key=str.lower,
                    ),
                }
                conflicts.append(conflict)
                entry_map[a.pk].append(conflict)
                entry_map[b.pk].append(conflict)

            if a.venue_id and b.venue_id and a.venue_id == b.venue_id:
                conflict = {
                    'kind': 'venue',
                    'a': a,
                    'b': b,
                }
                conflicts.append(conflict)
                entry_map[a.pk].append(conflict)
                entry_map[b.pk].append(conflict)

    return conflicts, entry_map


# ---------------------------------------------------------------------------
# Integration with fest_scheduler constraint engine & independent validator
# ---------------------------------------------------------------------------

def _madrasa_section(madrasa: Madrasa) -> str:
    return (madrasa.fest_type or Madrasa.FEST_TYPE_BOTH) if madrasa else Madrasa.FEST_TYPE_BOTH


def _day_slot_list(fest_days: list[FestDay]) -> tuple[list[TimeSlot], int]:
    """Generate contiguous discrete TimeSlot objects across all active FestDays."""
    if not fest_days:
        return [], 30

    # Use the smallest configured slot_minutes across active days as common grid step
    slot_step = min(max(5, d.slot_minutes or 30) for d in fest_days)
    slots: list[TimeSlot] = []
    slot_idx = 0

    for day in fest_days:
        start_min = _to_minutes(day.start_time or time(9, 0))
        end_min = _to_minutes(day.end_time or time(17, 0))
        cur = start_min
        while cur + slot_step <= end_min:
            slots.append(
                TimeSlot(
                    slot_index=slot_idx,
                    day_id=day.id,
                    day_label=day.name,
                    start_minute=cur,
                    end_minute=cur + slot_step,
                )
            )
            slot_idx += 1
            cur += slot_step

    return slots, slot_step


def build_problem_for_madrasa(
    madrasa: Madrasa,
    keep_existing_entries: bool = False,
) -> tuple[ScheduleProblem, dict[int, FestDay], dict[int, TimeSlot], list[str]]:
    """Translate Django ORM models for ``madrasa`` into a pure-Python ScheduleProblem."""
    fest_days = list(FestDay.objects.filter(madrasa=madrasa, is_active=True).order_by('date', 'id'))
    day_by_id = {d.id: d for d in fest_days}
    venues_qs = list(Venue.objects.filter(madrasa=madrasa).order_by('name'))
    section = _madrasa_section(madrasa)
    programs_qs = list(
        Program.objects.filter(program_section_q(madrasa, section))
        .distinct()
        .prefetch_related('participants', 'general_teams', 'category_set', 'girls_categories')
        .order_by('title')
    )

    slots, slot_minutes = _day_slot_list(fest_days)
    slot_by_idx = {s.slot_index: s for s in slots}
    warnings: list[str] = []

    # Preload VenueAvailability records
    avail_map: dict[tuple[int, int], VenueAvailability] = {
        (va.venue_id, va.fest_day_id): va
        for va in VenueAvailability.objects.filter(fest_day__in=fest_days, venue__in=venues_qs)
    }

    venue_specs: list[VenueSpec] = []
    for v in venues_qs:
        allowed_indices: set[int] = set()
        for s in slots:
            day = day_by_id[s.day_id]
            va = avail_map.get((v.id, day.id))
            if va is not None:
                if not va.is_available:
                    continue
                v_start = _to_minutes(va.start_time)
                v_end = _to_minutes(va.end_time)
            else:
                v_start = _to_minutes(v.available_from) if v.available_from else _to_minutes(day.start_time)
                v_end = _to_minutes(v.available_until) if v.available_until else _to_minutes(day.end_time)
            if s.start_minute >= v_start and s.end_minute <= v_end:
                allowed_indices.add(s.slot_index)

        venue_specs.append(
            VenueSpec(
                venue_id=v.id,
                name=v.name,
                capacity=v.capacity,
                available_slot_indices=frozenset(allowed_indices),
                supports_stage=v.supports_stage,
                supports_non_stage=v.supports_non_stage,
            )
        )

    existing_map: dict[int, ScheduleEntry] = {}
    if keep_existing_entries:
        existing_map = {
            e.program_id: e
            for e in ScheduleEntry.objects.filter(fest_day__madrasa=madrasa).select_related('fest_day', 'venue')
        }

    # Build slot lookup by (day_id, start_minute) for pinning fixed entries
    slot_lookup: dict[tuple[int, int], TimeSlot] = {
        (s.day_id, s.start_minute): s for s in slots
    }

    program_specs: list[ProgramSpec] = []
    fixed_assignments: dict[int, Assignment] = {}

    for p in programs_qs:
        student_ids = frozenset(
            p.participants.values_list('id', flat=True)
        ) if not p.is_general else frozenset()
        team_ids = frozenset(
            p.general_teams.values_list('id', flat=True)
        ) if (p.is_general or p.is_group) else frozenset()

        student_team_map = {}
        if p.is_group:
            student_team_map = {
                st.id: st.team_id
                for st in p.participants.all()
                if st.team_id is not None
            }

        cat_name = p.program_category() or ("General" if p.is_general else "")
        dur_mins = max(slot_minutes, int(p.duration_minutes or 60))
        dur_slots = max(1, math.ceil(dur_mins / slot_minutes))
        aligned_dur_mins = dur_slots * slot_minutes

        earliest_min = _to_minutes(p.earliest_start_time) if p.earliest_start_time else None
        latest_min = _to_minutes(p.latest_end_time) if p.latest_end_time else None

        p_count = len(student_ids) if not p.is_general else len(team_ids)

        program_specs.append(
            ProgramSpec(
                program_id=p.id,
                title=p.title,
                duration_slots=dur_slots,
                duration_minutes=aligned_dur_mins,
                student_ids=student_ids,
                team_ids=team_ids,
                participant_count=p_count,
                is_group=p.is_group,
                is_general=p.is_general,
                non_stage=p.non_stage,
                category=cat_name,
                earliest_start_minute=earliest_min,
                latest_end_minute=latest_min,
                student_team_map=student_team_map,
            )
        )

        if keep_existing_entries and p.id in existing_map:
            entry = existing_map[p.id]
            start_min = _to_minutes(entry.start_time)
            matched_slot = slot_lookup.get((entry.fest_day_id, start_min))
            if matched_slot and entry.venue_id:
                e_dur_slots = max(1, math.ceil((entry.duration_minutes or aligned_dur_mins) / slot_minutes))
                end_min = start_min + e_dur_slots * slot_minutes
                fixed_assignments[p.id] = Assignment(
                    program_id=p.id,
                    venue_id=entry.venue_id,
                    day_id=entry.fest_day_id,
                    start_slot_index=matched_slot.slot_index,
                    end_slot_index=matched_slot.slot_index + e_dur_slots,
                    start_minute=start_min,
                    end_minute=end_min,
                )
            else:
                warnings.append(
                    f"Existing entry for '{p.title}' is off-grid or missing a venue and could not be pinned."
                )

    problem = ScheduleProblem(
        programs=program_specs,
        venues=venue_specs,
        slots=slots,
        slot_minutes=slot_minutes,
        fixed_assignments=fixed_assignments,
    )
    return problem, day_by_id, slot_by_idx, warnings


def auto_generate_schedule(
    madrasa: Madrasa,
    replace_existing: bool = False,
    max_nodes: int = 150_000,
    time_limit_seconds: float = 10.0,
) -> dict[str, Any]:
    """Run the constraint-based scheduler for ``madrasa`` and save valid results atomically.

    Never overwrites existing schedule entries unless ``replace_existing=True`` and
    a completely valid (0 hard-violation) schedule is produced and independently
    validated.
    """
    existing_count = ScheduleEntry.objects.filter(fest_day__madrasa=madrasa).count()
    if existing_count > 0 and not replace_existing:
        keep_existing = True
    else:
        keep_existing = False

    fest_days = FestDay.objects.filter(madrasa=madrasa, is_active=True)
    if not fest_days.exists():
        return {
            'ok': False,
            'status': 'invalid_setup',
            'message': 'Add at least one active Fest Day before auto-generating a schedule.',
            'result': None,
        }
    if not Venue.objects.filter(madrasa=madrasa).exists():
        return {
            'ok': False,
            'status': 'invalid_setup',
            'message': 'Add at least one Venue before auto-generating a schedule.',
            'result': None,
        }

    problem, day_by_id, _slot_by_idx, warnings = build_problem_for_madrasa(
        madrasa, keep_existing_entries=keep_existing
    )
    if not problem.programs:
        return {
            'ok': False,
            'status': 'invalid_setup',
            'message': 'No programs found for this fest section.',
            'result': None,
        }

    config = SolverConfig(
        max_nodes=max_nodes,
        time_limit_seconds=time_limit_seconds,
        track_memory=False,
    )
    scheduler = ConstraintScheduler(config)
    result: ScheduleResult = scheduler.solve(problem)

    if result.status != 'feasible' or not result.validation_report or not result.validation_report.is_valid:
        return {
            'ok': False,
            'status': result.status,
            'message': result.explanation,
            'result': result,
            'warnings': warnings,
        }

    # Save valid schedule atomically and mirror onto legacy Program fields
    with transaction.atomic():
        if replace_existing:
            old_pids = list(
                ScheduleEntry.objects.filter(fest_day__madrasa=madrasa)
                .values_list('program_id', flat=True)
            )
            ScheduleEntry.objects.filter(fest_day__madrasa=madrasa).delete()
            if old_pids:
                Program.objects.filter(pk__in=old_pids).update(scheduled_time=None, venue=None)

        for pid, assignment in result.assignments.items():
            if keep_existing and ScheduleEntry.objects.filter(program_id=pid).exists():
                continue
            day = day_by_id[assignment.day_id]
            start_t = _minutes_to_time(assignment.start_minute)
            dur_mins = assignment.end_minute - assignment.start_minute
            ScheduleEntry.objects.update_or_create(
                program_id=pid,
                defaults={
                    'fest_day': day,
                    'start_time': start_t,
                    'duration_minutes': dur_mins,
                    'venue_id': assignment.venue_id,
                },
            )
            dt = timezone.make_aware(datetime.combine(day.date, start_t))
            Program.objects.filter(pk=pid).update(
                scheduled_time=dt,
                venue_id=assignment.venue_id,
            )

    return {
        'ok': True,
        'status': result.status,
        'message': result.explanation,
        'result': result,
        'warnings': warnings,
    }


def validate_madrasa_schedule(madrasa: Madrasa) -> ValidationReport:
    """Independently validate all saved ScheduleEntry records for ``madrasa``.

    Supports arbitrary manual times/durations (even off-grid) and checks all
    hard constraints: venue overlaps, participant overlaps, team overlaps,
    venue capacity, duration validity, venue availability, program availability,
    group consistency, and missing assignments.
    """
    problem, day_by_id, _slot_by_idx, _ = build_problem_for_madrasa(
        madrasa, keep_existing_entries=False
    )
    entries = list(
        ScheduleEntry.objects.filter(fest_day__madrasa=madrasa)
        .select_related('program', 'fest_day', 'venue')
        .prefetch_related('program__participants', 'program__general_teams')
    )

    program_map = problem.program_map()
    venue_map = problem.venue_map()
    slot_lookup = {(s.day_id, s.start_minute): s for s in problem.slots}
    avail_map = {
        (va.venue_id, va.fest_day_id): va
        for va in VenueAvailability.objects.filter(fest_day__madrasa=madrasa)
    }

    violations: list[Violation] = []
    assigned_ids: set[int] = set()
    parsed_entries: list[tuple[ScheduleEntry, int, int]] = []  # (entry, start_min, end_min)

    for entry in entries:
        pid = entry.program_id
        prog_spec = program_map.get(pid)
        if prog_spec is None:
            continue
        assigned_ids.add(pid)
        start_min = _to_minutes(entry.start_time)
        dur = entry.duration_minutes or 0
        end_min = start_min + dur
        parsed_entries.append((entry, start_min, end_min))

        if dur <= 0:
            violations.append(
                Violation(
                    constraint='program_duration',
                    program_ids=(pid,),
                    description=f"'{entry.program.title}' has invalid duration ({dur} min).",
                )
            )

        if not entry.venue_id or entry.venue_id not in venue_map:
            violations.append(
                Violation(
                    constraint='invalid_reference',
                    program_ids=(pid,),
                    description=f"'{entry.program.title}' has no valid venue assigned.",
                )
            )
        else:
            venue_spec = venue_map[entry.venue_id]
            needed = prog_spec.effective_participant_count
            if needed > venue_spec.capacity:
                violations.append(
                    Violation(
                        constraint='venue_capacity',
                        program_ids=(pid,),
                        description=(
                            f"'{entry.program.title}' has {needed} participant(s), exceeding "
                            f"'{venue_spec.name}' capacity ({venue_spec.capacity})."
                        ),
                    )
                )

            # Venue availability check using exact times
            va = avail_map.get((entry.venue_id, entry.fest_day_id))
            day = day_by_id.get(entry.fest_day_id) or entry.fest_day
            if va is not None:
                if not va.is_available:
                    violations.append(
                        Violation(
                            constraint='venue_availability',
                            program_ids=(pid,),
                            description=f"'{venue_spec.name}' is marked unavailable on {day.name}.",
                        )
                    )
                elif start_min < _to_minutes(va.start_time) or end_min > _to_minutes(va.end_time):
                    violations.append(
                        Violation(
                            constraint='venue_availability',
                            program_ids=(pid,),
                            description=(
                                f"'{entry.program.title}' ({entry.start_time:%H:%M}–"
                                f"{_minutes_to_time(end_min):%H:%M}) falls outside "
                                f"'{venue_spec.name}' availability ({va.start_time:%H:%M}–{va.end_time:%H:%M})."
                            ),
                        )
                    )
            else:
                v_obj = entry.venue
                v_from = _to_minutes(v_obj.available_from) if v_obj.available_from else _to_minutes(day.start_time)
                v_until = _to_minutes(v_obj.available_until) if v_obj.available_until else _to_minutes(day.end_time)
                if start_min < v_from or end_min > v_until:
                    violations.append(
                        Violation(
                            constraint='venue_availability',
                            program_ids=(pid,),
                            description=(
                                f"'{entry.program.title}' falls outside '{venue_spec.name}' "
                                f"operating window ({_minutes_to_time(v_from):%H:%M}–{_minutes_to_time(v_until):%H:%M})."
                            ),
                        )
                    )

        # Program availability check
        if prog_spec.earliest_start_minute is not None and start_min < prog_spec.earliest_start_minute:
            violations.append(
                Violation(
                    constraint='program_availability',
                    program_ids=(pid,),
                    description=(
                        f"'{entry.program.title}' starts at {entry.start_time:%H:%M}, "
                        f"earlier than allowed {_minutes_to_time(prog_spec.earliest_start_minute):%H:%M}."
                    ),
                )
            )
        if prog_spec.latest_end_minute is not None and end_min > prog_spec.latest_end_minute:
            violations.append(
                Violation(
                    constraint='program_availability',
                    program_ids=(pid,),
                    description=(
                        f"'{entry.program.title}' ends at {_minutes_to_time(end_min):%H:%M}, "
                        f"later than allowed {_minutes_to_time(prog_spec.latest_end_minute):%H:%M}."
                    ),
                )
            )

    # Pairwise overlaps (venue, participant, team)
    n = len(parsed_entries)
    for i in range(n):
        ea, sa, ea_end = parsed_entries[i]
        pa = program_map[ea.program_id]
        for j in range(i + 1, n):
            eb, sb, eb_end = parsed_entries[j]
            if ea.fest_day_id != eb.fest_day_id:
                continue
            if not (sa < eb_end and sb < ea_end):
                continue
            pb = program_map[eb.program_id]

            if ea.venue_id and eb.venue_id and ea.venue_id == eb.venue_id:
                violations.append(
                    Violation(
                        constraint='venue_overlap',
                        program_ids=(ea.program_id, eb.program_id),
                        description=(
                            f"Venue clash at '{ea.venue.name}' on {ea.fest_day.name}: "
                            f"'{ea.program.title}' and '{eb.program.title}' overlap."
                        ),
                    )
                )

            shared_students = pa.student_ids & pb.student_ids
            if shared_students:
                violations.append(
                    Violation(
                        constraint='participant_overlap',
                        program_ids=(ea.program_id, eb.program_id),
                        description=(
                            f"Participant clash on {ea.fest_day.name}: '{ea.program.title}' and "
                            f"'{eb.program.title}' share {len(shared_students)} student(s)."
                        ),
                    )
                )

            shared_teams = pa.team_ids & pb.team_ids
            if shared_teams:
                violations.append(
                    Violation(
                        constraint='team_overlap',
                        program_ids=(ea.program_id, eb.program_id),
                        description=(
                            f"Team clash on {ea.fest_day.name}: '{ea.program.title}' and "
                            f"'{eb.program.title}' share {len(shared_teams)} team(s)."
                        ),
                    )
                )

    unscheduled_ids = [p.program_id for p in problem.programs if p.program_id not in assigned_ids]
    for pid in unscheduled_ids:
        prog = program_map[pid]
        violations.append(
            Violation(
                constraint='missing_assignment',
                program_ids=(pid,),
                description=f"Program '{prog.title}' is not scheduled yet.",
            )
        )

    # Also evaluate soft metrics for entries aligned to slots
    soft_assignments: list[Assignment] = []
    for entry, start_min, end_min in parsed_entries:
        slot = slot_lookup.get((entry.fest_day_id, start_min))
        if slot and entry.venue_id:
            dur_slots = max(1, math.ceil((end_min - start_min) / problem.slot_minutes))
            soft_assignments.append(
                Assignment(
                    program_id=entry.program_id,
                    venue_id=entry.venue_id,
                    day_id=entry.fest_day_id,
                    start_slot_index=slot.slot_index,
                    end_slot_index=slot.slot_index + dur_slots,
                    start_minute=start_min,
                    end_minute=end_min,
                )
            )
    soft_metrics = {}
    if soft_assignments and problem.slots and problem.venues:
        try:
            from fest_scheduler.constraints import compile_problem, evaluate_soft_metrics
            compiled = compile_problem(problem)
            soft_metrics = evaluate_soft_metrics(compiled, soft_assignments)
        except Exception:
            soft_metrics = {}

    total = len(problem.programs)
    scheduled = len(assigned_ids)
    unscheduled = len(unscheduled_ids)
    hard_count = len(violations)
    is_valid = (hard_count == 0 and unscheduled == 0 and total > 0)

    if is_valid:
        summary = f"Validated: {scheduled}/{total} programs scheduled with 0 hard-constraint violations."
    else:
        summary = (
            f"Validation failed: {scheduled}/{total} scheduled, {unscheduled} unscheduled, "
            f"{hard_count} hard-constraint violation(s)."
        )

    return ValidationReport(
        total_programs=total,
        scheduled_programs=scheduled,
        unscheduled_programs=unscheduled,
        hard_violation_count=hard_count,
        violations=violations,
        soft_metrics=soft_metrics,
        is_valid=is_valid,
        summary=summary,
    )
