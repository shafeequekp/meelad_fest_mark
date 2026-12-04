"""Thin Django adapter translating ORM models <-> standalone festival_scheduler engine.

All constraint solving, propagation, validation, and minimal-conflict explanation
logic lives strictly inside the Django-free ``festival_scheduler`` package.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from applications.accounts.models import Madrasa
from applications.program.models import Program, Venue, program_section_q
import festival_scheduler as fs

from .models import FestDay, ScheduleEntry, ScheduleRunReport, VenueAvailability, VenueTransition


@dataclass(frozen=True)
class Violation:
    """UI/API-friendly wrapper over ``festival_scheduler.ValidationErrorItem``."""

    constraint: str
    program_ids: tuple[int, ...]
    description: str
    severity: str = "hard"


@dataclass
class ValidationReport:
    """Validation summary consumed by Django templates and /schedule/validate/?format=json."""

    total_programs: int
    scheduled_programs: int
    unscheduled_programs: int
    hard_violation_count: int
    violations: list[Violation] = field(default_factory=list)
    soft_metrics: dict[str, Any] = field(default_factory=dict)
    is_valid: bool = False
    summary: str = ""


def program_units(program):
    """Return participant unit tuples (kind, pk, label) for fast UI pairwise display checks."""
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


def check_schedule_conflicts(
    program,
    fest_day,
    start_time,
    duration_minutes,
    venue=None,
    exclude_pk=None,
):
    """Return conflict dicts for a proposed slot on ``fest_day`` (overlap, changeover, travel, capacity, windows)."""
    conflicts = []
    candidate_units = program_units(program)
    cand_s = _to_minutes(start_time)
    cand_e = cand_s + int(duration_minutes or 0)

    travel_map = {}
    if program.madrasa_id:
        for vt in VenueTransition.objects.filter(madrasa_id=program.madrasa_id):
            travel_map[(vt.from_venue_id, vt.to_venue_id)] = int(vt.travel_minutes or 0)

    qs = (
        fest_day.schedule_entries
        .exclude(pk=exclude_pk)
        .exclude(program=program)
        .select_related('program', 'venue')
        .prefetch_related('program__participants', 'program__general_teams')
    )

    for entry in qs:
        ent_s = _to_minutes(entry.start_time)
        ent_e = ent_s + int(entry.duration_minutes or 0)
        direct_overlap = cand_s < ent_e and ent_s < cand_e

        # 1) Participant / team overlap OR inter-venue travel violation
        shared_units = candidate_units & program_units(entry.program)
        if shared_units:
            if direct_overlap:
                conflicts.append({
                    'kind': 'participant',
                    'entry': entry,
                    'shared': sorted(
                        {label for _, _, label in shared_units},
                        key=lambda s: s.lower(),
                    ),
                })
            elif venue and entry.venue_id and venue.id != entry.venue_id:
                t_e_to_c = travel_map.get((entry.venue_id, venue.id), 0)
                t_c_to_e = travel_map.get((venue.id, entry.venue_id), 0)
                if not (ent_e + t_e_to_c <= cand_s or cand_e + t_c_to_e <= ent_s):
                    conflicts.append({
                        'kind': 'travel',
                        'entry': entry,
                        'shared': sorted({label for _, _, label in shared_units}, key=lambda s: s.lower()),
                        'detail': (
                            f"Participant travel time violated between '{entry.venue.name}' and '{venue.name}' "
                            f"({t_e_to_c}/{t_c_to_e} min required)."
                        ),
                    })

        # 2) Same-venue overlap OR changeover buffer violation
        if venue and entry.venue_id and venue.id == entry.venue_id:
            co = int(venue.changeover_minutes or 0)
            if direct_overlap:
                conflicts.append({
                    'kind': 'venue',
                    'entry': entry,
                })
            elif co > 0 and not (ent_e + co <= cand_s or cand_e + co <= ent_s):
                conflicts.append({
                    'kind': 'changeover',
                    'entry': entry,
                    'detail': (
                        f"Venue changeover buffer at '{venue.name}' requires {co} min "
                        f"between '{entry.program.title}' and '{program.title}'."
                    ),
                })

    # 3) Venue capacity & availability checks
    if venue is not None:
        needed = (
            program.participants.count()
            if not program.is_general
            else program.general_teams.count()
        )
        if needed > venue.capacity:
            conflicts.append({
                'kind': 'capacity',
                'entry': None,
                'detail': f"'{venue.name}' capacity is {venue.capacity}, but '{program.title}' has {needed} participant(s).",
            })

        va = VenueAvailability.objects.filter(venue=venue, fest_day=fest_day).first()
        end_t = (datetime.combine(fest_day.date, start_time) + timedelta(minutes=duration_minutes or 0)).time()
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
    end_t = (datetime.combine(fest_day.date, start_time) + timedelta(minutes=duration_minutes or 0)).time()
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
    """Build conflict report for an already-scheduled day (overlap, changeover, and travel)."""
    conflicts = []
    entry_map = {e.pk: [] for e in entries}
    seen = set()

    madrasa_id = entries[0].fest_day.madrasa_id if entries else None
    travel_map = {}
    if madrasa_id:
        for vt in VenueTransition.objects.filter(madrasa_id=madrasa_id):
            travel_map[(vt.from_venue_id, vt.to_venue_id)] = int(vt.travel_minutes or 0)

    for a in entries:
        for b in entries:
            if a.pk >= b.pk:
                continue
            sa, ea = _to_minutes(a.start_time), _to_minutes(a.start_time) + int(a.duration_minutes or 0)
            sb, eb = _to_minutes(b.start_time), _to_minutes(b.start_time) + int(b.duration_minutes or 0)
            overlaps = sa < eb and sb < ea

            if a.venue_id and b.venue_id and a.venue_id == b.venue_id:
                co = int(a.venue.changeover_minutes or 0)
                if overlaps or (co > 0 and not (ea + co <= sb or eb + co <= sa)):
                    key = ('venue', a.pk, b.pk)
                    if key not in seen:
                        seen.add(key)
                        c = {'kind': 'venue', 'a': a, 'b': b}
                        conflicts.append(c)
                        entry_map[a.pk].append(c)
                        entry_map[b.pk].append(c)

            shared = program_units(a.program) & program_units(b.program)
            if shared:
                t_ab = (
                    travel_map.get((a.venue_id, b.venue_id), 0)
                    if a.venue_id and b.venue_id and a.venue_id != b.venue_id
                    else 0
                )
                t_ba = (
                    travel_map.get((b.venue_id, a.venue_id), 0)
                    if a.venue_id and b.venue_id and a.venue_id != b.venue_id
                    else 0
                )
                if overlaps or not (ea + t_ab <= sb or eb + t_ba <= sa):
                    key = ('participant', a.pk, b.pk)
                    if key not in seen:
                        seen.add(key)
                        c = {
                            'kind': 'participant',
                            'a': a,
                            'b': b,
                            'shared': sorted(
                                {label for _, _, label in shared},
                                key=lambda s: s.lower(),
                            ),
                        }
                        conflicts.append(c)
                        entry_map[a.pk].append(c)
                        entry_map[b.pk].append(c)

    return conflicts, entry_map


# ---------------------------------------------------------------------------
# Adapter translating Django ORM <-> festival_scheduler
# ---------------------------------------------------------------------------

def _madrasa_section(madrasa: Madrasa) -> str:
    return (madrasa.fest_type or Madrasa.FEST_TYPE_BOTH) if madrasa else Madrasa.FEST_TYPE_BOTH


def build_problem_for_madrasa(
    madrasa: Madrasa,
    keep_existing_entries: bool = False,
) -> tuple[fs.SchedulingProblem, list[FestDay], dict[int, FestDay], dict[int, Program], list[str]]:
    """Translate Django ORM models for ``madrasa`` into standalone ``festival_scheduler.SchedulingProblem``."""
    fest_days = list(FestDay.objects.filter(madrasa=madrasa, is_active=True).order_by('date', 'id'))
    day_idx_by_id = {d.id: i for i, d in enumerate(fest_days)}
    day_by_idx = {i: d for i, d in enumerate(fest_days)}

    venues_qs = list(Venue.objects.filter(madrasa=madrasa).order_by('name', 'id'))
    section = _madrasa_section(madrasa)
    programs_qs = list(
        Program.objects.filter(program_section_q(madrasa, section))
        .distinct()
        .prefetch_related('participants', 'general_teams')
        .order_by('title', 'id')
    )
    prog_by_id = {p.id: p for p in programs_qs}

    avail_map: dict[tuple[int, int], VenueAvailability] = {
        (va.venue_id, va.fest_day_id): va
        for va in VenueAvailability.objects.filter(fest_day__in=fest_days, venue__in=venues_qs)
    }

    horizon_end = max(1440, len(fest_days) * 1440)
    festival = fs.Festival(
        name=madrasa.meelad_fest_name or madrasa.name or 'Meelad Fest',
        horizon_start=0,
        horizon_end=horizon_end,
        default_changeover_minutes=0,
        default_travel_minutes=0,
    )

    fs_venues: list[fs.Venue] = []
    for v in venues_qs:
        windows: list[fs.AvailabilityWindow] = []
        for idx, day in enumerate(fest_days):
            offset = idx * 1440
            day_s = _to_minutes(day.start_time or time(9, 0))
            day_e = _to_minutes(day.end_time or time(17, 0))
            va = avail_map.get((v.id, day.id))
            if va is not None:
                if not va.is_available:
                    continue
                vs = max(day_s, _to_minutes(va.start_time))
                ve = min(day_e, _to_minutes(va.end_time))
            else:
                vs = max(day_s, _to_minutes(v.available_from)) if v.available_from else day_s
                ve = min(day_e, _to_minutes(v.available_until)) if v.available_until else day_e
            if ve > vs:
                windows.append(fs.AvailabilityWindow(offset + vs, offset + ve))

        fs_venues.append(
            fs.Venue(
                id=str(v.id),
                name=v.name,
                capacity=int(v.capacity or 1),
                availability=tuple(windows),
                changeover_minutes=int(v.changeover_minutes or 0),
                supports_stage=v.supports_stage,
                supports_non_stage=v.supports_non_stage,
            )
        )

    transitions: list[fs.VenueTransition] = [
        fs.VenueTransition(
            from_venue_id=str(vt.from_venue_id),
            to_venue_id=str(vt.to_venue_id),
            travel_minutes=int(vt.travel_minutes or 0),
        )
        for vt in VenueTransition.objects.filter(madrasa=madrasa)
    ]

    existing_map: dict[int, ScheduleEntry] = {}
    if keep_existing_entries:
        existing_map = {
            e.program_id: e
            for e in ScheduleEntry.objects.filter(fest_day__madrasa=madrasa).select_related('fest_day', 'venue')
        }

    warnings: list[str] = []
    fs_participants: dict[str, fs.Participant] = {}
    fs_teams: dict[str, fs.Team] = {}
    fs_programs: list[fs.Program] = []

    for p in programs_qs:
        student_ids: set[str] = set()
        if not p.is_general:
            for st in p.participants.all():
                sid = str(st.id)
                student_ids.add(sid)
                if sid not in fs_participants:
                    fs_participants[sid] = fs.Participant(
                        id=sid,
                        name=st.full_name,
                        team_id=str(st.team_id) if st.team_id else None,
                    )

        team_ids: set[str] = set()
        if p.is_general or p.is_group:
            for tm in p.general_teams.all():
                tid = str(tm.id)
                team_ids.add(tid)
                if tid not in fs_teams:
                    fs_teams[tid] = fs.Team(id=tid, name=tm.name)

        needed_cap = len(student_ids) if not p.is_general else len(team_ids)
        dur = max(1, int(p.duration_minutes or 60))

        # Per-day availability windows respecting program earliest/latest bounds
        prog_windows: list[fs.AvailabilityWindow] = []
        eligible_venues = None

        if keep_existing_entries and p.id in existing_map:
            entry = existing_map[p.id]
            d_idx = day_idx_by_id.get(entry.fest_day_id)
            if d_idx is not None and entry.venue_id:
                s_min = d_idx * 1440 + _to_minutes(entry.start_time)
                e_dur = max(1, int(entry.duration_minutes or dur))
                dur = e_dur
                prog_windows = [fs.AvailabilityWindow(s_min, s_min + e_dur)]
                eligible_venues = frozenset({str(entry.venue_id)})
            else:
                warnings.append(
                    f"Existing entry for '{p.title}' lacks an active Fest Day or Venue and could not be pinned."
                )

        if not prog_windows:
            es_daily = _to_minutes(p.earliest_start_time) if p.earliest_start_time else 0
            lf_daily = _to_minutes(p.latest_end_time) if p.latest_end_time else 1440
            for idx, day in enumerate(fest_days):
                offset = idx * 1440
                ds = max(_to_minutes(day.start_time or time(9, 0)), es_daily)
                de = min(_to_minutes(day.end_time or time(17, 0)), lf_daily)
                if de > ds:
                    prog_windows.append(fs.AvailabilityWindow(offset + ds, offset + de))

        fs_programs.append(
            fs.Program(
                id=str(p.id),
                name=p.title,
                duration=dur,
                eligible_venue_ids=eligible_venues,
                participant_ids=frozenset(student_ids),
                team_ids=frozenset(team_ids),
                required_capacity=needed_cap,
                program_type='general' if p.is_general else ('group' if p.is_group else 'individual'),
                non_stage=p.non_stage,
                availability=tuple(prog_windows),
            )
        )

    problem = fs.SchedulingProblem(
        festival=festival,
        programs=fs_programs,
        venues=fs_venues,
        participants=fs_participants,
        teams=fs_teams,
        transitions=transitions,
    )
    return problem, fest_days, day_by_idx, prog_by_id, warnings


def _save_run_report(
    madrasa: Madrasa,
    solver_result: fs.SolverResult,
    validation_summary: str,
    is_validated: bool,
    extra_warnings: list[str] | None = None,
) -> None:
    stats = solver_result.statistics
    stats_payload = {
        'elapsed_seconds': round(stats.elapsed_seconds, 4),
        'nodes_explored': stats.nodes_explored,
        'backtracks': stats.backtracks,
        'pruned_candidates': stats.pruned_candidates,
        'propagation_operations': stats.propagation_operations,
        'max_depth': stats.max_depth,
        'total_candidates': stats.total_candidates,
        'peak_memory_kb': round(stats.peak_memory_kb, 1),
    }
    exp = solver_result.explanation
    exp_payload = {}
    if exp is not None:
        exp_payload = {
            'conflicting_program_ids': exp.conflicting_program_ids,
            'involved_participants': exp.involved_participants,
            'involved_teams': exp.involved_teams,
            'involved_venues': exp.involved_venues,
            'constraint_summary': exp.constraint_summary,
            'human_readable': exp.human_readable,
            'reduced_problem_program_count': exp.reduced_problem_program_count,
            'reduced_subproblem_infeasible': exp.reduced_subproblem_infeasible,
            'minimality_verified': exp.minimality_verified,
            'minimality_check_details': exp.minimality_check_details,
            'explanation_budget_exhausted': exp.explanation_budget_exhausted,
        }
    all_warnings = list(extra_warnings or []) + list(solver_result.warnings)
    ScheduleRunReport.objects.update_or_create(
        madrasa=madrasa,
        defaults={
            'status': solver_result.status.value,
            'message': solver_result.message,
            'is_validated': is_validated,
            'validation_summary': validation_summary,
            'stats_json': stats_payload,
            'explanation_json': exp_payload,
            'warnings_json': all_warnings,
        },
    )


def auto_generate_schedule(
    madrasa: Madrasa,
    replace_existing: bool = False,
    max_nodes: int = 150_000,
    time_limit_seconds: float = 10.0,
    time_step_minutes: int = 1,
) -> dict[str, Any]:
    """Run ``festival_scheduler.FestivalSolver`` and persist valid schedules atomically."""
    existing_count = ScheduleEntry.objects.filter(fest_day__madrasa=madrasa).count()
    keep_existing = existing_count > 0 and not replace_existing

    fest_days_qs = FestDay.objects.filter(madrasa=madrasa, is_active=True)
    if not fest_days_qs.exists():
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

    problem, fest_days, day_by_idx, _prog_by_id, warnings = build_problem_for_madrasa(
        madrasa, keep_existing_entries=keep_existing
    )
    if not problem.programs:
        return {
            'ok': False,
            'status': 'invalid_setup',
            'message': 'No programs found for this fest section.',
            'result': None,
        }

    config = fs.SolverConfig(
        max_nodes=max_nodes,
        max_time_seconds=time_limit_seconds,
        time_step_minutes=max(1, int(time_step_minutes)),
        extract_minimal_explanation=True,
        explanation_time_seconds=min(5.0, max(1.0, float(time_limit_seconds))),
        track_memory=False,
    )
    result = fs.FestivalSolver.solve(problem, config)

    if result.status != fs.SolverStatus.FEASIBLE or not result.schedule or not (result.validation and result.validation.is_valid):
        _save_run_report(
            madrasa=madrasa,
            solver_result=result,
            validation_summary=result.validation.summary if result.validation else '',
            is_validated=False,
            extra_warnings=warnings,
        )
        return {
            'ok': False,
            'status': result.status.value,
            'message': result.message,
            'result': result,
            'warnings': warnings,
        }

    # Atomically save validated assignments back to Django ORM
    with transaction.atomic():
        if replace_existing:
            old_pids = list(
                ScheduleEntry.objects.filter(fest_day__madrasa=madrasa)
                .values_list('program_id', flat=True)
            )
            ScheduleEntry.objects.filter(fest_day__madrasa=madrasa).delete()
            if old_pids:
                Program.objects.filter(pk__in=old_pids).update(scheduled_time=None, venue=None)

        for pid_str, assignment in result.schedule.assignments.items():
            pid = int(pid_str)
            if keep_existing and ScheduleEntry.objects.filter(program_id=pid).exists():
                continue
            d_idx = assignment.start_time // 1440
            local_start = assignment.start_time % 1440
            day = day_by_idx[d_idx]
            start_t = _minutes_to_time(local_start)
            dur_mins = assignment.duration
            venue_id = int(assignment.venue_id)

            ScheduleEntry.objects.update_or_create(
                program_id=pid,
                defaults={
                    'fest_day': day,
                    'start_time': start_t,
                    'duration_minutes': dur_mins,
                    'venue_id': venue_id,
                },
            )
            dt = timezone.make_aware(datetime.combine(day.date, start_t))
            Program.objects.filter(pk=pid).update(scheduled_time=dt, venue_id=venue_id)

    _save_run_report(
        madrasa=madrasa,
        solver_result=result,
        validation_summary=result.validation.summary,
        is_validated=True,
        extra_warnings=warnings,
    )
    return {
        'ok': True,
        'status': result.status.value,
        'message': result.message,
        'result': result,
        'warnings': warnings,
    }


def _map_constraint_name(err: fs.ValidationErrorItem) -> str:
    """Map core validator error codes cleanly onto dashboard/API categories."""
    if err.constraint == 'venue_eligibility_and_capacity':
        return 'venue_capacity' if 'capacity' in err.description.lower() else 'venue_eligibility'
    if err.constraint == 'venue_overlap_changeover_and_setup':
        return 'venue_overlap'
    if err.constraint == 'participant_overlap_and_travel_time':
        return 'participant_overlap'
    if err.constraint == 'team_overlap':
        return 'team_overlap'
    if err.constraint == 'availability_windows_and_duration':
        desc = err.description.lower()
        if 'venue' in desc or 'horizon' in desc:
            return 'venue_availability'
        return 'program_availability'
    if err.constraint == 'completeness_and_unknown_programs':
        return 'missing_assignment'
    return err.constraint


def validate_madrasa_schedule(madrasa: Madrasa) -> ValidationReport:
    """Independently validate saved ``ScheduleEntry`` records via ``festival_scheduler.ScheduleValidator``."""
    problem, _fest_days, day_by_idx, _prog_by_id, _ = build_problem_for_madrasa(
        madrasa, keep_existing_entries=False
    )
    day_idx_by_id = {d.id: i for i, d in day_by_idx.items()}

    entries = list(
        ScheduleEntry.objects.filter(fest_day__madrasa=madrasa)
        .select_related('program', 'fest_day', 'venue')
        .prefetch_related('program__participants', 'program__general_teams')
    )

    assignments: dict[str, fs.ScheduledProgram] = {}
    extra_violations: list[Violation] = []
    scheduled_ids: set[int] = set()

    for entry in entries:
        pid = entry.program_id
        d_idx = day_idx_by_id.get(entry.fest_day_id)
        if d_idx is None:
            extra_violations.append(
                Violation(
                    constraint='inactive_fest_day',
                    program_ids=(pid,),
                    description=f"'{entry.program.title}' is scheduled on inactive Fest Day '{entry.fest_day.name}'.",
                )
            )
            continue
        if not entry.venue_id:
            extra_violations.append(
                Violation(
                    constraint='missing_venue',
                    program_ids=(pid,),
                    description=f"'{entry.program.title}' has no venue assigned.",
                )
            )
            continue

        scheduled_ids.add(pid)
        s_min = d_idx * 1440 + _to_minutes(entry.start_time)
        dur = int(entry.duration_minutes or 0)
        if dur <= 0:
            extra_violations.append(
                Violation(
                    constraint='program_duration',
                    program_ids=(pid,),
                    description=f"'{entry.program.title}' has invalid duration ({dur} min).",
                )
            )
            continue
        assignments[str(pid)] = fs.ScheduledProgram(
            program_id=str(pid),
            venue_id=str(entry.venue_id),
            start_time=s_min,
            end_time=s_min + dur,
        )

    # IMPORTANT: Also honor manual entry duration instead of template duration during validation
    adjusted_programs = []
    entry_dur_by_pid = {str(e.program_id): int(e.duration_minutes or 0) for e in entries if e.duration_minutes and e.duration_minutes > 0}
    for p in problem.programs:
        if p.id in entry_dur_by_pid and p.duration != entry_dur_by_pid[p.id]:
            from dataclasses import replace
            adjusted_programs.append(replace(p, duration=entry_dur_by_pid[p.id]))
        else:
            adjusted_programs.append(p)
    val_problem = fs.SchedulingProblem(
        festival=problem.festival,
        programs=adjusted_programs,
        venues=problem.venues,
        participants=problem.participants,
        teams=problem.teams,
        transitions=problem.transitions,
    )

    val_res = fs.ScheduleValidator.validate(val_problem, fs.Schedule(assignments=assignments))
    violations = list(extra_violations)
    for item in val_res.errors:
        mapped_pids = tuple(int(pid) for pid in item.program_ids if str(pid).isdigit())
        violations.append(
            Violation(
                constraint=_map_constraint_name(item),
                program_ids=mapped_pids,
                description=item.description,
            )
        )

    total = len(problem.programs)
    scheduled = len(scheduled_ids)
    unscheduled = max(0, total - scheduled)
    hard_count = len(violations)
    is_valid = (hard_count == 0 and total > 0 and unscheduled == 0)

    # Soft diagnostics
    soft_metrics = _compute_soft_metrics(entries)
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


def _compute_soft_metrics(entries: list[ScheduleEntry]) -> dict[str, Any]:
    """Compute lightweight gap & venue-balance metrics from scheduled entries."""
    venue_counts: dict[int, int] = {}
    student_events: dict[int, list[tuple[int, int]]] = {}
    team_venues: dict[int, set[int]] = {}

    for e in entries:
        if e.venue_id:
            venue_counts[e.venue_id] = venue_counts.get(e.venue_id, 0) + 1
        s = _to_minutes(e.start_time)
        en = s + int(e.duration_minutes or 0)
        for st in e.program.participants.all():
            student_events.setdefault(st.id, []).append((s, en))
        for tm in e.program.general_teams.all():
            if e.venue_id:
                team_venues.setdefault(tm.id, set()).add(e.venue_id)

    gaps = []
    for evs in student_events.values():
        evs.sort()
        for k in range(len(evs) - 1):
            gap = evs[k + 1][0] - evs[k][1]
            if gap >= 0:
                gaps.append(gap)

    imbalance = (max(venue_counts.values()) - min(venue_counts.values())) if len(venue_counts) > 1 else 0
    switches = sum(max(0, len(vs) - 1) for vs in team_venues.values())
    return {
        'participant_gap_minutes': min(gaps) if gaps else 0,
        'team_venue_switches': switches,
        'venue_utilization_imbalance': imbalance,
    }
