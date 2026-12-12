"""Send persisted delivery identifiers through Celery transport."""

from uuid import UUID

from app.worker.celery_app import celery_app


def enqueue_delivery(delivery_id: UUID) -> None:
    """Queue one database-backed delivery on the webhook worker queue."""
    celery_app.send_task(
        "deliveries.deliver",
        args=[str(delivery_id)],
        queue="webhooks",
    )
