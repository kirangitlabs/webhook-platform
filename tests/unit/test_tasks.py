"""Celery task tests."""

from app.worker.tasks import system_ping


def test_system_ping_returns_pong() -> None:
    assert system_ping() == "pong"
