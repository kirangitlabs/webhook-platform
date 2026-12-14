"""Process one persisted webhook delivery attempt."""

import hashlib
import hmac
import json
import logging
import random
import time
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.endpoint_secrets import decrypt_endpoint_secret
from app.core.time import utc_now
from app.db.session import SessionLocal
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.services.retry_policy import MAX_ATTEMPTS, RetryDecision, decide_retry
from app.services.ssrf import pin_httpx_client, post_with_safe_redirects

logger = logging.getLogger(__name__)
# httpx logs full request URLs at INFO, which can expose tokenized receiver URLs.
logging.getLogger("httpx").setLevel(logging.WARNING)
_HTTP_TIMEOUT = httpx.Timeout(connect=3.0, read=10.0, write=5.0, pool=3.0)
DELIVERY_LEASE_SECONDS = 60
HTTP_REQUEST_BUDGET_SECONDS = 40


def process_delivery(delivery_id: UUID, lease_token: UUID | None = None) -> str:
    """Send one request for a due delivery and persist its state transition."""
    with SessionLocal() as db:
        delivery, endpoint, event = _load_delivery_for_update(db, delivery_id)
        if delivery is None:
            logger.warning("delivery_not_found delivery_id=%s", delivery_id)
            return "not_found"

        database_now = db.scalar(select(func.now()))
        if lease_token is not None and (
            delivery.lease_token != lease_token
            or delivery.lease_expires_at is None
            or delivery.lease_expires_at <= database_now
        ):
            logger.info("delivery_task_stale delivery_id=%s", delivery_id)
            return "stale"
        if delivery.status not in {"pending", "retrying"}:
            logger.info(
                "delivery_task_skipped delivery_id=%s delivery_status=%s",
                delivery_id,
                delivery.status,
            )
            return delivery.status
        if lease_token is None:
            if delivery.next_attempt_at is not None and delivery.next_attempt_at > database_now:
                return delivery.status
            if delivery.lease_token is not None and delivery.lease_expires_at > database_now:
                return delivery.status

        highest_attempt = int(
            db.scalar(
                select(func.coalesce(func.max(DeliveryAttempt.attempt_number), 0)).where(
                    DeliveryAttempt.delivery_id == delivery.id
                )
            )
            or 0
        )
        base = delivery.attempt_base
        attempt_number = max(highest_attempt, base) + 1
        cycle = attempt_number - base
        replay_generation = delivery.replay_count
        if cycle > MAX_ATTEMPTS:
            delivery.status = "dead"
            delivery.next_attempt_at = None
            delivery.lease_token = None
            delivery.lease_expires_at = None
            delivery.updated_at = utc_now()
            db.commit()
            return delivery.status

        # Fail before claiming or recording an attempt if stored data cannot be prepared.
        secret = decrypt_endpoint_secret(endpoint.signing_secret_encrypted, endpoint.id)
        endpoint_url = endpoint.url
        claimed_delivery_id = delivery.id
        body = json.dumps(
            event.payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        now = utc_now()
        claim_started_at = db.scalar(select(func.now()))
        lease_deadline_monotonic = time.monotonic() + DELIVERY_LEASE_SECONDS
        if lease_token is not None and delivery.lease_expires_at <= claim_started_at:
            logger.info("delivery_task_stale delivery_id=%s", delivery_id)
            return "stale"
        claim_token = uuid4()
        attempt = DeliveryAttempt(
            delivery_id=delivery.id,
            attempt_number=attempt_number,
            started_at=now,
            outcome="in_progress",
        )
        # Rotate the dispatch token to an execution token. Duplicate copies of the
        # same task then fail validation while this worker owns the delivery.
        lease_expires_at = claim_started_at + timedelta(seconds=DELIVERY_LEASE_SECONDS)
        delivery.status = "retrying"
        delivery.lease_token = claim_token
        delivery.lease_expires_at = lease_expires_at
        # The indexed due time also makes an abandoned claim eligible after its lease.
        delivery.next_attempt_at = lease_expires_at
        delivery.updated_at = now
        db.add(attempt)
        db.flush()
        attempt_id = attempt.id
        # Persist lease and attempt atomically before making the external request.
        db.commit()

        if not _has_active_lease(db, claimed_delivery_id, claim_token, replay_generation):
            db.execute(
                update(DeliveryAttempt)
                .where(
                    DeliveryAttempt.id == attempt_id,
                    DeliveryAttempt.outcome == "in_progress",
                )
                .values(
                    completed_at=utc_now(),
                    outcome="stale_worker",
                    error_category="stale_worker",
                    error_message="Lease expired before request",
                )
            )
            db.commit()
            return "stale"
        db.commit()
        # Release the checked-out connection as well as the transaction for HTTP.
        db.close()

        timestamp = str(int(time.time()))
        signature = hmac.new(
            secret.encode("utf-8"),
            timestamp.encode("ascii") + b"." + body,
            hashlib.sha256,
        ).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Signature": f"t={timestamp},v1={signature}",
            "X-Webhook-Delivery-Id": str(claimed_delivery_id),
        }
        started = time.perf_counter()
        request_deadline = min(
            time.monotonic() + HTTP_REQUEST_BUDGET_SECONDS,
            lease_deadline_monotonic - 5.0,
        )
        try:
            with httpx.Client(
                timeout=_HTTP_TIMEOUT,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                pin_httpx_client(client, deadline=request_deadline)
                response = post_with_safe_redirects(
                    client,
                    endpoint_url,
                    content=body,
                    headers=headers,
                    deadline=request_deadline,
                    timeout_cap=_HTTP_TIMEOUT,
                )
                response_status_code = response.status_code
                retry_after = response.headers.get("Retry-After")
                response.close()
        except httpx.HTTPError as exc:
            duration_ms = (time.perf_counter() - started) * 1000
            error_category = _error_category(exc)
            completed_at = utc_now()
            decision = decide_retry(
                attempt_number=cycle,
                error_category=error_category,
                now=completed_at,
                uniform=random.uniform,
            )
            status, next_attempt_at = _next_state(decision, completed_at)
            result = _finalize_attempt(
                db=db,
                attempt_id=attempt_id,
                delivery_id=delivery_id,
                claim_token=claim_token,
                replay_generation=replay_generation,
                completed_at=completed_at,
                duration_ms=duration_ms,
                outcome="network_error",
                error_category=error_category,
                error_message=error_category,
                status=status,
                next_attempt_at=next_attempt_at,
            )
            logger.warning(
                "delivery_http_error delivery_id=%s error_category=%s delivery_status=%s",
                delivery_id,
                error_category,
                result,
            )
            return result

        duration_ms = (time.perf_counter() - started) * 1000
        completed_at = utc_now()
        succeeded = 200 <= response_status_code < 300
        if succeeded:
            status, next_attempt_at = "succeeded", None
            outcome, error_category, error_message = "succeeded", None, None
        else:
            decision = decide_retry(
                attempt_number=cycle,
                status_code=response_status_code,
                retry_after=retry_after,
                now=completed_at,
                uniform=random.uniform,
            )
            status, next_attempt_at = _next_state(decision, completed_at)
            outcome = "http_error"
            error_category = "http_error"
            error_message = f"HTTP status {response_status_code}"

        result = _finalize_attempt(
            db=db,
            attempt_id=attempt_id,
            delivery_id=delivery_id,
            claim_token=claim_token,
            replay_generation=replay_generation,
            completed_at=completed_at,
            duration_ms=duration_ms,
            response_status_code=response_status_code,
            outcome=outcome,
            error_category=error_category,
            error_message=error_message,
            status=status,
            next_attempt_at=next_attempt_at,
        )
        logger.info(
            "delivery_http_result delivery_id=%s status_code=%d delivery_status=%s",
            delivery_id,
            response_status_code,
            result,
        )
        return result


def _next_state(decision: RetryDecision, completed_at: datetime) -> tuple[str, datetime | None]:
    if not decision.should_retry:
        return "dead", None
    return "retrying", completed_at + timedelta(seconds=decision.delay_seconds)


def _finalize_attempt(
    *,
    db: Session,
    attempt_id: UUID,
    delivery_id: UUID,
    claim_token: UUID,
    replay_generation: int,
    completed_at: datetime,
    duration_ms: float,
    outcome: str,
    error_category: str | None,
    error_message: str | None,
    status: str,
    next_attempt_at: datetime | None,
    response_status_code: int | None = None,
) -> str:
    # Lock first, then use PostgreSQL's wall clock after any lock wait.
    db.execute(select(Delivery.id).where(Delivery.id == delivery_id).with_for_update()).first()
    result = db.execute(
        update(Delivery)
        .where(
            Delivery.id == delivery_id,
            Delivery.lease_token == claim_token,
            Delivery.replay_count == replay_generation,
            Delivery.lease_expires_at > func.clock_timestamp(),
        )
        .values(
            status=status,
            next_attempt_at=next_attempt_at,
            lease_token=None,
            lease_expires_at=None,
            updated_at=completed_at,
        )
        .execution_options(synchronize_session=False)
    )
    owned = result.rowcount == 1
    attempt_update = db.execute(
        update(DeliveryAttempt)
        .where(
            DeliveryAttempt.id == attempt_id,
            DeliveryAttempt.outcome == "in_progress",
        )
        .values(
            completed_at=completed_at,
            response_status_code=response_status_code,
            response_duration_ms=duration_ms,
            outcome=outcome if owned else "stale_worker",
            error_category=error_category if owned else "stale_worker",
            error_message=error_message if owned else None,
        )
    )
    if owned and attempt_update.rowcount != 1:
        logger.warning("delivery_attempt_already_closed delivery_id=%s", delivery_id)
    db.commit()
    return status if owned else "stale"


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


def _has_active_lease(
    db: Session, delivery_id: UUID, lease_token: UUID, replay_generation: int
) -> bool:
    active = (
        db.scalar(
            select(Delivery.id).where(
                Delivery.id == delivery_id,
                Delivery.lease_token == lease_token,
                Delivery.replay_count == replay_generation,
                Delivery.lease_expires_at > func.clock_timestamp(),
            )
        )
        is not None
    )
    return active


def _error_category(error: httpx.HTTPError) -> str:
    if isinstance(error, httpx.TimeoutException):
        return "timeout"
    if isinstance(error, httpx.ConnectError):
        return "connection_error"
    return "request_error"
