from django.urls import path

from .views import (
    LoginView,
    LogoutView,
    MfaConfirmView,
    MfaDisableView,
    MfaEnrollView,
    MfaRecoveryCodesView,
    MfaStatusView,
    MfaVerifyView,
    RefreshView,
)

urlpatterns = [
    path("login", LoginView.as_view(), name="auth-login"),
    path("refresh", RefreshView.as_view(), name="auth-refresh"),
    path("logout", LogoutView.as_view(), name="auth-logout"),
    path("mfa", MfaStatusView.as_view(), name="auth-mfa-status"),
    path("mfa/verify", MfaVerifyView.as_view(), name="auth-mfa-verify"),
    path("mfa/enroll", MfaEnrollView.as_view(), name="auth-mfa-enroll"),
    path("mfa/confirm", MfaConfirmView.as_view(), name="auth-mfa-confirm"),
    path("mfa/recovery-codes", MfaRecoveryCodesView.as_view(), name="auth-mfa-recovery-codes"),
    path("mfa/disable", MfaDisableView.as_view(), name="auth-mfa-disable"),
]
