from django.urls import include, path

from apps.integrations.api.views import IntegrationListView

urlpatterns = [
    path("api/v1/health/", include("apps.common.health.urls")),
    path("api/v1/auth/", include("apps.accounts.api.urls")),
    path("api/v1/", include("apps.devices.api.urls")),
    path("api/v1/finance/", include("apps.finance.api.urls")),
    path("api/v1/phone/", include("apps.phonelog.api.urls")),
    path("api/v1/dashboard/", include("apps.dashboard.api.urls")),
    path("api/v1/agent/", include("apps.agent.api.urls")),
    path("api/v1/integrations", IntegrationListView.as_view(), name="integration-list"),
    path("api/v1/integrations/", include("apps.integrations.api.urls")),
    path("api/v1/mail/", include("apps.mailbox.api.urls")),
    path("api/v1/calendar/", include("apps.scheduling.api.urls")),
    path("api/v1/", include("apps.notifications.api.urls")),
    path("api/v1/", include("apps.events.api.urls")),
    path("api/v1/", include("apps.advisor.api.urls")),
    path("api/v1/social/", include("apps.social.api.urls")),
]

handler400 = "apps.common.errors.bad_request_view"
handler403 = "apps.common.errors.permission_denied_view"
handler404 = "apps.common.errors.not_found_view"
handler500 = "apps.common.errors.server_error_view"
