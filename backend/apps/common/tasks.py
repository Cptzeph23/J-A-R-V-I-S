from celery import shared_task


@shared_task(name="common.ping")
def ping() -> str:
    """Diagnostic task used to verify worker wiring end to end."""
    return "pong"


@shared_task(name="common.purge_idempotency_keys")
def purge_idempotency_keys() -> int:
    """Daily: drop expired Idempotency-Key rows (24 h TTL)."""
    from .idempotency import purge_expired

    return purge_expired()
