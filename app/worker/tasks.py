"""Celery task entry points."""

import logging
from uuid import UUID

from app.services.delivery import process_delivery
from app.services.sweeper import sweep_due_deliveries
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="system.ping")
def system_ping() -> str:
    """Verify that the worker can execute a task."""
    return "pong"


@celery_app.task(name="deliveries.deliver")
def deliver_webhook(delivery_id: str, lease_token: str | None = None) -> str:
    """Process one persisted delivery, validating an optional sweeper lease token."""
    return process_delivery(
        UUID(delivery_id), UUID(lease_token) if lease_token is not None else None
    )


@celery_app.task(name="deliveries.sweep")
def sweep_deliveries() -> dict[str, int]:
    """Claim due deliveries and publish their worker tasks."""
    result = sweep_due_deliveries()
    logger.info(
        "delivery_sweep_finished claimed=%d dispatched=%d failed=%d",
        result["claimed"],
        result["dispatched"],
        result["failed"],
    )
    return result
