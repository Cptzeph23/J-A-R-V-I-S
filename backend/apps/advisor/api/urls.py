from django.urls import path

from . import views

urlpatterns = [
    path("advisor/recurring", views.RecurringView.as_view(), name="advisor-recurring"),
    path("advisor/anomalies", views.AnomalyView.as_view(), name="advisor-anomalies"),
    path(
        "advisor/recommendations",
        views.RecommendationListView.as_view(),
        name="advisor-recommendations",
    ),
    path(
        "advisor/recommendations/refresh",
        views.RecommendationRefreshView.as_view(),
        name="advisor-recommendations-refresh",
    ),
    path(
        "advisor/recommendations/<uuid:pk>/accept",
        views.RecommendationAcceptView.as_view(),
        name="advisor-recommendation-accept",
    ),
    path(
        "advisor/recommendations/<uuid:pk>/reject",
        views.RecommendationRejectView.as_view(),
        name="advisor-recommendation-reject",
    ),
    path("advisor/scenarios", views.ScenarioView.as_view(), name="advisor-scenarios"),
]
