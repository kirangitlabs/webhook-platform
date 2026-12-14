"""PostgreSQL-backed delivery attempt and retry state tests."""

import socket
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
import respx
from app.core.time import utc_now
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.services.delivery import process_delivery
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.integration.helpers import create_authenticated_user

RECEIVER_URL = "https://receiver.example.test/tokenized-receiver"


@pytest.fixture(autouse=True)
def public_mock_receiver_dns(monkeypatch):
    original_getaddrinfo = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        if host.endswith(".example.test"):
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", port))]
        return original_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


def _create_pending_delivery(client, db_session: Session, email: str):
    _user_id, token = create_authenticated_user(client, email)
    auth = {"Authorization": f"Bearer {token}"}
    endpoint_response = client.post(
        "/v1/endpoints",
        headers=auth,
        json={
            "url": RECEIVER_URL,
            "event_types": ["order.created"],
        },
    )
    assert endpoint_response.status_code == 201, endpoint_response.text
    response = client.post(
        "/v1/events",
        headers=auth,
        json={"event_type": "order.created", "payload": {"order_id": "sensitive-order-value"}},
    )
    assert response.status_code == 202, response.text
    delivery = db_session.scalar(select(Delivery))
    assert delivery is not None
    return delivery, endpoint_response.json()["signing_secret"]


def _session_factory(db_connection) -> Callable[[], Session]:
    def create_session() -> Session:
        return Session(
            bind=db_connection,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )

    return create_session


@pytest.mark.parametrize(
    ("status_code", "expected_status", "expected_outcome"),
    [
        (200, "succeeded", "succeeded"),
        (422, "dead", "http_error"),
        (301, "dead", "http_error"),
        (408, "retrying", "http_error"),
        (429, "retrying", "http_error"),
        (503, "retrying", "http_error"),
    ],
)
def test_http_responses_persist_attempt_and_retry_state(
    db_client,
    db_connection,
    db_session,
    monkeypatch,
    caplog,
    status_code: int,
    expected_status: str,
    expected_outcome: str,
) -> None:
    delivery, signing_secret = _create_pending_delivery(
        db_client, db_session, f"attempt-http-{status_code}@example.com"
    )
    monkeypatch.setattr("app.services.delivery.SessionLocal", _session_factory(db_connection))
    fixed_now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    monkeypatch.setattr("app.services.delivery.utc_now", lambda: fixed_now)
    monkeypatch.setattr("app.services.delivery.random.uniform", lambda low, _high: low)
    headers = {"Retry-After": "60"} if status_code == 429 else {}

    with respx.mock(assert_all_called=True) as router:
        router.post(RECEIVER_URL).mock(return_value=httpx.Response(status_code, headers=headers))
        result = process_delivery(delivery.id)

    db_session.refresh(delivery)
    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery.id)
    )
    assert result == expected_status
    assert delivery.status == expected_status
    assert delivery.lease_token is None
    assert delivery.lease_expires_at is None
    assert attempt is not None
    assert attempt.delivery_id == delivery.id
    assert attempt.delivery.id == delivery.id
    assert [record.attempt_number for record in delivery.attempts] == [1]
    assert attempt.attempt_number == 1
    assert attempt.started_at.tzinfo is not None
    assert attempt.completed_at is not None and attempt.completed_at.tzinfo is not None
    assert attempt.response_status_code == status_code
    assert attempt.response_duration_ms is not None and attempt.response_duration_ms >= 0
    assert attempt.outcome == expected_outcome
    if status_code >= 300:
        assert attempt.error_message == f"HTTP status {status_code}"
    else:
        assert attempt.error_message is None
    if expected_status == "retrying":
        assert delivery.next_attempt_at is not None and delivery.next_attempt_at > fixed_now
        if status_code == 429:
            assert delivery.next_attempt_at == fixed_now + timedelta(seconds=60)
    else:
        assert delivery.next_attempt_at is None
    assert signing_secret not in caplog.text
    assert "sensitive-order-value" not in caplog.text
    assert RECEIVER_URL not in caplog.text


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (httpx.ConnectError("sensitive connection detail"), "connection_error"),
        (httpx.ReadTimeout("sensitive timeout detail"), "timeout"),
    ],
)
def test_network_errors_persist_safe_retry_details(
    db_client, db_connection, db_session, monkeypatch, caplog, error, category
) -> None:
    delivery, signing_secret = _create_pending_delivery(
        db_client, db_session, f"attempt-network-{category}@example.com"
    )
    monkeypatch.setattr("app.services.delivery.SessionLocal", _session_factory(db_connection))
    with respx.mock(assert_all_called=True) as router:
        router.post(RECEIVER_URL).mock(side_effect=error)
        result = process_delivery(delivery.id)

    db_session.refresh(delivery)
    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery.id)
    )
    assert result == "retrying"
    assert delivery.status == "retrying"
    assert delivery.next_attempt_at is not None and delivery.next_attempt_at > utc_now()
    assert attempt is not None
    assert attempt.response_status_code is None
    assert attempt.response_duration_ms is not None and attempt.response_duration_ms >= 0
    assert attempt.error_category == category
    assert attempt.error_message == category
    assert attempt.outcome == "network_error"
    assert signing_secret not in caplog.text
    assert "sensitive-order-value" not in caplog.text
    assert "sensitive connection detail" not in caplog.text
    assert "sensitive timeout detail" not in caplog.text
    assert RECEIVER_URL not in caplog.text


def test_due_retry_is_attempted_once_with_incremented_number(
    db_client, db_connection, db_session, monkeypatch
) -> None:
    delivery, _signing_secret = _create_pending_delivery(
        db_client, db_session, "attempt-numbering@example.com"
    )
    monkeypatch.setattr("app.services.delivery.SessionLocal", _session_factory(db_connection))

    with respx.mock(assert_all_called=True) as router:
        route = router.post(RECEIVER_URL).mock(
            side_effect=[httpx.Response(503), httpx.Response(200)]
        )
        assert process_delivery(delivery.id) == "retrying"
        assert process_delivery(delivery.id) == "retrying"
        assert route.call_count == 1

        db_session.refresh(delivery)
        delivery.next_attempt_at = utc_now() - timedelta(seconds=1)
        db_session.flush()
        assert process_delivery(delivery.id) == "succeeded"
        assert route.call_count == 2

    attempts = db_session.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.delivery_id == delivery.id)
        .order_by(DeliveryAttempt.attempt_number)
    ).all()
    assert [attempt.attempt_number for attempt in attempts] == [1, 2]
    assert [attempt.outcome for attempt in attempts] == ["http_error", "succeeded"]


def test_eighth_failed_attempt_transitions_to_dead_without_ninth_attempt(
    db_client, db_connection, db_session, monkeypatch
) -> None:
    delivery, _signing_secret = _create_pending_delivery(
        db_client, db_session, "attempt-limit@example.com"
    )
    previous = utc_now() - timedelta(minutes=10)
    db_session.add_all(
        [
            DeliveryAttempt(
                delivery_id=delivery.id,
                attempt_number=attempt_number,
                started_at=previous,
                completed_at=previous,
                outcome="http_error",
                response_status_code=503,
            )
            for attempt_number in range(1, 8)
        ]
    )
    delivery.status = "retrying"
    delivery.next_attempt_at = previous
    db_session.flush()
    monkeypatch.setattr("app.services.delivery.SessionLocal", _session_factory(db_connection))

    with respx.mock(assert_all_called=True) as router:
        route = router.post(RECEIVER_URL).mock(return_value=httpx.Response(503))
        assert process_delivery(delivery.id) == "dead"
        assert process_delivery(delivery.id) == "dead"

    db_session.refresh(delivery)
    attempts = db_session.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.delivery_id == delivery.id)
        .order_by(DeliveryAttempt.attempt_number)
    ).all()
    assert route.call_count == 1
    assert delivery.status == "dead"
    assert delivery.next_attempt_at is None
    assert [attempt.attempt_number for attempt in attempts] == list(range(1, 9))
    assert attempts[-1].outcome == "http_error"


def test_replaced_lease_token_fences_stale_worker_completion(
    db_client, db_connection, db_session, monkeypatch
) -> None:
    delivery, _signing_secret = _create_pending_delivery(
        db_client, db_session, "stale-worker@example.com"
    )
    monkeypatch.setattr("app.services.delivery.SessionLocal", _session_factory(db_connection))

    def replace_claim(_request):
        db_session.refresh(delivery)
        delivery.lease_token = uuid4()
        delivery.lease_expires_at = utc_now() + timedelta(minutes=1)
        db_session.flush()
        return httpx.Response(200)

    with respx.mock(assert_all_called=True) as router:
        router.post(RECEIVER_URL).mock(side_effect=replace_claim)
        assert process_delivery(delivery.id) == "stale"

    db_session.refresh(delivery)
    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery.id)
    )
    assert delivery.status == "retrying"
    assert delivery.lease_token is not None
    assert attempt is not None
    assert attempt.outcome == "stale_worker"
    assert attempt.response_status_code == 200
