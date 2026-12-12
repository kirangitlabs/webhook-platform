"""Celery task tests."""

from unittest.mock import Mock
from uuid import uuid4

from app.services.dispatch import enqueue_delivery
from app.worker.celery_app import celery_app
from app.worker.tasks import deliver_webhook, sweep_deliveries, system_ping


def test_system_ping_returns_pong() -> None:
    assert system_ping() == "pong"


def test_delivery_task_is_registered_and_routed_to_webhooks() -> None:
    assert "deliveries.deliver" in celery_app.tasks
    assert celery_app.conf.task_routes[deliver_webhook.name] == {"queue": "webhooks"}
    assert "deliveries.sweep" in celery_app.tasks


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


def test_delivery_dispatch_includes_lease_token_when_claimed(monkeypatch) -> None:
    send_task = Mock()
    monkeypatch.setattr(celery_app, "send_task", send_task)
    delivery_id = uuid4()
    lease_token = uuid4()

    enqueue_delivery(delivery_id, lease_token)

    send_task.assert_called_once_with(
        "deliveries.deliver",
        args=[str(delivery_id), str(lease_token)],
        queue="webhooks",
    )


def test_delivery_task_passes_lease_token_to_service(monkeypatch) -> None:
    process = Mock(return_value="succeeded")
    monkeypatch.setattr("app.worker.tasks.process_delivery", process)
    delivery_id = uuid4()
    lease_token = uuid4()

    assert deliver_webhook.run(str(delivery_id), str(lease_token)) == "succeeded"
    process.assert_called_once_with(delivery_id, lease_token)


def test_sweeper_task_invokes_sweep_service(monkeypatch) -> None:
    sweep = Mock(return_value={"claimed": 0, "dispatched": 0, "failed": 0})
    monkeypatch.setattr("app.worker.tasks.sweep_due_deliveries", sweep)

    assert sweep_deliveries.run() == {"claimed": 0, "dispatched": 0, "failed": 0}
    sweep.assert_called_once_with()


def test_beat_schedules_sweeper_every_ten_seconds_on_webhooks_queue() -> None:
    entry = celery_app.conf.beat_schedule["sweep-due-deliveries"]

    assert entry["task"] == "deliveries.sweep"
    assert entry["schedule"] == 10.0
    assert entry["options"]["queue"] == "webhooks"
    assert sweep_deliveries.name == "deliveries.sweep"
