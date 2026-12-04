from django.contrib import admin

from .models import FestDay, ScheduleEntry, ScheduleRunReport, VenueAvailability, VenueTransition


@admin.register(FestDay)
class FestDayAdmin(admin.ModelAdmin):
    list_display = ('name', 'date', 'madrasa', 'start_time', 'end_time', 'slot_minutes', 'is_active')
    list_filter = ('madrasa', 'is_active')
    search_fields = ('name', 'madrasa__name')


@admin.register(VenueAvailability)
class VenueAvailabilityAdmin(admin.ModelAdmin):
    list_display = ('venue', 'fest_day', 'start_time', 'end_time', 'is_available')
    list_filter = ('fest_day', 'is_available')
    search_fields = ('venue__name', 'fest_day__name')


@admin.register(ScheduleEntry)
class ScheduleEntryAdmin(admin.ModelAdmin):
    list_display = ('program', 'fest_day', 'start_time', 'duration_minutes', 'venue')
    list_filter = ('fest_day', 'venue')
    search_fields = ('program__title', 'fest_day__name')


@admin.register(VenueTransition)
class VenueTransitionAdmin(admin.ModelAdmin):
    list_display = ('from_venue', 'to_venue', 'travel_minutes', 'madrasa')
    list_filter = ('madrasa',)
    search_fields = ('from_venue__name', 'to_venue__name')


@admin.register(ScheduleRunReport)
class ScheduleRunReportAdmin(admin.ModelAdmin):
    list_display = ('madrasa', 'status', 'is_validated')
    list_filter = ('status', 'is_validated')
