from django.urls import path

from . import views

urlpatterns = [
    path("account", views.AccountView.as_view(), name="social-account"),
    path("connect", views.ConnectView.as_view(), name="social-connect"),
    path("oauth/callback", views.CallbackView.as_view(), name="social-callback"),
    path("connect/candidates", views.CandidatesView.as_view(), name="social-candidates"),
    path("connect/select", views.SelectView.as_view(), name="social-select"),
    path("posts", views.PostListView.as_view(), name="social-posts"),
    path("posts/<uuid:pk>", views.PostDetailView.as_view(), name="social-post"),
    path("posts/<uuid:pk>/approve", views.ApproveView.as_view(), name="social-post-approve"),
    path("posts/<uuid:pk>/publish", views.PublishView.as_view(), name="social-post-publish"),
    path("posts/<uuid:pk>/cancel", views.CancelView.as_view(), name="social-post-cancel"),
    path("posts/<uuid:pk>/reconcile", views.ReconcileView.as_view(), name="social-post-reconcile"),
    path("posts/<uuid:pk>/resolve", views.ResolveView.as_view(), name="social-post-resolve"),
    path("analytics", views.AnalyticsView.as_view(), name="social-analytics"),
    path(
        "analytics/refresh", views.AnalyticsRefreshView.as_view(), name="social-analytics-refresh"
    ),
]
