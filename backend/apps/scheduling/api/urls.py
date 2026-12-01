from django.urls import path

from . import views

urlpatterns = [
    path("events", views.CalendarEventsView.as_view(), name="calendar-events"),
    path("summary", views.CalendarSummaryView.as_view(), name="calendar-summary"),
]
