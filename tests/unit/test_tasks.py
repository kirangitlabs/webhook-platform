"""Celery task tests."""

from unittest.mock import Mock
from uuid import uuid4

from app.services.dispatch import enqueue_delivery
from app.worker.celery_app import celery_app
from app.worker.tasks import deliver_webhook, system_ping


def test_system_ping_returns_pong() -> None:
    assert system_ping() == "pong"


def test_delivery_task_is_registered_and_routed_to_webhooks() -> None:
    assert "deliveries.deliver" in celery_app.tasks
    assert celery_app.conf.task_routes[deliver_webhook.name] == {"queue": "webhooks"}


def test_delivery_dispatch_sends_task_to_webhooks_queue(monkeypatch) -> None:
    send_task = Mock()
    monkeypatch.setattr(celery_app, "send_task", send_task)
    delivery_id = uuid4()

    enqueue_delivery(delivery_id)

    send_task.assert_called_once_with(
        "deliveries.deliver",
        args=[str(delivery_id)],
        queue="webhooks",
    )
