"""Send persisted delivery identifiers through Celery transport."""

from uuid import UUID

from app.worker.celery_app import celery_app


def enqueue_delivery(delivery_id: UUID, lease_token: UUID | None = None) -> None:
    """Queue one database-backed delivery, carrying a lease token when claimed."""
    args = [str(delivery_id)]
    if lease_token is not None:
        args.append(str(lease_token))
    celery_app.send_task(
        "deliveries.deliver",
        args=args,
        queue="webhooks",
    )
