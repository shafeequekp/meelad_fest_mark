"""Views for the fest program-scheduling board, auto-scheduler, timetable, and validator."""

import json
import math
from datetime import datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from applications.accounts.models import Madrasa
from applications.program.models import Program, Student, Venue, program_section_q
from .models import FestDay, ScheduleEntry, ScheduleRunReport, VenueAvailability, VenueTransition
from .services import (
    auto_generate_schedule,
    check_schedule_conflicts,
    compute_day_conflicts,
    validate_madrasa_schedule,
)


def _fest_section(madrasa):
    """Active fest section mode ('both'/'boys'/'girls') for a madrasa."""
    if madrasa is None:
        return Madrasa.FEST_TYPE_BOTH
    return madrasa.fest_type or Madrasa.FEST_TYPE_BOTH


def _madrasa_for(request):
    """Return the logged-in user's madrasa or None (and flash an error)."""
    madrasa = getattr(request.user, 'madrasa', None)
    if madrasa is None:
        messages.error(request, "You need a Madrasa profile to use scheduling.")
    return madrasa


def _resync_program(entry):
    """Mirror the resolved datetime/venue back onto ``Program`` so legacy views stay consistent."""
    dt = timezone.make_aware(
        datetime.combine(entry.fest_day.date, entry.start_time)
    )
    Program.objects.filter(pk=entry.program_id).update(
        scheduled_time=dt,
        venue=entry.venue_id,
    )


def _clear_program(program_id):
    Program.objects.filter(pk=program_id).update(scheduled_time=None, venue=None)


def _fmt_ampm(value):
    time_str = value.strftime('%I:%M %p') if value else ''
    return time_str.lstrip('0') if time_str else ''


def _entry_period(entry):
    """(start_label, end_label) for a schedule entry."""
    start = _fmt_ampm(entry.start_time)
    end_dt = datetime.combine(entry.fest_day.date, entry.start_time) + timedelta(
        minutes=entry.duration_minutes or 0
    )
    end = _fmt_ampm(end_dt.time())
    return start, end


def _parse_time_str(raw, default=None):
    raw = (raw or '').strip()
    if not raw:
        return default
    for fmt in ('%H:%M', '%H:%M:%S'):
        try:
            return datetime.strptime(raw, fmt).time()
        except ValueError:
            continue
    return default


def _conflict_display(c):
    a_start, a_end = _entry_period(c['a'])
    b_start, b_end = _entry_period(c['b'])
    return {
        'kind': c['kind'],
        'a_program': c['a'].program.title,
        'b_program': c['b'].program.title,
        'a_period': f'{a_start} – {a_end}',
        'b_period': f'{b_start} – {b_end}',
        'shared': c.get('shared', []),
        'venue': c['a'].venue.name if c['a'].venue_id else '',
    }


def _pool_by_category(madrasa, pool_programs):
    """Group the program pool by category, stage before non-stage inside each."""
    buckets = {}
    for program in pool_programs:
        category = next(
            (c for c in program.category_set.all() if c.madrasa_id == madrasa.id),
            None,
        ) or next(
            (c for c in program.girls_categories.all() if c.madrasa_id == madrasa.id),
            None,
        )
        if category is not None:
            key = f'cat-{category.pk}'
            name = category.name
            order = (0, category.name.lower(), category.pk)
        else:
            key, name, order = 'general', 'General (Team-wise)', (1, '', 0)
        bucket = buckets.setdefault(key, {
            'key': key, 'name': name, 'order': order, 'stage': [], 'non_stage': [],
        })
        (bucket['non_stage'] if program.non_stage else bucket['stage']).append(program)
    groups = sorted(buckets.values(), key=lambda b: b['order'])
    for bucket in groups:
        bucket['total'] = len(bucket['stage']) + len(bucket['non_stage'])
    return groups


def _to_minutes(t):
    return t.hour * 60 + t.minute


def _build_day_timetable(day, entries, venues_for_grid, entry_map, avail_map, filter_time_slot=None):
    """Build vertical-time-slot x horizontal-venue timetable matrix for one FestDay."""
    step = max(15, day.slot_minutes or 30)
    day_start_min = _to_minutes(day.start_time or time(9, 0))
    day_end_min = _to_minutes(day.end_time or time(17, 0))

    slots = []
    cur = day_start_min
    while cur + step <= day_end_min:
        s_t = time(cur // 60, cur % 60)
        e_min = cur + step
        e_t = time(e_min // 60, e_min % 60)
        hhmm = f'{s_t:%H:%M}'
        if filter_time_slot and hhmm != filter_time_slot:
            # Keep track if an entry spans across filter_time_slot? Filter rows cleanly.
            pass
        slots.append({
            'start_min': cur,
            'end_min': e_min,
            'hhmm': hhmm,
            'label': f'{_fmt_ampm(s_t)} – {_fmt_ampm(e_t)}',
            'start_label': _fmt_ampm(s_t),
        })
        cur += step

    if filter_time_slot:
        f_time = _parse_time_str(filter_time_slot)
        if f_time:
            f_min = _to_minutes(f_time)
            slots = [s for s in slots if s['start_min'] <= f_min < s['end_min']]

    # Map entries onto (venue_id, start_slot_min)
    placed = {}  # (venue_id, slot_start_min) -> [entry_meta]
    continuations = set()  # (venue_id, slot_start_min)
    unassigned_venue_entries = []

    slot_starts = [s['start_min'] for s in slots]

    for entry in entries:
        if not entry.venue_id:
            unassigned_venue_entries.append({
                'entry': entry,
                'conflict_count': len(entry_map.get(entry.pk, [])),
                'participant_count': entry.program.participants.count(),
                'team_names': [t.name for t in entry.program.general_teams.all()],
            })
            continue
        if not any(v.id == entry.venue_id for v in venues_for_grid):
            continue

        e_start = _to_minutes(entry.start_time)
        e_dur = max(step, entry.duration_minutes or 60)
        span_slots = max(1, math.ceil(e_dur / step))

        # Find the grid slot containing or closest to e_start
        target_slot_min = None
        for sm in slot_starts:
            if sm <= e_start < sm + step:
                target_slot_min = sm
                break
        if target_slot_min is None and not filter_time_slot and slot_starts:
            target_slot_min = min(slot_starts, key=lambda sm: abs(sm - e_start))

        if target_slot_min is None:
            continue

        # Mark continuation slots if no conflict already occupies them
        if (entry.venue_id, target_slot_min) not in placed and not filter_time_slot:
            for k in range(1, span_slots):
                cont_min = target_slot_min + k * step
                if cont_min in slot_starts:
                    continuations.add((entry.venue_id, cont_min))

        meta = {
            'entry': entry,
            'conflict_count': len(entry_map.get(entry.pk, [])),
            'participant_count': entry.program.participants.count(),
            'team_names': [t.name for t in entry.program.general_teams.all()],
            'rowspan': 1 if filter_time_slot else span_slots,
            'end_time': _entry_period(entry)[1],
        }
        placed.setdefault((entry.venue_id, target_slot_min), []).append(meta)

    grid_rows = []
    for slot in slots:
        cells = []
        for venue in venues_for_grid:
            key = (venue.id, slot['start_min'])
            va = avail_map.get((venue.id, day.id))
            is_avail = True
            if va is not None:
                if not va.is_available or slot['start_min'] < _to_minutes(va.start_time) or slot['end_min'] > _to_minutes(va.end_time):
                    is_avail = False
            else:
                if venue.available_from and slot['start_min'] < _to_minutes(venue.available_from):
                    is_avail = False
                if venue.available_until and slot['end_min'] > _to_minutes(venue.available_until):
                    is_avail = False

            if key in placed:
                items = placed[key]
                cells.append({
                    'state': 'occupied',
                    'items': items,
                    'rowspan': items[0]['rowspan'] if len(items) == 1 else 1,
                    'venue': venue,
                    'is_available': is_avail,
                })
            elif key in continuations:
                cells.append({'state': 'continuation', 'venue': venue, 'is_available': is_avail})
            else:
                cells.append({'state': 'empty', 'venue': venue, 'is_available': is_avail})
        grid_rows.append({'slot': slot, 'cells': cells})

    return {
        'slots': slots,
        'venues': venues_for_grid,
        'rows': grid_rows,
        'unassigned_venue_entries': unassigned_venue_entries,
    }


@login_required
def schedule_dashboard(request):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')

    section = _fest_section(madrasa)
    programs = Program.objects.filter(program_section_q(madrasa, section)).distinct()
    fest_days = list(FestDay.objects.filter(madrasa=madrasa, is_active=True).order_by('date', 'id'))
    venues = list(Venue.objects.filter(madrasa=madrasa).order_by('name'))
    students = list(Student.objects.filter(team__madrasa=madrasa).order_by('full_name'))

    scheduled_entries = {
        entry.program_id: entry
        for entry in ScheduleEntry.objects.filter(fest_day__madrasa=madrasa)
        .select_related('fest_day', 'venue')
    }
    scheduled_ids = list(scheduled_entries)

    # Query filters: search q, venue, time_slot, program, participant, view
    search_query = (request.GET.get('q') or '').strip()
    filter_venue_id = (request.GET.get('venue') or '').strip()
    filter_time_slot = (request.GET.get('time_slot') or '').strip()
    filter_program_id = (request.GET.get('program') or '').strip()
    filter_participant_id = (request.GET.get('participant') or '').strip()
    view_mode = (request.GET.get('view') or 'timetable').strip()
    if view_mode not in ('timetable', 'list'):
        view_mode = 'timetable'

    listed_programs = programs
    if search_query:
        listed_programs = listed_programs.filter(title__icontains=search_query)
    if filter_program_id:
        try:
            listed_programs = listed_programs.filter(pk=int(filter_program_id))
        except ValueError:
            pass
    if filter_participant_id:
        try:
            listed_programs = listed_programs.filter(participants__id=int(filter_participant_id))
        except ValueError:
            pass

    pool_programs = list(
        listed_programs.prefetch_related(
            'participants', 'general_teams', 'category_set', 'girls_categories',
        ).order_by('title')
    )
    for program in pool_programs:
        program.scheduled_entry = scheduled_entries.get(program.pk)
        program.team_list = list(program.general_teams.all())
        program.participant_list = list(program.participants.all())
    pool_programs.sort(key=lambda p: p.scheduled_entry is not None)

    venues_for_grid = venues
    if filter_venue_id:
        try:
            vid = int(filter_venue_id)
            venues_for_grid = [v for v in venues if v.id == vid]
        except ValueError:
            pass

    avail_map = {
        (va.venue_id, va.fest_day_id): va
        for va in VenueAvailability.objects.filter(fest_day__madrasa=madrasa)
    }

    needle = search_query.lower()
    days = []
    total_conflicts = 0
    all_time_slot_options = set()

    for day in fest_days:
        day_step = max(15, day.slot_minutes or 30)
        cur_m = _to_minutes(day.start_time or time(9, 0))
        end_m = _to_minutes(day.end_time or time(17, 0))
        while cur_m + day_step <= end_m:
            all_time_slot_options.add(f'{time(cur_m // 60, cur_m % 60):%H:%M}')
            cur_m += day_step

        raw_entries = list(
            day.schedule_entries
            .select_related('program', 'venue')
            .prefetch_related('program__participants', 'program__general_teams')
            .order_by('start_time', 'id')
        )
        # Always compute true conflicts on all entries of the day
        conflict_pairs, entry_map = compute_day_conflicts(raw_entries)
        total_conflicts += len(conflict_pairs)

        # Apply user filters for display
        filtered_entries = raw_entries
        if needle:
            filtered_entries = [
                e for e in filtered_entries
                if needle in e.program.title.lower()
                or any(needle in s.full_name.lower() for s in e.program.participants.all())
                or any(needle in t.name.lower() for t in e.program.general_teams.all())
            ]
        if filter_venue_id:
            try:
                vid = int(filter_venue_id)
                filtered_entries = [e for e in filtered_entries if e.venue_id == vid]
            except ValueError:
                pass
        if filter_program_id:
            try:
                pid = int(filter_program_id)
                filtered_entries = [e for e in filtered_entries if e.program_id == pid]
            except ValueError:
                pass
        if filter_participant_id:
            try:
                sid = int(filter_participant_id)
                filtered_entries = [
                    e for e in filtered_entries
                    if any(s.id == sid for s in e.program.participants.all())
                ]
            except ValueError:
                pass
        if filter_time_slot:
            f_time = _parse_time_str(filter_time_slot)
            if f_time:
                f_min = _to_minutes(f_time)
                filtered_entries = [
                    e for e in filtered_entries
                    if _to_minutes(e.start_time) <= f_min < (_to_minutes(e.start_time) + (e.duration_minutes or 0))
                ]

        timetable = _build_day_timetable(
            day, filtered_entries, venues_for_grid, entry_map, avail_map,
            filter_time_slot=filter_time_slot or None,
        )

        days.append({
            'day': day,
            'entries': [
                {'entry': e, 'conflict_count': len(entry_map.get(e.pk, []))} for e in filtered_entries
            ],
            'conflicts': [_conflict_display(c) for c in conflict_pairs],
            'entry_conflicts': {pk: len(list_) for pk, list_ in entry_map.items()},
            'timetable': timetable,
        })

    validation_report = validate_madrasa_schedule(madrasa) if programs.exists() else None
    display_violations = validation_report.violations if validation_report else []
    if needle and display_violations:
        display_violations = [v for v in display_violations if needle in v.description.lower()]
    all_programs_list = list(listed_programs.order_by('title'))

    context = {
        'madrasa': madrasa,
        'days': days,
        'venues': venues,
        'students': students,
        'all_programs': all_programs_list,
        'time_slot_options': sorted(all_time_slot_options),
        'pool_categories': _pool_by_category(madrasa, pool_programs),
        'pool_count': sum(1 for p in pool_programs if p.scheduled_entry is None),
        'pool_total': len(pool_programs),
        'total_programs': programs.count(),
        'scheduled_count': len(scheduled_ids),
        'unscheduled_count': programs.exclude(pk__in=scheduled_ids).count(),
        'available_venues_count': len(venues),
        'total_conflicts': total_conflicts,
        'validation_report': validation_report,
        'display_violations': display_violations,
        'search_query': search_query,
        'filter_venue_id': filter_venue_id,
        'filter_time_slot': filter_time_slot,
        'filter_program_id': filter_program_id,
        'filter_participant_id': filter_participant_id,
        'view_mode': view_mode,
        'meelad_fest_name': madrasa.meelad_fest_name,
        'schedule_consent_confirmed': madrasa.schedule_consent_confirmed,
        'schedule_consent_confirmed_at': madrasa.schedule_consent_confirmed_at,
        'venue_availabilities': list(
            VenueAvailability.objects.filter(fest_day__madrasa=madrasa).select_related('venue', 'fest_day')
        ),
        'venue_transitions': list(
            VenueTransition.objects.filter(madrasa=madrasa).select_related('from_venue', 'to_venue')
        ),
        'run_report': ScheduleRunReport.objects.filter(madrasa=madrasa).first(),
    }
    return render(request, 'schedule/schedule_dashboard.html', context)


# ---------------------------------------------------------------------------
# Auto-schedule generation & independent validation
# ---------------------------------------------------------------------------
@login_required
@require_POST
def auto_schedule(request):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')

    mode = request.POST.get('mode', 'fill')
    replace_existing = (mode == 'replace')
    confirm_replace = request.POST.get('confirm_replace') == '1'
    existing_count = ScheduleEntry.objects.filter(fest_day__madrasa=madrasa).count()

    if replace_existing and existing_count > 0 and not confirm_replace:
        messages.error(
            request,
            "Confirmation required before overwriting existing schedule entries. "
            "Check 'Confirm overwrite' or choose 'Schedule unscheduled programs only'.",
        )
        return redirect('schedule_dashboard')

    try:
        max_nodes = max(100, min(500_000, int(request.POST.get('max_nodes') or 150_000)))
    except (TypeError, ValueError):
        max_nodes = 150_000
    try:
        time_limit = max(0.5, min(60.0, float(request.POST.get('time_limit_seconds') or 10.0)))
    except (TypeError, ValueError):
        time_limit = 10.0
    try:
        time_step = max(1, min(60, int(request.POST.get('time_step_minutes') or 1)))
    except (TypeError, ValueError):
        time_step = 1

    outcome = auto_generate_schedule(
        madrasa,
        replace_existing=replace_existing,
        max_nodes=max_nodes,
        time_limit_seconds=time_limit,
        time_step_minutes=time_step,
    )
    if outcome['ok']:
        messages.success(request, f"Auto-scheduler succeeded ({outcome['status']}): {outcome['message']}")
    else:
        status = outcome.get('status')
        if status == 'SEARCH_LIMIT_REACHED':
            messages.warning(request, f"Search limit reached (infeasibility not proven): {outcome['message']}")
        elif status == 'PROVEN_INFEASIBLE':
            messages.error(request, f"Schedule is proven infeasible: {outcome['message']}")
        else:
            messages.error(request, f"Auto-scheduler could not find a valid schedule: {outcome['message']}")
    return redirect('schedule_dashboard')


@login_required
def validate_schedule_view(request):
    madrasa = _madrasa_for(request)
    if not madrasa:
        if request.headers.get('Accept') == 'application/json':
            return JsonResponse({'is_valid': False, 'error': 'Madrasa profile required.'}, status=400)
        return redirect('home')

    report = validate_madrasa_schedule(madrasa)
    is_json = (
        request.headers.get('Accept', '').startswith('application/json')
        or request.GET.get('format') == 'json'
    )
    if is_json:
        return JsonResponse({
            'is_valid': report.is_valid,
            'total_programs': report.total_programs,
            'scheduled_programs': report.scheduled_programs,
            'unscheduled_programs': report.unscheduled_programs,
            'hard_violation_count': report.hard_violation_count,
            'summary': report.summary,
            'violations': [
                {
                    'constraint': v.constraint,
                    'program_ids': list(v.program_ids),
                    'description': v.description,
                    'severity': v.severity,
                }
                for v in report.violations
            ],
            'soft_metrics': report.soft_metrics,
        })

    if report.is_valid:
        messages.success(request, report.summary)
    else:
        messages.error(request, report.summary)
    return redirect('schedule_dashboard')


@login_required
@require_POST
def clear_schedule(request):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')
    if request.POST.get('confirm_clear') != '1':
        messages.error(request, "Confirmation is required before clearing all schedules.")
        return redirect('schedule_dashboard')
    with transaction.atomic():
        pids = list(
            ScheduleEntry.objects.filter(fest_day__madrasa=madrasa)
            .values_list('program_id', flat=True)
        )
        ScheduleEntry.objects.filter(fest_day__madrasa=madrasa).delete()
        if pids:
            Program.objects.filter(pk__in=pids).update(scheduled_time=None, venue=None)
    messages.success(request, "All scheduled entries cleared.")
    return redirect('schedule_dashboard')


# ---------------------------------------------------------------------------
# Venue capacity & availability configuration + program constraints
# ---------------------------------------------------------------------------
@login_required
@require_POST
def save_venue_config(request):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')

    venue = get_object_or_404(Venue, pk=request.POST.get('venue_id'), madrasa=madrasa)
    try:
        venue.capacity = max(1, int(request.POST.get('capacity') or venue.capacity))
    except (TypeError, ValueError):
        messages.error(request, "Capacity must be a positive integer.")
        return redirect('schedule_dashboard')

    avail_from = _parse_time_str(request.POST.get('available_from'))
    avail_until = _parse_time_str(request.POST.get('available_until'))
    if avail_from and avail_until and avail_until <= avail_from:
        messages.error(request, "Closing time must be after opening time.")
        return redirect('schedule_dashboard')

    venue.available_from = avail_from
    venue.available_until = avail_until
    try:
        venue.changeover_minutes = max(0, min(180, int(request.POST.get('changeover_minutes') or venue.changeover_minutes or 0)))
    except (TypeError, ValueError):
        messages.error(request, "Changeover minutes must be a non-negative integer.")
        return redirect('schedule_dashboard')
    venue.supports_stage = request.POST.get('supports_stage') == 'on' if 'supports_stage_present' in request.POST else venue.supports_stage
    venue.supports_non_stage = request.POST.get('supports_non_stage') == 'on' if 'supports_non_stage_present' in request.POST else venue.supports_non_stage
    venue.save()

    fest_day_id = (request.POST.get('fest_day_id') or '').strip()
    if fest_day_id:
        day = get_object_or_404(FestDay, pk=fest_day_id, madrasa=madrasa)
        day_start = _parse_time_str(request.POST.get('day_start_time'), day.start_time)
        day_end = _parse_time_str(request.POST.get('day_end_time'), day.end_time)
        is_avail = request.POST.get('day_is_available') == 'on'
        if is_avail and day_end <= day_start:
            messages.error(request, "Day availability end time must be after start time.")
            return redirect('schedule_dashboard')
        VenueAvailability.objects.update_or_create(
            venue=venue,
            fest_day=day,
            defaults={
                'start_time': day_start,
                'end_time': day_end,
                'is_available': is_avail,
            },
        )

    messages.success(request, f"Updated capacity, changeover & availability for '{venue.name}'.")
    _sync_run_report_validation(madrasa)
    return redirect('schedule_dashboard')


@login_required
@require_POST
def save_venue_transition(request):
    """Create or update directional travel time between two venues."""
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')
    from_venue = get_object_or_404(Venue, pk=request.POST.get('from_venue_id'), madrasa=madrasa)
    to_venue = get_object_or_404(Venue, pk=request.POST.get('to_venue_id'), madrasa=madrasa)
    if from_venue.id == to_venue.id:
        messages.error(request, "Select two distinct venues for inter-venue travel time.")
        return redirect('schedule_dashboard')
    try:
        travel_minutes = max(0, min(180, int(request.POST.get('travel_minutes') or 0)))
    except (TypeError, ValueError):
        messages.error(request, "Travel time must be a non-negative integer in minutes.")
        return redirect('schedule_dashboard')

    VenueTransition.objects.update_or_create(
        from_venue=from_venue,
        to_venue=to_venue,
        defaults={
            'madrasa': madrasa,
            'travel_minutes': travel_minutes,
        },
    )
    _sync_run_report_validation(madrasa)
    messages.success(
        request,
        f"Saved travel time: '{from_venue.name}' -> '{to_venue.name}' = {travel_minutes} min.",
    )
    return redirect('schedule_dashboard')


@login_required
@require_POST
def save_program_config(request):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')

    program = get_object_or_404(Program, pk=request.POST.get('program_id'), madrasa=madrasa)
    try:
        dur = max(1, int(request.POST.get('duration_minutes') or 60))
    except (TypeError, ValueError):
        messages.error(request, "Duration must be a valid number of minutes.")
        return redirect('schedule_dashboard')

    earliest = _parse_time_str(request.POST.get('earliest_start_time'))
    latest = _parse_time_str(request.POST.get('latest_end_time'))
    if earliest and latest and latest <= earliest:
        messages.error(request, "Latest end time must be after earliest start time.")
        return redirect('schedule_dashboard')

    program.duration_minutes = dur
    program.earliest_start_time = earliest
    program.latest_end_time = latest
    program.save(update_fields=['duration_minutes', 'earliest_start_time', 'latest_end_time'])
    _sync_run_report_validation(madrasa)
    messages.success(request, f"Updated scheduling constraints for '{program.title}'.")
    return redirect('schedule_dashboard')


def _sync_run_report_validation(madrasa):
    """Refresh stored ScheduleRunReport validation flags after any manual edit."""
    report = ScheduleRunReport.objects.filter(madrasa=madrasa).first()
    if report is None:
        return None
    val = validate_madrasa_schedule(madrasa)
    report.is_validated = val.is_valid
    report.validation_summary = val.summary
    report.save(update_fields=['is_validated', 'validation_summary'])
    return val


# ---------------------------------------------------------------------------
# Schedule-ready consent (confirmation gate)
# ---------------------------------------------------------------------------
@login_required
@require_POST
def set_schedule_consent(request):
    """Confirm (or revoke) that all programs/participation are final."""
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')

    agree = request.POST.get('agree') == '1'
    revoke = request.POST.get('revoke') == '1'

    if revoke:
        madrasa.schedule_consent_confirmed = False
        madrasa.schedule_consent_confirmed_at = None
        madrasa.save(update_fields=['schedule_consent_confirmed', 'schedule_consent_confirmed_at'])
        messages.success(
            request,
            "Schedule-ready consent revoked. The registration link is re-enabled — "
            "update programs / participants, then confirm again before scheduling.",
        )
    elif agree:
        madrasa.schedule_consent_confirmed = True
        madrasa.schedule_consent_confirmed_at = timezone.now()
        madrasa.save(update_fields=['schedule_consent_confirmed', 'schedule_consent_confirmed_at'])
        messages.success(
            request,
            "Thanks — all programs and participation are confirmed. "
            "You can now schedule programs; the registration link is disabled.",
        )
    return redirect('schedule_dashboard')


# ---------------------------------------------------------------------------
# Fest day CRUD (including time-slot grid configuration)
# ---------------------------------------------------------------------------
@login_required
@require_POST
def add_fest_day(request):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')
    name = request.POST.get('name', '').strip()
    date_str = request.POST.get('date', '').strip()
    if not name or not date_str:
        messages.error(request, 'Fest day name and date are required.')
        return redirect('schedule_dashboard')
    try:
        date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        messages.error(request, 'Invalid date format.')
        return redirect('schedule_dashboard')

    start_time = _parse_time_str(request.POST.get('start_time'), time(9, 0))
    end_time = _parse_time_str(request.POST.get('end_time'), time(17, 0))
    if end_time <= start_time:
        messages.error(request, 'End time must be after start time.')
        return redirect('schedule_dashboard')
    try:
        slot_minutes = max(15, int(request.POST.get('slot_minutes') or 30))
    except (TypeError, ValueError):
        slot_minutes = 30

    FestDay.objects.create(
        madrasa=madrasa,
        name=name,
        date=date,
        start_time=start_time,
        end_time=end_time,
        slot_minutes=slot_minutes,
    )
    messages.success(request, f"Fest day '{name}' added.")
    return redirect('schedule_dashboard')


@login_required
@require_POST
def edit_fest_day(request, pk):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')
    day = get_object_or_404(FestDay, pk=pk, madrasa=madrasa)
    name = request.POST.get('name', '').strip()
    date_str = request.POST.get('date', '').strip()
    if not name or not date_str:
        messages.error(request, 'Fest day name and date are required.')
        return redirect('schedule_dashboard')
    try:
        date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        messages.error(request, 'Invalid date format.')
        return redirect('schedule_dashboard')

    start_time = _parse_time_str(request.POST.get('start_time'), day.start_time)
    end_time = _parse_time_str(request.POST.get('end_time'), day.end_time)
    if end_time <= start_time:
        messages.error(request, 'End time must be after start time.')
        return redirect('schedule_dashboard')
    try:
        slot_minutes = max(15, int(request.POST.get('slot_minutes') or day.slot_minutes or 30))
    except (TypeError, ValueError):
        slot_minutes = day.slot_minutes or 30

    day.name = name
    day.date = date
    day.start_time = start_time
    day.end_time = end_time
    day.slot_minutes = slot_minutes
    day.is_active = request.POST.get('is_active') == 'on'
    day.save()
    for entry in day.schedule_entries.select_related('fest_day'):
        _resync_program(entry)
    messages.success(request, f"Fest day '{name}' updated.")
    return redirect('schedule_dashboard')


@login_required
@require_POST
def delete_fest_day(request, pk):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')
    day = get_object_or_404(FestDay, pk=pk, madrasa=madrasa)
    for program_id in day.schedule_entries.values_list('program_id', flat=True):
        _clear_program(program_id)
    day.delete()
    messages.success(request, 'Fest day deleted.')
    return redirect('schedule_dashboard')


# ---------------------------------------------------------------------------
# Schedule entry CRUD (with automatic revalidation)
# ---------------------------------------------------------------------------
def _parse_schedule_form(request, fixed_program=None):
    """Parse and validate the schedule form fields."""
    errors = []
    program = None
    if fixed_program:
        program = get_object_or_404(Program, pk=fixed_program, madrasa=request.user.madrasa)
    else:
        program_id = request.POST.get('program')
        try:
            program = Program.objects.get(pk=program_id, madrasa=request.user.madrasa)
        except (Program.DoesNotExist, ValueError, TypeError):
            errors.append('Please choose a valid program.')

    fest_day_id = request.POST.get('fest_day')
    day = None
    try:
        day = FestDay.objects.get(pk=fest_day_id, madrasa=request.user.madrasa)
    except (FestDay.DoesNotExist, ValueError, TypeError):
        errors.append('Please choose a valid fest day.')

    start_time = None
    start_str = request.POST.get('start_time', '').strip()
    if start_str:
        try:
            start_time = datetime.strptime(start_str, '%H:%M').time()
        except ValueError:
            errors.append('Please choose a valid start time.')
    else:
        errors.append('Please choose a start time.')

    duration = request.POST.get('duration_minutes')
    try:
        duration = int(duration)
        if duration <= 0:
            raise ValueError
    except (TypeError, ValueError):
        duration = None
        errors.append('Duration must be a positive number of minutes.')

    venue = None
    venue_id = request.POST.get('venue') or None
    if venue_id:
        try:
            venue = Venue.objects.get(pk=venue_id, madrasa=request.user.madrasa)
        except (Venue.DoesNotExist, ValueError, TypeError):
            errors.append('Please choose a valid venue.')

    notes = request.POST.get('notes', '').strip() or None
    return program, day, start_time, duration, venue, notes, errors


@login_required
@require_POST
def add_schedule(request):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')
    program, day, start_time, duration, venue, notes, errors = _parse_schedule_form(request)
    if errors:
        for error in errors:
            messages.error(request, error)
        return redirect('schedule_dashboard')
    if ScheduleEntry.objects.filter(program=program).exists():
        messages.error(request, f"'{program.title}' is already scheduled — edit its existing slot instead.")
        return redirect('schedule_dashboard')

    conflicts = check_schedule_conflicts(program, day, start_time, duration, venue)
    entry = ScheduleEntry.objects.create(
        program=program,
        fest_day=day,
        start_time=start_time,
        duration_minutes=duration,
        venue=venue,
        notes=notes,
    )
    _resync_program(entry)
    _sync_run_report_validation(madrasa)
    if conflicts:
        messages.warning(
            request,
            f"Scheduled '{program.title}' but found {len(conflicts)} conflict(s) — review the validation & warnings panel to fix them.",
        )
    else:
        messages.success(request, f"'{program.title}' scheduled — no conflicts.")
    return redirect('schedule_dashboard')


@login_required
@require_POST
def edit_schedule(request, pk):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')
    entry = get_object_or_404(ScheduleEntry, pk=pk, fest_day__madrasa=madrasa)

    program, day, start_time, duration, venue, notes, errors = _parse_schedule_form(
        request, fixed_program=entry.program_id
    )
    if errors:
        for error in errors:
            messages.error(request, error)
        return redirect('schedule_dashboard')

    entry.fest_day = day
    entry.start_time = start_time
    entry.duration_minutes = duration
    entry.venue = venue
    entry.notes = notes
    entry.save()
    _resync_program(entry)
    _sync_run_report_validation(madrasa)
    conflicts = check_schedule_conflicts(
        entry.program, day, start_time, duration, venue, exclude_pk=entry.pk
    )
    if conflicts:
        messages.warning(
            request,
            f"Updated '{program.title}' but still {len(conflicts)} conflict(s) — review the validation & warnings panel.",
        )
    else:
        messages.success(request, f"'{program.title}' updated — no conflicts.")
    return redirect('schedule_dashboard')


@login_required
@require_POST
def delete_schedule(request, pk):
    madrasa = _madrasa_for(request)
    if not madrasa:
        return redirect('home')
    entry = get_object_or_404(ScheduleEntry, pk=pk, fest_day__madrasa=madrasa)

    title = entry.program.title
    _clear_program(entry.program_id)
    entry.delete()
    _sync_run_report_validation(madrasa)
    messages.success(request, f"'{title}' unscheduled.")
    return redirect('schedule_dashboard')


# ---------------------------------------------------------------------------
# Live conflict check (used by the schedule modal before saving)
# ---------------------------------------------------------------------------
@login_required
@csrf_exempt
def check_schedule_conflicts_api(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)
    try:
        body = json.loads(request.body or b'{}')
    except json.JSONDecodeError:
        body = {}
    madrasa = _madrasa_for(request)
    if not madrasa:
        return JsonResponse({'ok': False, 'conflicts': [], 'message': 'Profile required.'}, status=400)

    program_id = body.get('program')
    fest_day_id = body.get('fest_day')
    start_str = body.get('start_time')
    duration = body.get('duration_minutes') or 60
    venue_id = body.get('venue') or None
    exclude_pk = body.get('exclude_pk') or None

    program = None
    if program_id:
        try:
            program = Program.objects.get(pk=program_id, madrasa=madrasa)
        except (Program.DoesNotExist, ValueError, TypeError):
            program = None
    day = None
    if fest_day_id:
        try:
            day = FestDay.objects.get(pk=fest_day_id, madrasa=madrasa)
        except (FestDay.DoesNotExist, ValueError, TypeError):
            day = None

    start_time = None
    try:
        start_time = datetime.strptime(start_str, '%H:%M').time() if start_str else None
        duration = int(duration)
        duration = max(duration, 1)
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'conflicts': [], 'message': 'Invalid time or duration.'})

    if not program or not day or not start_time:
        return JsonResponse({'ok': True, 'conflicts': [], 'message': ''})

    venue = None
    if venue_id:
        try:
            venue = Venue.objects.get(pk=venue_id, madrasa=madrasa)
        except (Venue.DoesNotExist, ValueError, TypeError):
            venue = None

    exclude_pk_int = int(exclude_pk) if exclude_pk else None
    conflicts = check_schedule_conflicts(
        program, day, start_time, duration, venue, exclude_pk=exclude_pk_int
    )
    payload = []
    for c in conflicts:
        other = c.get('entry')
        if other is not None:
            other_start, other_end = _entry_period(other)
            payload.append({
                'kind': c['kind'],
                'program': program.title,
                'other_program': other.program.title,
                'other_period': f'{other_start} – {other_end}',
                'venue': other.venue.name if other.venue_id else '',
                'shared': c.get('shared', []),
                'detail': '',
            })
        else:
            payload.append({
                'kind': c['kind'],
                'program': program.title,
                'other_program': '',
                'other_period': '',
                'venue': venue.name if venue else '',
                'shared': [],
                'detail': c.get('detail', ''),
            })
    return JsonResponse({'ok': len(payload) == 0, 'conflicts': payload, 'message': ''})
