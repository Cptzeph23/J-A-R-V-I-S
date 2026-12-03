"""Registry of every endpoint that serves owner-scoped data.

Adding an `OwnedModel` without registering it here fails `test_idor_harness.py`, so a new
model cannot ship without a declared cross-owner test. Each `OwnedEndpoint` names a URL
template (`{id}` is the object's primary key), the HTTP methods to attack, and a factory
that creates one instance for a given owner.

For a model with no API surface yet, register `NoEndpoint("reason")`: the reason is
reviewed and must be revisited when an endpoint is added.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from apps.accounts.models import User
from apps.finance.models import Budget, CategoryRule, ImportBatch
from tests.agent_fixtures import pending_approval, start
from tests.factories import (
    CategoryFactory,
    DeviceFactory,
    FinancialAccountFactory,
    TransactionFactory,
)
from tests.mail_fixtures import connect_for_idor
from tests.social_fixtures import connect_for_idor as connect_social_for_idor


def _recommendation(owner: User) -> Any:
    from apps.advisor.models import Recommendation

    return Recommendation.objects.create(
        owner=owner,
        kind="review_recurring",
        dedupe_key="idor",
        title="t",
        summary="s",
        currency="KES",
        estimated_monthly_minor=1,
        payload={
            k: [1]
            for k in ("data", "assumptions", "impact", "tradeoffs", "uncertainty", "tracking")
        },
    )


def _social_post(owner: User) -> Any:
    from apps.social.services import posts

    connect_social_for_idor(owner)
    return posts.create_draft(owner, text="idor probe")


def _notification(owner: User) -> Any:
    from apps.notifications.models import Notification

    return Notification.objects.create(
        owner=owner,
        category="system",
        priority="normal",
        title="t",
        body="b",
        group_key="idor",
        state="dispatched",
    )


@dataclass(frozen=True)
class OwnedEndpoint:
    url: str
    methods: tuple[str, ...]
    create: Callable[[User], Any]
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NoEndpoint:
    reason: str


REGISTRY: dict[str, list[OwnedEndpoint] | NoEndpoint] = {
    "accounts.MfaCredential": NoEndpoint(
        "Singleton per owner reached at /auth/mfa/* with no id in any URL; the owner always comes "
        "from the token, so there is no foreign id to probe. Covered by test_mfa_api.py."
    ),
    "accounts.MfaRecoveryCode": NoEndpoint(
        "Never addressed by id; codes are submitted as values and matched only within the caller's "
        "own rows. Covered by test_mfa_service.py."
    ),
    "devices.Device": [
        OwnedEndpoint(
            url="/api/v1/devices/{id}",
            methods=("patch", "delete"),
            create=lambda owner: DeviceFactory(owner=owner),
            payload={"name": "hijacked"},
        )
    ],
    "devices.RefreshToken": NoEndpoint(
        "Never exposed through the API; reachable only via the auth service by token hash."
    ),
    "finance.FinancialAccount": [
        OwnedEndpoint(
            url="/api/v1/finance/accounts/{id}",
            methods=("get", "patch"),
            create=lambda owner: FinancialAccountFactory(owner=owner),
            payload={"name": "hijacked"},
        )
    ],
    "finance.Category": [
        OwnedEndpoint(
            url="/api/v1/finance/categories/{id}",
            methods=("patch",),
            create=lambda owner: CategoryFactory(owner=owner),
            payload={"name": "hijacked"},
        )
    ],
    "finance.Budget": [
        OwnedEndpoint(
            url="/api/v1/finance/budgets/{id}",
            methods=("patch", "delete"),
            create=lambda owner: Budget.objects.create(
                owner=owner, limit_minor=1000, currency="KES"
            ),
            payload={"limit_minor": 5},
        )
    ],
    "advisor.Recommendation": [
        OwnedEndpoint(
            url="/api/v1/advisor/recommendations/{id}/accept",
            methods=("post",),
            create=_recommendation,
        ),
        OwnedEndpoint(
            url="/api/v1/advisor/recommendations/{id}/reject",
            methods=("post",),
            create=_recommendation,
            payload={"reason": "other"},
        ),
    ],
    "social.SocialPost": [
        OwnedEndpoint(
            url="/api/v1/social/posts/{id}",
            methods=("get", "patch"),
            create=_social_post,
            payload={"text": "hijacked"},
        ),
        OwnedEndpoint(
            url="/api/v1/social/posts/{id}/approve",
            methods=("post",),
            create=_social_post,
            payload={"content_sha256": "0" * 64, "confirmation": "tap"},
        ),
        *(
            OwnedEndpoint(
                url=f"/api/v1/social/posts/{{id}}/{action}", methods=("post",), create=_social_post
            )
            for action in ("publish", "cancel", "reconcile")
        ),
        OwnedEndpoint(
            url="/api/v1/social/posts/{id}/resolve",
            methods=("post",),
            create=_social_post,
            payload={"outcome": "published"},
        ),
    ],
    "social.SocialAccount": NoEndpoint(
        "Singleton per owner reached at /social/account with no id; the owner comes from the "
        "token, so there is no foreign id to probe. Covered by test_api.py."
    ),
    "social.ConnectState": NoEndpoint(
        "Never exposed by id. Candidates are listed for the caller only and the callback is "
        "bound to a single-use state hash; covered in test_accounts.py and test_api.py."
    ),
    "social.PostMetric": NoEndpoint(
        "Read only through the owner-scoped analytics summary, never by id; covered in "
        "test_metrics.py."
    ),
    "finance.CategoryRule": [
        OwnedEndpoint(
            url="/api/v1/finance/category-rules/{id}",
            methods=("delete",),
            create=lambda owner: CategoryRule.objects.create(
                owner=owner,
                match_type="contains",
                pattern="shell",
                category=CategoryFactory(owner=owner),
            ),
        )
    ],
    "finance.Merchant": NoEndpoint(
        "Listed only through the owner-scoped collection endpoint; there is no per-id route."
    ),
    "finance.AccountingPolicy": NoEndpoint(
        "A singleton addressed by the caller's identity, never by id; covered by API tests."
    ),
    "finance.ImportBatch": [
        OwnedEndpoint(
            url="/api/v1/finance/imports/{id}",
            methods=("get",),
            create=lambda owner: ImportBatch.objects.create(
                owner=owner,
                account=FinancialAccountFactory(owner=owner),
                source="csv",
                policy="partial",
                status="completed",
            ),
        )
    ],
    "finance.Transaction": [
        OwnedEndpoint(
            url="/api/v1/finance/transactions/{id}",
            methods=("get", "patch", "delete"),
            create=lambda owner: TransactionFactory(owner=owner),
            payload={"description": "hijacked"},
        )
    ],
    "conversations.Conversation": [
        OwnedEndpoint(
            url="/api/v1/agent/conversations/{id}",
            methods=("get",),
            create=lambda owner: start(owner).conversation,
        ),
        OwnedEndpoint(
            url="/api/v1/agent/conversations/{id}/messages",
            methods=("get",),
            create=lambda owner: start(owner).conversation,
        ),
    ],
    "conversations.Message": NoEndpoint(
        "Listed only through the owner-scoped conversation messages endpoint, which is attacked "
        "above with a foreign conversation id; there is no per-message route."
    ),
    "workflows.Workflow": [
        OwnedEndpoint(
            url="/api/v1/agent/workflows/{id}",
            methods=("get",),
            create=lambda owner: start(owner),
        ),
        OwnedEndpoint(
            url="/api/v1/agent/workflows/{id}/cancel",
            methods=("post",),
            create=lambda owner: start(owner),
        ),
    ],
    "workflows.WorkflowStep": NoEndpoint(
        "Returned only nested inside the owner-scoped workflow detail; no per-step route."
    ),
    "approvals.Approval": [
        OwnedEndpoint(
            url="/api/v1/agent/approvals/{id}",
            methods=("get",),
            create=pending_approval,
        ),
        OwnedEndpoint(
            url="/api/v1/agent/approvals/{id}/decision",
            methods=("post",),
            create=pending_approval,
            payload={"decision": "reject"},
        ),
    ],
    "agent.ToolInvocation": NoEndpoint(
        "Internal idempotency ledger for tool execution; never exposed through the API."
    ),
    "agent.AgentSettings": NoEndpoint(
        "A singleton addressed by the caller's identity (GET/PUT /agent/settings), never by id; "
        "tested in apps/agent/tests/test_api.py."
    ),
    "integrations.Integration": [
        OwnedEndpoint(
            url="/api/v1/integrations/{id}",
            methods=("get", "delete"),
            create=connect_for_idor,
        ),
        OwnedEndpoint(
            url="/api/v1/integrations/{id}/sync",
            methods=("post",),
            create=connect_for_idor,
        ),
    ],
    "integrations.OAuthCredential": NoEndpoint(
        "Sealed tokens are never exposed; the integration endpoints are attacked above."
    ),
    "integrations.OAuthState": NoEndpoint(
        "Single-use authorization state with no route; it is looked up by the hash of a secret "
        "value in the callback and tested in apps/integrations/tests/test_oauth_flow.py."
    ),
    "mailbox.MailMessage": NoEndpoint(
        "Only listed through GET /mail/messages, which is owner scoped and tested with two owners "
        "in apps/mailbox/tests/test_api.py; there is no per-message route."
    ),
    "scheduling.CalendarEvent": NoEndpoint(
        "Only listed through GET /calendar/events and /calendar/summary, which are owner "
        "scoped and "
        "tested with two owners in apps/scheduling/tests/test_api.py; writes go through agent "
        "tools whose owner scoping is tested in apps/scheduling/tests/test_services.py."
    ),
    "events.Event": NoEndpoint(
        "Internal event log written by services and the webhook; never exposed through the API. "
        "Owner scoping is tested in apps/events/tests/test_services.py."
    ),
    "notifications.Notification": [
        OwnedEndpoint(
            url="/api/v1/notifications/{id}/ack",
            methods=("post",),
            create=_notification,
        ),
    ],
    "notifications.NotificationDelivery": NoEndpoint(
        "Per-device delivery attempts are internal and never listed or addressed by id; the "
        "notification ack route is attacked above."
    ),
    "notifications.NotificationPreference": NoEndpoint(
        "Addressed only as a whole through GET/PUT /notification-preferences by the caller's "
        "identity; tested with two owners in apps/notifications/tests/test_api.py."
    ),
    "notifications.NotificationSettings": NoEndpoint(
        "A singleton addressed by the caller's identity through /notification-preferences, never "
        "by id; tested in apps/notifications/tests/test_api.py."
    ),
    "common.IdempotencyKey": NoEndpoint(
        "Internal replay cache keyed by owner, endpoint and key; never exposed through the API."
    ),
    "phonelog.CallRecord": NoEndpoint(
        "No per-id route; written by the collector batch endpoint and read only as owner-scoped "
        "aggregates. Cross-owner isolation is tested in apps/phonelog/tests/test_api.py."
    ),
    "phonelog.MessageRecord": NoEndpoint(
        "No per-id route; metadata is written by the collector batch endpoint and read only as "
        "owner-scoped counts. Cross-owner isolation is tested in apps/phonelog/tests/test_api.py."
    ),
    "phonelog.FinancialSmsRecord": NoEndpoint(
        "No per-id route; created by the financial SMS batch endpoint, never returned to clients. "
        "Cross-owner isolation is tested in apps/phonelog/tests/test_api.py."
    ),
    "phonelog.CollectionSettings": NoEndpoint(
        "Addressed by the calling device's own session, never by id; the settings endpoint cannot "
        "name another device. Tested in apps/phonelog/tests/test_api.py."
    ),
}
