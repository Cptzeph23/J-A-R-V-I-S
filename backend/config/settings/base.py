"""Base settings shared by every environment. No secrets live in this file."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from apps.common.logconfig import build_logging_config
from config.env import env_bool, env_int, env_list, env_str

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = env_str("DJANGO_SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS: list[str] = []

# django.contrib.auth/admin/sessions/contenttypes are intentionally not installed: the
# custom user (accounts.User) extends AbstractBaseUser only, and authorization is
# owner-scoping plus the agent policy engine rather than Django model permissions.
INSTALLED_APPS = [
    "rest_framework",
    "drf_spectacular",
    "apps.common",
    "apps.audit",
    "apps.accounts",
    "apps.devices",
    "apps.finance",
    "apps.phonelog",
    "apps.dashboard",
    "apps.conversations",
    "apps.workflows",
    "apps.approvals",
    "apps.agent",
    "apps.integrations",
    "apps.mailbox",
    "apps.scheduling",
    "apps.events",
    "apps.notifications",
    "apps.advisor",
    "apps.social",
]

AUTH_USER_MODEL = "accounts.User"

# Argon2 first; PBKDF2 remains so older hashes verify and are upgraded on next login.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Access tokens are short-lived JWTs; refresh tokens are opaque, hashed and rotated.
# JWT_SIGNING_KEY may be set separately from DJANGO_SECRET_KEY (recommended in production).
JWT_SIGNING_KEY = env_str("JWT_SIGNING_KEY", "") or SECRET_KEY
JWT_ISSUER = "jarvis"
JWT_AUDIENCE = "jarvis-api"
ACCESS_TOKEN_LIFETIME_SECONDS = env_int("ACCESS_TOKEN_LIFETIME_SECONDS", 600)
REFRESH_TOKEN_LIFETIME_SECONDS = env_int("REFRESH_TOKEN_LIFETIME_SECONDS", 30 * 24 * 3600)
# A refresh token presented again within this window of its first use is rejected but does
# not revoke the device (covers a client retrying after a lost response).
REFRESH_REUSE_LEEWAY_SECONDS = env_int("REFRESH_REUSE_LEEWAY_SECONDS", 10)
# Request bodies above this are refused with 413 before parsing. Sized just above the CSV
# import limit (2 MiB) so a maximal file plus multipart framing is still accepted; larger
# files fail with the clearer `file_too_large` error from the import service.
DATA_UPLOAD_MAX_MEMORY_SIZE = 3 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 3 * 1024 * 1024

LOGIN_MAX_FAILURES = env_int("LOGIN_MAX_FAILURES", 5)
LOGIN_LOCKOUT_SECONDS = env_int("LOGIN_LOCKOUT_SECONDS", 900)

# TOTP second factor. The challenge token links a correct password to the code that follows.
MFA_ISSUER = "J.A.R.V.I.S"
MFA_CHALLENGE_SECONDS = env_int("MFA_CHALLENGE_SECONDS", 300)
MFA_RECOVERY_CODE_COUNT = 10

MIDDLEWARE = [
    "apps.common.middleware.RequestIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
TEMPLATES: list[dict[str, Any]] = []

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env_str("DB_NAME", "jarvis"),
        "USER": env_str("DB_USER", "jarvis"),
        "PASSWORD": env_str("DB_PASSWORD", ""),
        "HOST": env_str("DB_HOST", "127.0.0.1"),
        "PORT": env_str("DB_PORT", "5432"),
        "CONN_MAX_AGE": env_int("DB_CONN_MAX_AGE", 60),
        "CONN_HEALTH_CHECKS": True,
        # Explicit transactions in services; no implicit per-request transaction
        # (streaming responses and long agent runs must not hold one open).
        "ATOMIC_REQUESTS": False,
    }
}

REDIS_URL = env_str("REDIS_URL", "redis://127.0.0.1:6379/0")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": "jarvis",
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
APPEND_SLASH = False

REST_FRAMEWORK: dict[str, Any] = {
    "EXCEPTION_HANDLER": "apps.common.errors.api_exception_handler",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    # Secure by default: every view is denied unless it explicitly opens itself up.
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.accounts.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "UNAUTHENTICATED_USER": None,
    "UNAUTHENTICATED_TOKEN": None,  # nosec B105
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.CursorPage",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_RATES": {
        "login": "10/min",
        "refresh": "30/min",
        "mfa": "10/min",
        "agent": "30/min",
        "stream": "60/min",
        "social_write": "20/min",
        "oauth_callback": "30/min",
        "webhook": "120/min",
    },
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "J.A.R.V.I.S API",
    "DESCRIPTION": "Personal AI assistant backend. See docs/06-api-contracts.md.",
    "VERSION": "0.1.0",
    "OAS_VERSION": "3.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "WorkflowStateEnum": "apps.workflows.models.STATE_CHOICES",
        "WorkflowStepStateEnum": "apps.workflows.models.StepState.choices",
        "ApprovalStateEnum": "apps.approvals.models.ApprovalState.choices",
        "NotificationPriorityEnum": "apps.notifications.models.Priority.choices",
    },
}

# Celery: at-least-once delivery, so every task must be idempotent.
CELERY_BROKER_URL = env_str("CELERY_BROKER_URL", REDIS_URL)
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_TIME_LIMIT = 300
CELERY_TASK_SOFT_TIME_LIMIT = 270
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Must exceed the longest task or ETA/countdown, otherwise tasks are redelivered.
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 3600}
CELERY_TIMEZONE = "UTC"
CELERY_BEAT_SCHEDULE: dict[str, Any] = {
    "purge-expired-phone-records": {"task": "phonelog.purge_expired", "schedule": 24 * 3600.0},
    "purge-idempotency-keys": {"task": "common.purge_idempotency_keys", "schedule": 24 * 3600.0},
    "agent-recover-workflows": {"task": "agent.recover", "schedule": 60.0},
    "agent-expire-approvals": {"task": "approvals.expire", "schedule": 60.0},
    "mailbox-sync-due": {"task": "mailbox.sync_due", "schedule": 60.0},
    "calendar-sync-due": {"task": "scheduling.sync_due", "schedule": 60.0},
    "events-reconcile": {"task": "events.reconcile", "schedule": 60.0},
    "events-calendar-reminders": {"task": "events.scan_calendar", "schedule": 60.0},
    "events-purge": {"task": "events.purge", "schedule": 24 * 3600.0},
    "notifications-recover": {"task": "notifications.recover", "schedule": 60.0},
    "advisor-refresh": {"task": "advisor.refresh_all", "schedule": 24 * 3600.0},
    "advisor-evaluate": {"task": "advisor.evaluate_due", "schedule": 6 * 3600.0},
    "social-recover": {"task": "social.recover", "schedule": 60.0},
    "social-reconcile": {"task": "social.reconcile", "schedule": 300.0},
    "social-metrics": {"task": "social.refresh_metrics", "schedule": 6 * 3600.0},
}

# Phone activity (Phase 4). Numbers are never stored; only a keyed hash of the normalized number.
# Sealing keys for OAuth tokens and mail subjects: "id:base64key,id:base64key" (first encrypts).
# Generate with `python -c "from apps.common.secretbox import generate_key; print(generate_key())"`.
FIELD_ENCRYPTION_KEYS = env_str("FIELD_ENCRYPTION_KEYS", "")

# Google OAuth (Phase 6). Unset means the connect endpoint answers 503 provider_not_configured.
GOOGLE_OAUTH_CLIENT_ID = env_str("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = env_str("GOOGLE_OAUTH_CLIENT_SECRET", "")
GOOGLE_OAUTH_REDIRECT_URI = env_str("GOOGLE_OAUTH_REDIRECT_URI", "")
OAUTH_POST_CONNECT_URL = env_str("OAUTH_POST_CONNECT_URL", "")
OAUTH_STATE_TTL_SECONDS = 600

# Social publishing (Facebook Page via the Graph API; ADR-017). Unset means "not configured".
META_APP_ID = env_str("META_APP_ID", "")
META_APP_SECRET = env_str("META_APP_SECRET", "")
META_REDIRECT_URI = env_str("META_REDIRECT_URI", "")
SOCIAL_POST_CONNECT_URL = env_str("SOCIAL_POST_CONNECT_URL", "")
META_GRAPH_VERSION = env_str("META_GRAPH_VERSION", "v26.0")
SOCIAL_MAX_POSTS_PER_DAY = 10
SOCIAL_APPROVAL_TTL_SECONDS = 24 * 3600
SOCIAL_PUBLISH_LEASE_SECONDS = 90
SOCIAL_RECONCILE_GRACE_SECONDS = 600
SOCIAL_METRICS_MIN_INTERVAL_SECONDS = 6 * 3600
MAIL_INITIAL_SYNC_MAX = 200
MAIL_SYNC_MAX_MESSAGES_PER_RUN = 500
MAIL_SYNC_INTERVAL_SECONDS = 300
MAIL_MANUAL_SYNC_MIN_INTERVAL_SECONDS = 60
MAIL_BODY_MAX_CHARS = 20000

# Notifications (Phase 8). Unset FCM values mean deliveries fail visibly as provider_not_configured.
FCM_PROJECT_ID = env_str("FCM_PROJECT_ID", "")
FCM_SERVICE_ACCOUNT_JSON = env_str("FCM_SERVICE_ACCOUNT_JSON", "")  # the key file's JSON, a secret
WEBHOOK_SHARED_SECRET = env_str("WEBHOOK_SHARED_SECRET", "")  # Pub/Sub push endpoint token
NOTIFICATION_GROUP_WINDOW_SECONDS = 600
NOTIFICATION_MAX_ATTEMPTS = 6
NOTIFICATION_LEASE_SECONDS = 120
CALENDAR_REMINDER_MINUTES = 15
EVENT_RETENTION_DAYS = 90

# Calendar (Phase 7). Each sync lists a window of occurrences; see ADR-013.
CALENDAR_SYNC_PAST_DAYS = 14
CALENDAR_SYNC_FUTURE_DAYS = 90
CALENDAR_SYNC_INTERVAL_SECONDS = 300
CALENDAR_SYNC_MAX_EVENTS = 2000
CALENDAR_MAX_RANGE_DAYS = 92

# PHONE_HASH_KEY should be its own secret; it falls back to the Django secret key.
PHONE_HASH_KEY = env_str("PHONE_HASH_KEY", "") or SECRET_KEY
# Exact sender ids (case-insensitive) whose SMS may be parsed as financial messages.
PHONE_FINANCIAL_SENDERS = env_list("PHONE_FINANCIAL_SENDERS", ["MPESA"])
PHONE_DEFAULT_COUNTRY_CODE = env_str("PHONE_DEFAULT_COUNTRY_CODE", "254")
PHONE_MAX_BATCH = env_int("PHONE_MAX_BATCH", 500)

# Agent (Phase 5). Every limit here bounds cost or blast radius (threat T20).
# Provider "none" means no LLM is configured: workflows fail with a visible reason instead of
# guessing. Use "anthropic" in production with ANTHROPIC_API_KEY set.
AGENT_LLM_PROVIDER = env_str("AGENT_LLM_PROVIDER", "none")
ANTHROPIC_API_KEY = env_str("ANTHROPIC_API_KEY", "")
ANTHROPIC_BASE_URL = env_str("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
AGENT_MODEL_LARGE = env_str("AGENT_MODEL_LARGE", "claude-sonnet-5-5")
AGENT_MODEL_SMALL = env_str("AGENT_MODEL_SMALL", "claude-haiku-5-5")
AGENT_MAX_LLM_TURNS = env_int("AGENT_MAX_LLM_TURNS", 8)
AGENT_MAX_TOKENS_PER_WORKFLOW = env_int("AGENT_MAX_TOKENS_PER_WORKFLOW", 40_000)
AGENT_DAILY_TOKEN_CAP = env_int("AGENT_DAILY_TOKEN_CAP", 400_000)
AGENT_WORKFLOW_DEADLINE_SECONDS = env_int("AGENT_WORKFLOW_DEADLINE_SECONDS", 120)
AGENT_LLM_TIMEOUT_SECONDS = env_int("AGENT_LLM_TIMEOUT_SECONDS", 45)
AGENT_LLM_MAX_OUTPUT_TOKENS = env_int("AGENT_LLM_MAX_OUTPUT_TOKENS", 1500)
AGENT_MAX_REPAIRS = env_int("AGENT_MAX_REPAIRS", 1)
AGENT_APPROVAL_TTL_SECONDS = env_int("AGENT_APPROVAL_TTL_SECONDS", 900)
AGENT_LEASE_SECONDS = env_int("AGENT_LEASE_SECONDS", 90)
AGENT_HISTORY_MESSAGES = env_int("AGENT_HISTORY_MESSAGES", 20)
AGENT_MAX_USER_MESSAGE_CHARS = env_int("AGENT_MAX_USER_MESSAGE_CHARS", 4000)

# Number of reverse proxies in front of the app that append to X-Forwarded-For.
# 0 means trust REMOTE_ADDR only (never trust a client-supplied header).
TRUSTED_PROXY_COUNT = env_int("TRUSTED_PROXY_COUNT", 0)

LOG_LEVEL = env_str("LOG_LEVEL", "INFO")
LOG_JSON = env_bool("LOG_JSON", True)
LOGGING = build_logging_config(json_logs=LOG_JSON, level=LOG_LEVEL)
