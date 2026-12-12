"""Celery application configured with Redis as transport only."""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()
celery_app = Celery("webhook_platform", broker=settings.redis_url, backend=None)
celery_app.conf.update(
    task_default_queue="webhooks",
    task_routes={"deliveries.deliver": {"queue": "webhooks"}},
    beat_schedule={
        "sweep-due-deliveries": {
            "task": "deliveries.sweep",
            "schedule": 10.0,
            "options": {"queue": "webhooks"},
        }
    },
    task_serializer="json",
    accept_content=["json"],
    timezone=settings.celery_timezone,
    enable_utc=True,
    task_ignore_result=True,
)
celery_app.autodiscover_tasks(["app.worker"], force=True)
