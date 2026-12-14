"""PostgreSQL-backed delivery sweeper selection and concurrency tests."""

import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Lock
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from app.core.time import utc_now
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User
from app.services.delivery import process_delivery
from app.services.sweeper import (
    DEFAULT_SWEEP_BATCH_SIZE,
    MAX_SWEEP_BATCH_SIZE,
    claim_due_deliveries,
    sweep_due_deliveries,
)
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from tests.integration.helpers import create_authenticated_user


@pytest.fixture(autouse=True)
def public_mock_receiver_dns(monkeypatch):
    original_getaddrinfo = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        if host.endswith(".example.test"):
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", port))]
        return original_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


RECEIVER_URL = "https://receiver.example.test/sweep-hook"


def _create_deliveries(client, db_session: Session, email: str, count: int) -> list[Delivery]:
    user_id_text, token = create_authenticated_user(client, email)
    user_id = UUID(user_id_text)
    auth = {"Authorization": f"Bearer {token}"}
    for index in range(count):
        response = client.post(
            "/v1/endpoints",
            headers=auth,
            json={
                "url": f"https://receiver-{index}.example.test/sweep-hook",
                "event_types": ["sweeper.test"],
            },
        )
        assert response.status_code == 201, response.text
    event_response = client.post(
        "/v1/events",
        headers=auth,
        json={"event_type": "sweeper.test", "payload": {"run": email}},
    )
    assert event_response.status_code == 202, event_response.text
    assert event_response.json()["pending_deliveries"] == count
    deliveries = db_session.scalars(select(Delivery).where(Delivery.user_id == user_id)).all()
    assert len(deliveries) == count
    return deliveries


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


def _seed_committed_deliveries(engine: Engine, count: int) -> tuple[UUID, list[UUID]]:
    """Seed committed rows so independent PostgreSQL sessions can race on them."""
    user_id = uuid4()
    endpoint_id = uuid4()
    delivery_ids = [uuid4() for _ in range(count)]
    now = utc_now() - timedelta(seconds=2)
    with Session(engine) as db:
        db.add(
            User(
                id=user_id,
                email=f"sweeper-{user_id}@example.com",
                password_hash="integration-only",
            )
        )
        db.flush()
        db.add(
            Endpoint(
                id=endpoint_id,
                user_id=user_id,
                url="https://receiver.example.test/concurrency-hook",
                event_types=["sweeper.concurrent"],
                signing_secret_encrypted=b"not-used-by-sweeper",
            )
        )
        db.flush()
        for delivery_id in delivery_ids:
            event_id = uuid4()
            db.add(
                Event(
                    id=event_id,
                    user_id=user_id,
                    event_type="sweeper.concurrent",
                    payload={"delivery": str(delivery_id)},
                    payload_hash="0" * 64,
                )
            )
            db.flush()
            db.add(
                Delivery(
                    id=delivery_id,
                    event_id=event_id,
                    endpoint_id=endpoint_id,
                    user_id=user_id,
                    status="pending",
                    next_attempt_at=now,
                )
            )
        db.commit()
    return user_id, delivery_ids


def _delete_seeded_rows(engine: Engine, user_id: UUID) -> None:
    with Session(engine) as db:
        db.execute(delete(User).where(User.id == user_id))
        db.commit()


@pytest.mark.parametrize("status", ["pending", "retrying"])
def test_sweeper_claims_due_pending_and_retrying_rows(
    db_client, db_connection, db_session, status
) -> None:
    delivery = _create_deliveries(db_client, db_session, f"due-{status}@example.com", count=1)[0]
    delivery.status = status
    delivery.next_attempt_at = utc_now() - timedelta(seconds=1)
    db_session.flush()
    published = []

    result = sweep_due_deliveries(
        session_factory=_session_factory(db_connection),
        publisher=lambda delivery_id, token: published.append((delivery_id, token)),
    )

    db_session.refresh(delivery)
    assert result == {"claimed": 1, "dispatched": 1, "failed": 0}
    assert published[0][0] == delivery.id
    assert delivery.status == "retrying"
    assert delivery.lease_token == published[0][1]
    assert delivery.lease_expires_at is not None
    assert delivery.next_attempt_at == delivery.lease_expires_at


def test_sweeper_excludes_future_retries_and_active_leases(
    db_client, db_connection, db_session
) -> None:
    future, active = _create_deliveries(db_client, db_session, "ineligible@example.com", count=2)
    future.status = "retrying"
    future.next_attempt_at = utc_now() + timedelta(minutes=5)
    active.status = "retrying"
    active.next_attempt_at = utc_now() + timedelta(minutes=1)
    active.lease_token = uuid4()
    active.lease_expires_at = utc_now() + timedelta(minutes=1)
    db_session.flush()

    result = sweep_due_deliveries(
        session_factory=_session_factory(db_connection), publisher=lambda *_: None
    )

    db_session.refresh(future)
    db_session.refresh(active)
    assert result == {"claimed": 0, "dispatched": 0, "failed": 0}
    assert future.lease_token is None
    assert active.lease_token is not None


def test_sweeper_recovers_expired_lease_with_fresh_token(
    db_client, db_connection, db_session
) -> None:
    delivery = _create_deliveries(db_client, db_session, "expired-lease@example.com", count=1)[0]
    old_token = uuid4()
    expired_at = utc_now() - timedelta(seconds=1)
    delivery.status = "retrying"
    delivery.next_attempt_at = expired_at
    delivery.lease_token = old_token
    delivery.lease_expires_at = expired_at
    db_session.flush()
    published = []

    result = sweep_due_deliveries(
        session_factory=_session_factory(db_connection),
        publisher=lambda delivery_id, token: published.append((delivery_id, token)),
    )

    db_session.refresh(delivery)
    assert result["claimed"] == 1
    assert published[0][1] != old_token
    assert delivery.lease_token == published[0][1]


def test_sweeper_respects_bounded_batch_size(db_client, db_connection, db_session) -> None:
    deliveries = _create_deliveries(db_client, db_session, "bounded-batch@example.com", count=4)
    published = []

    result = sweep_due_deliveries(
        batch_size=2,
        session_factory=_session_factory(db_connection),
        publisher=lambda delivery_id, token: published.append((delivery_id, token)),
    )

    assert result == {"claimed": 2, "dispatched": 2, "failed": 0}
    assert len(published) == 2
    assert {delivery_id for delivery_id, _ in published} <= {row.id for row in deliveries}
    assert 0 < DEFAULT_SWEEP_BATCH_SIZE <= MAX_SWEEP_BATCH_SIZE


def test_dispatch_failure_keeps_lease_for_expiry_recovery(
    db_client, db_connection, db_session, monkeypatch
) -> None:
    log_warning = Mock()
    monkeypatch.setattr("app.services.sweeper.logger.warning", log_warning)
    delivery = _create_deliveries(db_client, db_session, "dispatch-failure@example.com", count=1)[0]

    def fail_publish(_delivery_id, _token):
        raise RuntimeError("tokenized URL and payload must not be logged")

    result = sweep_due_deliveries(
        session_factory=_session_factory(db_connection), publisher=fail_publish
    )
    db_session.refresh(delivery)
    failed_token = delivery.lease_token
    assert result == {"claimed": 1, "dispatched": 0, "failed": 1}
    assert failed_token is not None
    assert delivery.lease_expires_at is not None and delivery.lease_expires_at > utc_now()
    log_warning.assert_called_once_with(
        "delivery_sweep_dispatch_failed delivery_id=%s error_type=%s",
        delivery.id,
        "RuntimeError",
    )

    expired_at = utc_now() - timedelta(seconds=1)
    delivery.lease_expires_at = expired_at
    delivery.next_attempt_at = expired_at
    db_session.flush()
    published = []
    recovered = sweep_due_deliveries(
        session_factory=_session_factory(db_connection),
        publisher=lambda delivery_id, token: published.append((delivery_id, token)),
    )
    db_session.refresh(delivery)
    assert recovered == {"claimed": 1, "dispatched": 1, "failed": 0}
    assert published[0][1] != failed_token
    assert delivery.lease_token == published[0][1]


def test_process_crash_after_claim_is_recovered_after_lease_expiry(
    db_client, db_connection, db_session
) -> None:
    delivery = _create_deliveries(db_client, db_session, "crash-after-claim@example.com", count=1)[
        0
    ]
    claimed = claim_due_deliveries(session_factory=_session_factory(db_connection))
    assert len(claimed) == 1
    original_token = claimed[0].lease_token

    # Simulate a sweeper crash after commit but before Redis publication.
    db_session.refresh(delivery)
    expired_at = utc_now() - timedelta(seconds=1)
    delivery.lease_expires_at = expired_at
    delivery.next_attempt_at = expired_at
    db_session.flush()
    recovered = claim_due_deliveries(session_factory=_session_factory(db_connection))

    db_session.refresh(delivery)
    assert len(recovered) == 1
    assert recovered[0].lease_token != original_token
    assert delivery.lease_token == recovered[0].lease_token


def test_duplicate_and_stale_task_tokens_cannot_send(
    db_client, db_connection, db_session, monkeypatch
) -> None:
    delivery = _create_deliveries(db_client, db_session, "duplicate-task@example.com", count=1)[0]
    claim = claim_due_deliveries(session_factory=_session_factory(db_connection))[0]
    monkeypatch.setattr("app.services.delivery.SessionLocal", _session_factory(db_connection))

    duplicate_results = []

    def duplicate_while_request_is_in_flight(_request):
        duplicate_results.append(process_delivery(delivery.id, claim.lease_token))
        return httpx.Response(200)

    with respx.mock(assert_all_called=True) as router:
        route = router.post("https://receiver-0.example.test/sweep-hook").mock(
            side_effect=duplicate_while_request_is_in_flight
        )
        assert process_delivery(delivery.id, claim.lease_token) == "succeeded"
        assert duplicate_results == ["stale"]

    db_session.refresh(delivery)
    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery.id)
    )
    assert route.call_count == 1
    assert delivery.status == "succeeded"
    assert attempt is not None and attempt.attempt_number == 1


def test_concurrent_sweepers_claim_distinct_batches_with_independent_sessions(test_engine):
    user_id, delivery_ids = _seed_committed_deliveries(test_engine, count=12)
    barrier = Barrier(2)
    published: list[tuple[UUID, UUID]] = []
    publish_lock = Lock()

    def publisher(delivery_id: UUID, token: UUID) -> None:
        with publish_lock:
            published.append((delivery_id, token))

    def run_sweeper() -> dict[str, int]:
        barrier.wait(timeout=5)
        return sweep_due_deliveries(
            batch_size=6,
            session_factory=lambda: Session(test_engine),
            publisher=publisher,
        )

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _index: run_sweeper(), range(2)))
        claimed_ids = [delivery_id for delivery_id, _ in published]
        tokens = [token for _, token in published]
        assert sum(result["claimed"] for result in results) == 12
        assert len(claimed_ids) == len(set(claimed_ids)) == 12
        assert set(claimed_ids) == set(delivery_ids)
        assert len(tokens) == len(set(tokens)) == 12
    finally:
        _delete_seeded_rows(test_engine, user_id)


def test_sweeper_skips_rows_locked_by_another_postgres_session(test_engine):
    user_id, delivery_ids = _seed_committed_deliveries(test_engine, count=1)
    lock_session = Session(test_engine)
    try:
        lock_session.execute(
            select(Delivery).where(Delivery.id == delivery_ids[0]).with_for_update()
        ).scalar_one()
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                sweep_due_deliveries,
                session_factory=lambda: Session(test_engine),
                publisher=lambda *_: None,
            )
            try:
                result = future.result(timeout=2)
            except TimeoutError:
                lock_session.rollback()
                raise
        assert result == {"claimed": 0, "dispatched": 0, "failed": 0}
        lock_session.rollback()
        recovered = sweep_due_deliveries(
            session_factory=lambda: Session(test_engine), publisher=lambda *_: None
        )
        assert recovered["claimed"] == 1
    finally:
        lock_session.close()
        _delete_seeded_rows(test_engine, user_id)
