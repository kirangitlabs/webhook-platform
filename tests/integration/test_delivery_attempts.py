"""PostgreSQL-backed delivery attempt lifecycle tests."""

from collections.abc import Callable

import httpx
import pytest
import respx
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.services.delivery import process_delivery
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.integration.helpers import create_authenticated_user


def _create_pending_delivery(client, db_session: Session, email: str):
    _user_id, token = create_authenticated_user(client, email)
    auth = {"Authorization": f"Bearer {token}"}
    endpoint_response = client.post(
        "/v1/endpoints",
        headers=auth,
        json={
            "url": "https://receiver.example.test/tokenized-receiver",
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
        (422, "retrying", "http_error"),
        (503, "retrying", "http_error"),
    ],
)
def test_http_responses_persist_attempt_details(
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
    receiver_url = "https://receiver.example.test/tokenized-receiver"

    with respx.mock(assert_all_called=True) as router:
        router.post(receiver_url).mock(return_value=httpx.Response(status_code))
        result = process_delivery(delivery.id)

    db_session.refresh(delivery)
    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery.id)
    )
    assert result == expected_status
    assert delivery.status == expected_status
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
    assert signing_secret not in caplog.text
    assert "sensitive-order-value" not in caplog.text
    assert receiver_url not in caplog.text


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (httpx.ConnectError("sensitive connection detail"), "connection_error"),
        (httpx.ReadTimeout("sensitive timeout detail"), "timeout"),
    ],
)
def test_network_errors_persist_safe_attempt_outcomes(
    db_client, db_connection, db_session, monkeypatch, caplog, error, category
) -> None:
    delivery, signing_secret = _create_pending_delivery(
        db_client, db_session, f"attempt-network-{category}@example.com"
    )
    monkeypatch.setattr("app.services.delivery.SessionLocal", _session_factory(db_connection))
    receiver_url = "https://receiver.example.test/tokenized-receiver"

    with respx.mock(assert_all_called=True) as router:
        router.post(receiver_url).mock(side_effect=error)
        result = process_delivery(delivery.id)

    db_session.refresh(delivery)
    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery.id)
    )
    assert result == "retrying"
    assert delivery.status == "retrying"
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
    assert receiver_url not in caplog.text


def test_attempt_numbers_increment_and_duplicate_success_is_skipped(
    db_client, db_connection, db_session, monkeypatch
) -> None:
    delivery, _signing_secret = _create_pending_delivery(
        db_client, db_session, "attempt-numbering@example.com"
    )
    monkeypatch.setattr("app.services.delivery.SessionLocal", _session_factory(db_connection))
    receiver_url = "https://receiver.example.test/tokenized-receiver"

    with respx.mock(assert_all_called=True) as router:
        route = router.post(receiver_url).mock(return_value=httpx.Response(200))
        assert process_delivery(delivery.id) == "succeeded"
        assert process_delivery(delivery.id) == "succeeded"
        assert route.call_count == 1

        db_session.refresh(delivery)
        delivery.status = "pending"
        db_session.flush()
        assert process_delivery(delivery.id) == "succeeded"

    attempts = db_session.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.delivery_id == delivery.id)
        .order_by(DeliveryAttempt.attempt_number)
    ).all()
    assert [attempt.attempt_number for attempt in attempts] == [1, 2]
    assert [attempt.outcome for attempt in attempts] == ["succeeded", "succeeded"]
    assert [attempt.attempt_number for attempt in delivery.attempts] == [1, 2]
