"""Foundation Celery tasks."""

from app.worker.celery_app import celery_app


@celery_app.task(name="system.ping")
def system_ping() -> str:
    """Verify that the worker can execute a task."""
    return "pong"
