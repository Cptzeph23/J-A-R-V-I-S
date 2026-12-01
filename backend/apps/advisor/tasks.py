"""Background jobs. Both are idempotent: running one twice changes nothing the second time."""

from __future__ import annotations

from celery import shared_task
from django.utils import timezone

from apps.accounts.models import User
from apps.finance.models import Transaction

from .services import recommendations


@shared_task(name="advisor.refresh_all")
def refresh_all() -> int:
    """Refresh recommendations for every owner who has recorded transactions."""
    now = timezone.now()
    owner_ids = (
        Transaction.objects.filter(deleted_at__isnull=True)
        .values_list("owner_id", flat=True)
        .distinct()
    )
    count = 0
    for owner in User.objects.filter(pk__in=list(owner_ids), is_active=True):
        recommendations.refresh(owner, now=now)
        count += 1
    return count


@shared_task(name="advisor.evaluate_due")
def evaluate_due() -> int:
    return recommendations.evaluate_due(now=timezone.now())
