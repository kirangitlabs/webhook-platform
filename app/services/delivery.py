"""Process one persisted webhook delivery attempt."""

import hashlib
import hmac
import json
import logging
import time
from uuid import UUID

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.endpoint_secrets import decrypt_endpoint_secret
from app.core.time import utc_now
from app.db.session import SessionLocal
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event

logger = logging.getLogger(__name__)
# httpx logs full request URLs at INFO, which can expose tokenized receiver URLs.
logging.getLogger("httpx").setLevel(logging.WARNING)
_HTTP_TIMEOUT = httpx.Timeout(connect=3.0, read=10.0, write=5.0, pool=3.0)


def process_delivery(delivery_id: UUID) -> str:
    """Send one signed POST for a pending row and persist its attempt outcome."""
    with SessionLocal() as db:
        delivery, endpoint, event = _load_delivery_for_update(db, delivery_id)
        if delivery is None:
            logger.warning("delivery_not_found delivery_id=%s", delivery_id)
            return "not_found"
        if delivery.status != "pending":
            logger.info(
                "delivery_task_skipped delivery_id=%s delivery_status=%s",
                delivery_id,
                delivery.status,
            )
            return delivery.status

        # Fail before claiming or recording an attempt if stored data cannot be prepared.
        secret = decrypt_endpoint_secret(endpoint.signing_secret_encrypted, endpoint.id)
        body = json.dumps(
            event.payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        attempt_number = (
            int(
                db.scalar(
                    select(func.coalesce(func.max(DeliveryAttempt.attempt_number), 0)).where(
                        DeliveryAttempt.delivery_id == delivery.id
                    )
                )
                or 0
            )
            + 1
        )
        attempt = DeliveryAttempt(
            delivery_id=delivery.id,
            attempt_number=attempt_number,
            started_at=utc_now(),
            outcome="in_progress",
        )
        # This status is the claim: a duplicate Celery message will see retrying and skip.
        delivery.status = "retrying"
        db.add(attempt)
        db.commit()

        timestamp = str(int(time.time()))
        signature = hmac.new(
            secret.encode("utf-8"),
            timestamp.encode("ascii") + b"." + body,
            hashlib.sha256,
        ).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Signature": f"t={timestamp},v1={signature}",
        }
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=_HTTP_TIMEOUT) as client:
                with client.stream("POST", endpoint.url, content=body, headers=headers) as response:
                    response_status_code = response.status_code
        except httpx.HTTPError as exc:
            duration_ms = (time.perf_counter() - started) * 1000
            error_category = _error_category(exc)
            attempt.completed_at = utc_now()
            attempt.response_duration_ms = duration_ms
            attempt.error_category = error_category
            attempt.error_message = error_category
            attempt.outcome = "network_error"
            delivery.status = "retrying"
            db.commit()
            logger.warning(
                "delivery_http_error delivery_id=%s error_category=%s",
                delivery_id,
                error_category,
            )
            return delivery.status

        duration_ms = (time.perf_counter() - started) * 1000
        succeeded = 200 <= response_status_code < 300
        attempt.completed_at = utc_now()
        attempt.response_status_code = response_status_code
        attempt.response_duration_ms = duration_ms
        attempt.outcome = "succeeded" if succeeded else "http_error"
        if not succeeded:
            attempt.error_category = "http_error"
            attempt.error_message = f"HTTP status {response_status_code}"
        delivery.status = "succeeded" if succeeded else "retrying"
        # A database failure here propagates; the task cannot report success without its log.
        db.commit()
        logger.info(
            "delivery_http_result delivery_id=%s status_code=%d delivery_status=%s",
            delivery_id,
            response_status_code,
            delivery.status,
        )
        return delivery.status


def _load_delivery_for_update(
    db: Session, delivery_id: UUID
) -> tuple[Delivery | None, Endpoint | None, Event | None]:
    query = (
        select(Delivery, Endpoint, Event)
        .join(Endpoint, Endpoint.id == Delivery.endpoint_id)
        .join(Event, Event.id == Delivery.event_id)
        .where(
            Delivery.id == delivery_id,
            Delivery.user_id == Endpoint.user_id,
            Delivery.user_id == Event.user_id,
        )
        .with_for_update(of=Delivery)
    )
    row = db.execute(query).one_or_none()
    return row if row is not None else (None, None, None)


def _error_category(error: httpx.HTTPError) -> str:
    if isinstance(error, httpx.TimeoutException):
        return "timeout"
    if isinstance(error, httpx.ConnectError):
        return "connection_error"
    return "request_error"
