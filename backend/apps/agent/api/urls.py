from django.urls import path

from . import views

urlpatterns = [
    path("conversations", views.ConversationListCreateView.as_view(), name="agent-conv-list"),
    path(
        "conversations/<uuid:pk>", views.ConversationDetailView.as_view(), name="agent-conv-detail"
    ),
    path(
        "conversations/<uuid:pk>/messages",
        views.MessageListCreateView.as_view(),
        name="agent-messages",
    ),
    path("workflows", views.WorkflowListView.as_view(), name="agent-workflow-list"),
    path("workflows/<uuid:pk>", views.WorkflowDetailView.as_view(), name="agent-workflow-detail"),
    path(
        "workflows/<uuid:pk>/stream",
        views.WorkflowStreamView.as_view(),
        name="agent-workflow-stream",
    ),
    path(
        "workflows/<uuid:pk>/cancel",
        views.WorkflowCancelView.as_view(),
        name="agent-workflow-cancel",
    ),
    path("approvals", views.ApprovalListView.as_view(), name="agent-approval-list"),
    path("approvals/<uuid:pk>", views.ApprovalDetailView.as_view(), name="agent-approval-detail"),
    path(
        "approvals/<uuid:pk>/decision",
        views.ApprovalDecideView.as_view(),
        name="agent-approval-decide",
    ),
    path("settings", views.AgentSettingsView.as_view(), name="agent-settings"),
]
