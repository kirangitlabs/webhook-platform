"""Celery task entry points."""

from uuid import UUID

from app.services.delivery import process_delivery
from app.worker.celery_app import celery_app


@celery_app.task(name="system.ping")
def system_ping() -> str:
    """Verify that the worker can execute a task."""
    return "pong"


@celery_app.task(name="deliveries.deliver")
def deliver_webhook(delivery_id: str) -> str:
    """Process one persisted delivery identified by its UUID."""
    return process_delivery(UUID(delivery_id))
