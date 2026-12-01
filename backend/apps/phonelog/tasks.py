from celery import shared_task

from . import retention


@shared_task(name="phonelog.purge_expired")
def purge_expired_phone_records() -> dict[str, int]:
    """Daily: delete phone records older than each device's retention window."""
    return retention.purge_expired()
