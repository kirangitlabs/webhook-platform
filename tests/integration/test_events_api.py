"""PostgreSQL-backed event idempotency and delivery fan-out tests."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID

import pytest
from app.models.delivery import Delivery
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User
from app.services.events import ingest_event
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.integration.helpers import create_authenticated_user


def _create_endpoint(client, token: str, event_types=None):
    response = client.post(
        "/v1/endpoints",
        json={"url": "https://events.example.com/hook", "event_types": event_types},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _ingest(client, token: str, payload: dict, key: str | None = None):
    headers = {"Authorization": f"Bearer {token}"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/v1/events", json=payload, headers=headers)


def test_event_ingestion_fans_out_to_matching_active_endpoints(db_client, db_session) -> None:
    user_id, token = create_authenticated_user(db_client, "event-owner@example.com")
    _create_endpoint(db_client, token)
    _create_endpoint(db_client, token, ["invoice.created"])
    _create_endpoint(db_client, token, ["invoice.paid"])
    inactive = _create_endpoint(db_client, token, ["invoice.created"])
    assert (
        db_client.delete(
            f"/v1/endpoints/{inactive['id']}", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 204
    )

    response = _ingest(
        db_client,
        token,
        {"event_type": "invoice.created", "payload": {"invoice_id": "inv_123"}},
    )
    assert response.status_code == 202, response.text
    result = response.json()
    assert result["status"] == "accepted"
    assert result["pending_deliveries"] == 2

    event = db_session.get(Event, result["id"])
    assert event is not None
    assert event.user_id.hex == user_id.replace("-", "")
    assert event.payload == {"invoice_id": "inv_123"}
    rows = db_session.scalars(select(Delivery).where(Delivery.event_id == event.id)).all()
    assert len(rows) == 2
    assert {row.status for row in rows} == {"pending"}
    endpoint_ids = {row.endpoint_id for row in rows}
    endpoints = db_session.scalars(select(Endpoint).where(Endpoint.id.in_(endpoint_ids))).all()
    assert all(endpoint.is_active for endpoint in endpoints)
    assert all(
        endpoint.event_types is None or "invoice.created" in endpoint.event_types
        for endpoint in endpoints
    )


def test_new_event_dispatches_each_delivery_to_webhooks_queue(db_client, monkeypatch) -> None:
    enqueue = Mock()
    monkeypatch.setattr("app.services.events.enqueue_delivery", enqueue)
    _user_id, token = create_authenticated_user(db_client, "dispatch@example.com")
    _create_endpoint(db_client, token)

    response = _ingest(
        db_client,
        token,
        {"event_type": "order.created", "payload": {"order_id": "ord_456"}},
    )

    assert response.status_code == 202
    assert enqueue.call_count == 1
    assert enqueue.call_args.args[0]


def test_event_idempotency_same_payload_mismatch_and_tenant_scope(db_client, db_session) -> None:
    _user_a, token_a = create_authenticated_user(db_client, "idempotency-a@example.com")
    user_b_id, token_b = create_authenticated_user(db_client, "idempotency-b@example.com")
    _create_endpoint(db_client, token_a)
    _create_endpoint(db_client, token_b)
    payload = {"event_type": "order.created", "payload": {"a": 1, "b": 2}}

    first = _ingest(db_client, token_a, payload, "event-key-1")
    same = _ingest(
        db_client,
        token_a,
        {"event_type": "order.created", "payload": {"b": 2, "a": 1}},
        "event-key-1",
    )
    assert first.status_code == 202
    assert same.status_code == 200
    assert same.json() == first.json()
    assert db_session.scalar(select(func.count()).select_from(Event)) == 1
    assert db_session.scalar(select(func.count()).select_from(Delivery)) == 1

    mismatch = _ingest(
        db_client,
        token_a,
        {"event_type": "order.created", "payload": {"a": 9}},
        "event-key-1",
    )
    assert mismatch.status_code == 409
    assert db_session.scalar(select(func.count()).select_from(Event)) == 1

    other_tenant = _ingest(db_client, token_b, payload, "event-key-1")
    assert other_tenant.status_code == 202
    assert other_tenant.json()["id"] != first.json()["id"]
    assert db_session.scalar(select(func.count()).select_from(Event)) == 2
    deliveries = db_session.scalars(select(Delivery)).all()
    assert len(deliveries) == 2
    assert {delivery.user_id for delivery in deliveries} == {
        UUID(_user_a),
        UUID(user_b_id),
    }
    assert {delivery.event_id for delivery in deliveries} == {
        UUID(first.json()["id"]),
        UUID(other_tenant.json()["id"]),
    }

    # Delivery listing and replay routes are not exposed in this phase; a tenant
    # cannot use the API to inspect or alter a delivery UUID directly.
    for method, kwargs in (
        (db_client.get, {}),
        (db_client.patch, {"json": {"status": "dead"}}),
        (db_client.delete, {}),
    ):
        assert (
            method(
                f"/v1/deliveries/{deliveries[0].id}",
                headers={"Authorization": f"Bearer {token_b}"},
                **kwargs,
            ).status_code
            == 404
        )


def test_event_without_matching_endpoints_is_persisted_without_deliveries(
    db_client, db_session
) -> None:
    _user_id, token = create_authenticated_user(db_client, "no-endpoint-match@example.com")
    _create_endpoint(db_client, token, ["invoice.created"])
    response = _ingest(
        db_client, token, {"event_type": "invoice.deleted", "payload": {"id": "i-1"}}
    )
    assert response.status_code == 202
    assert response.json()["pending_deliveries"] == 0
    assert db_session.get(Event, response.json()["id"]) is not None
    assert db_session.scalar(select(func.count()).select_from(Delivery)) == 0


def test_event_rejects_missing_auth_invalid_body_and_bad_idempotency_header(db_client) -> None:
    assert db_client.post("/v1/events", json={"event_type": "x", "payload": {}}).status_code == 401
    _user_id, token = create_authenticated_user(db_client, "bad-event@example.com")
    assert _ingest(db_client, token, {"payload": {}}).status_code == 422
    assert (
        _ingest(db_client, token, {"event_type": "x", "payload": [], "user_id": "bad"}).status_code
        == 422
    )
    assert (
        db_client.post(
            "/v1/events",
            json={"event_type": "x", "payload": {}},
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": ""},
        ).status_code
        == 422
    )


def test_concurrent_idempotent_ingestion_creates_one_event(test_engine) -> None:
    """Concurrent requests serialize through PostgreSQL's tenant/key unique constraint."""
    with Session(test_engine) as setup_db:
        user = User(email="concurrent-idempotency@example.com", password_hash="unused")
        setup_db.add(user)
        setup_db.commit()
        user_id = user.id

    barrier = Barrier(2)

    def ingest_concurrently():
        barrier.wait(timeout=5)
        with Session(test_engine) as db:
            result = ingest_event(
                db,
                user_id,
                "order.created",
                {"order_id": "o-1"},
                "concurrent-key",
            )
            return result.event.id, result.created

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _index: ingest_concurrently(), range(2)))
        assert results[0][0] == results[1][0]
        assert sorted(created for _event_id, created in results) == [False, True]
        with Session(test_engine) as verify_db:
            count = verify_db.scalar(
                select(func.count()).select_from(Event).where(Event.user_id == user_id)
            )
            assert count == 1
    finally:
        with Session(test_engine) as cleanup_db:
            cleanup_user = cleanup_db.get(User, user_id)
            assert cleanup_user is not None
            cleanup_db.delete(cleanup_user)
            cleanup_db.commit()


def test_event_and_fanout_roll_back_together_on_delivery_failure(
    db_client, db_session, monkeypatch
) -> None:
    """A failed transaction leaves neither the event nor its fan-out rows."""
    user_id, token = create_authenticated_user(db_client, "atomic-event@example.com")
    _create_endpoint(db_client, token)
    original_flush = db_session.flush
    flush_count = 0

    def fail_delivery_flush(*args, **kwargs):
        nonlocal flush_count
        flush_count += 1
        if flush_count == 2:
            raise RuntimeError("simulated delivery insert failure")
        return original_flush(*args, **kwargs)

    monkeypatch.setattr(db_session, "flush", fail_delivery_flush)
    with pytest.raises(RuntimeError, match="simulated delivery insert failure"):
        ingest_event(
            db_session,
            UUID(user_id),
            "invoice.created",
            {"invoice_id": "i-1"},
            "atomic-failure",
        )
    monkeypatch.setattr(db_session, "flush", original_flush)
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Event)
            .where(Event.user_id == UUID(user_id), Event.idempotency_key == "atomic-failure")
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count()).select_from(Delivery).where(Delivery.user_id == UUID(user_id))
        )
        == 0
    )
