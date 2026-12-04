from django.urls import path

from . import views


urlpatterns = [
    path('', views.schedule_dashboard, name='schedule_dashboard'),
    path('consent/', views.set_schedule_consent, name='set_schedule_consent'),
    path('auto-generate/', views.auto_schedule, name='auto_schedule'),
    path('validate/', views.validate_schedule_view, name='validate_schedule'),
    path('clear/', views.clear_schedule, name='clear_schedule'),
    path('venue-config/', views.save_venue_config, name='save_venue_config'),
    path('venue-transition/', views.save_venue_transition, name='save_venue_transition'),
    path('program-config/', views.save_program_config, name='save_program_config'),
    path('fest-days/add/', views.add_fest_day, name='add_fest_day'),
    path('fest-days/<int:pk>/edit/', views.edit_fest_day, name='edit_fest_day'),
    path('fest-days/<int:pk>/delete/', views.delete_fest_day, name='delete_fest_day'),
    path('add/', views.add_schedule, name='add_schedule'),
    path('<int:pk>/edit/', views.edit_schedule, name='edit_schedule'),
    path('<int:pk>/delete/', views.delete_schedule, name='delete_schedule'),
    path('api/conflicts/', views.check_schedule_conflicts_api, name='check_schedule_conflicts'),
]
