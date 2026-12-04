from datetime import time
from django.db import models

from utils.db import DateBaseModel
from applications.accounts.models import Madrasa
from applications.program.models import Program, Venue


class FestDay(DateBaseModel):
    """A single day of the fest used as the scheduling unit.

    Every fest day belongs to one madrasa so day lists are scoped per
    account and other madrasas' days never leak.
    """

    madrasa = models.ForeignKey(
        Madrasa, on_delete=models.CASCADE, related_name='fest_days'
    )
    name = models.CharField(max_length=120, help_text="e.g. Day 1, Opening Day")
    date = models.DateField()
    start_time = models.TimeField(
        default=time(9, 0),
        help_text="Daily start time for scheduling time slots.",
    )
    end_time = models.TimeField(
        default=time(17, 0),
        help_text="Daily end time for scheduling time slots.",
    )
    slot_minutes = models.PositiveIntegerField(
        default=30,
        help_text="Time slot granularity in minutes (e.g. 15, 30, 60).",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Inactive days are hidden from the schedule board.",
    )

    class Meta:
        ordering = ['date', 'id']
        unique_together = (('madrasa', 'date'),)
        verbose_name = 'Fest Day'
        verbose_name_plural = 'Fest Days'

    def __str__(self):
        return f'{self.name} — {self.date}'


class VenueAvailability(DateBaseModel):
    """Per-day operating window for a venue used by the scheduling engine."""

    venue = models.ForeignKey(
        Venue, on_delete=models.CASCADE, related_name='availabilities'
    )
    fest_day = models.ForeignKey(
        FestDay, on_delete=models.CASCADE, related_name='venue_availabilities'
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_available = models.BooleanField(default=True)

    class Meta:
        ordering = ['fest_day__date', 'venue__name']
        unique_together = (('venue', 'fest_day'),)
        verbose_name = 'Venue Availability'
        verbose_name_plural = 'Venue Availabilities'

    def __str__(self):
        status = f"{self.start_time:%H:%M}–{self.end_time:%H:%M}" if self.is_available else "Unavailable"
        return f"{self.venue.name} ({self.fest_day.name}): {status}"


class ScheduleEntry(DateBaseModel):
    """Where and when one program takes place on a fest day.

    Kept separate from ``Program.scheduled_time`` / ``Program.venue`` so the
    existing program flows are never disturbed: the board coordinates days,
    durations and venues here, and a small sync helper mirrors the resolved
    datetime + venue back onto the program so legacy views (venue PDF etc.)
    stay consistent.
    """

    program = models.OneToOneField(
        Program, on_delete=models.CASCADE, related_name='schedule_entry'
    )
    fest_day = models.ForeignKey(
        FestDay, on_delete=models.CASCADE, related_name='schedule_entries'
    )
    start_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField(default=60)
    venue = models.ForeignKey(
        Venue, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='schedule_entries',
    )
    notes = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        ordering = ['start_time', 'id']
        verbose_name = 'Schedule Entry'
        verbose_name_plural = 'Schedule Entries'

    def __str__(self):
        return f'{self.program.title} @ {self.start_time}'


class VenueTransition(DateBaseModel):
    """Directional inter-venue walking/travel time in minutes."""

    madrasa = models.ForeignKey(
        Madrasa, on_delete=models.CASCADE, related_name='venue_transitions'
    )
    from_venue = models.ForeignKey(
        Venue, on_delete=models.CASCADE, related_name='outgoing_transitions'
    )
    to_venue = models.ForeignKey(
        Venue, on_delete=models.CASCADE, related_name='incoming_transitions'
    )
    travel_minutes = models.PositiveIntegerField(
        default=0,
        help_text="Minimum walking/travel minutes required for a participant moving from -> to venue.",
    )

    class Meta:
        ordering = ['from_venue__name', 'to_venue__name']
        unique_together = (('from_venue', 'to_venue'),)
        verbose_name = 'Venue Transition'
        verbose_name_plural = 'Venue Transitions'

    def __str__(self):
        return f'{self.from_venue.name} -> {self.to_venue.name} ({self.travel_minutes}m)'


class ScheduleRunReport(DateBaseModel):
    """Persisted latest Solver-First verdict, telemetry, and verified explanation per Madrasa."""

    madrasa = models.OneToOneField(
        Madrasa, on_delete=models.CASCADE, related_name='schedule_run_report'
    )
    status = models.CharField(max_length=32, default='FEASIBLE')
    message = models.TextField(blank=True, default='')
    is_validated = models.BooleanField(default=False)
    validation_summary = models.TextField(blank=True, default='')
    stats_json = models.JSONField(default=dict, blank=True)
    explanation_json = models.JSONField(default=dict, blank=True)
    warnings_json = models.JSONField(default=list, blank=True)

    class Meta:
        verbose_name = 'Schedule Run Report'
        verbose_name_plural = 'Schedule Run Reports'

    def __str__(self):
        return f'{self.madrasa.name}: {self.status}'
