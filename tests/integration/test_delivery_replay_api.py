"""PostgreSQL-backed single delivery replay API tests."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from app.core.config import Settings
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.models.delivery_replay import DeliveryReplay
from sqlalchemy import func, select

from tests.integration.helpers import create_authenticated_user


def _create_delivery(client, token: str, suffix: str) -> UUID:
    event_type = f"replay.{suffix}"
    endpoint = client.post(
        "/v1/endpoints",
        json={"url": "https://replay.example.com/hook", "event_types": [event_type]},
        headers={"Authorization": f"Bearer {token}"},
    )
    event = client.post(
        "/v1/events",
        json={"event_type": event_type, "payload": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert endpoint.status_code == 201 and event.status_code == 202
    rows = client.get("/v1/deliveries", headers={"Authorization": f"Bearer {token}"}).json()[
        "items"
    ]
    return UUID(next(row["id"] for row in rows if row["event_id"] == event.json()["id"]))


def _make_replayable(db_session, delivery_id: UUID, status: str = "dead") -> None:
    delivery = db_session.get(Delivery, delivery_id)
    delivery.status = status
    delivery.next_attempt_at = None
    db_session.commit()


def test_replay_acceptance_audit_idempotency_and_api_key_metadata(db_client, db_session) -> None:
    user_id, token = create_authenticated_user(db_client, "replay-owner@example.com")
    delivery_id = _create_delivery(db_client, token, "owner")
    _make_replayable(db_session, delivery_id)
    key = db_client.post(
        "/v1/api-keys", json={"name": "replay"}, headers={"Authorization": f"Bearer {token}"}
    ).json()
    headers = {"X-API-Key": key["key"], "Idempotency-Key": "  Case-Sensitive  "}
    first = db_client.post(
        f"/v1/deliveries/{delivery_id}/replay",
        json={"reason": "  operator request  "},
        headers=headers,
    )
    duplicate = db_client.post(
        f"/v1/deliveries/{delivery_id}/replay",
        json={"reason": "operator request"},
        headers={**headers, "Idempotency-Key": "Case-Sensitive"},
    )
    assert first.status_code == duplicate.status_code == 202
    assert first.json() == duplicate.json()
    assert set(first.json()) == {
        "replay_id",
        "delivery_id",
        "status",
        "requested_at",
        "attempt_base",
    }
    assert first.json()["status"] == "accepted" and first.json()["attempt_base"] == 0
    replay = db_session.get(DeliveryReplay, UUID(first.json()["replay_id"]))
    delivery = db_session.get(Delivery, delivery_id)
    assert replay is not None and delivery is not None
    assert (replay.user_id, replay.reason, replay.source, replay.auth_method) == (
        UUID(user_id),
        "operator request",
        "api",
        "api_key",
    )
    assert replay.api_key_id == UUID(key["id"])
    assert delivery.status == "pending" and delivery.replay_count == 1
    assert delivery.last_replayed_at == delivery.next_attempt_at
    assert db_session.scalar(select(func.count()).select_from(DeliveryReplay)) == 1


def test_replay_jwt_is_eligible_and_preserves_attempt_base(db_client, db_session) -> None:
    _user_id, token = create_authenticated_user(db_client, "replay-jwt@example.com")
    delivery_id = _create_delivery(db_client, token, "jwt")
    db_session.add(DeliveryAttempt(delivery_id=delivery_id, attempt_number=4, outcome="http_error"))
    _make_replayable(db_session, delivery_id, "succeeded")
    response = db_client.post(
        f"/v1/deliveries/{delivery_id}/replay",
        json={"reason": "manual"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 202, response.text
    replay = db_session.get(DeliveryReplay, UUID(response.json()["replay_id"]))
    delivery = db_session.get(Delivery, delivery_id)
    assert replay.auth_method == "jwt" and replay.api_key_id is None
    assert replay.attempt_base == delivery.attempt_base == 4


@pytest.mark.parametrize("status", ["pending", "retrying"])
def test_ineligible_delivery_replay_returns_conflict(db_client, db_session, status: str) -> None:
    _user_id, token = create_authenticated_user(db_client, f"replay-{status}@example.com")
    delivery_id = _create_delivery(db_client, token, status)
    db_session.get(Delivery, delivery_id).status = status
    db_session.commit()
    response = db_client.post(
        f"/v1/deliveries/{delivery_id}/replay",
        json={"reason": "manual"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 409


def test_replay_auth_tenant_isolation_and_validation(db_client, db_session) -> None:
    _owner_id, owner_token = create_authenticated_user(db_client, "replay-owner-2@example.com")
    _other_id, other_token = create_authenticated_user(db_client, "replay-other@example.com")
    delivery_id = _create_delivery(db_client, owner_token, "isolation")
    _make_replayable(db_session, delivery_id)
    path = f"/v1/deliveries/{delivery_id}/replay"
    assert db_client.post(path, json={"reason": "x"}).status_code == 401
    assert (
        db_client.post(path, json={"reason": "x"}, headers={"X-API-Key": "bad"}).status_code == 401
    )
    assert (
        db_client.post(
            path,
            json={"reason": "x"},
            headers={"Authorization": f"Bearer {owner_token}", "X-API-Key": "bad"},
        ).status_code
        == 400
    )
    own = db_client.post(
        path, json={"reason": "  "}, headers={"Authorization": f"Bearer {owner_token}"}
    )
    assert own.status_code == 422
    foreign = db_client.post(
        path, json={"reason": "x"}, headers={"Authorization": f"Bearer {other_token}"}
    )
    missing = db_client.post(
        "/v1/deliveries/00000000-0000-0000-0000-000000000001/replay",
        json={"reason": "x"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert foreign.status_code == missing.status_code == 404


def test_idempotency_reason_mismatch_and_dispatch_failure_remain_committed(
    db_client, db_session, monkeypatch
) -> None:
    _user_id, token = create_authenticated_user(db_client, "replay-dispatch@example.com")
    delivery_id = _create_delivery(db_client, token, "dispatch")
    _make_replayable(db_session, delivery_id)

    def fail(_delivery_id):
        raise RuntimeError("transport secret must not be logged")

    monkeypatch.setattr("app.services.delivery_replays.enqueue_delivery", fail)
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "dispatch-key"}
    response = db_client.post(
        f"/v1/deliveries/{delivery_id}/replay", json={"reason": "manual"}, headers=headers
    )
    mismatch = db_client.post(
        f"/v1/deliveries/{delivery_id}/replay", json={"reason": "different"}, headers=headers
    )
    assert response.status_code == 202 and mismatch.status_code == 409
    delivery = db_session.get(Delivery, delivery_id)
    assert delivery.status == "pending" and delivery.lease_token is None
    assert db_session.scalar(select(func.count()).select_from(DeliveryReplay)) == 1


def test_replay_cooldown_and_per_delivery_maximum(db_client, db_session, monkeypatch) -> None:
    _user_id, token = create_authenticated_user(db_client, "replay-limits@example.com")
    delivery_id = _create_delivery(db_client, token, "limits")
    delivery = db_session.get(Delivery, delivery_id)
    delivery.status = "succeeded"
    delivery.replay_count = 1
    delivery.last_replayed_at = datetime.now(UTC) - timedelta(seconds=59)
    db_session.commit()
    path = f"/v1/deliveries/{delivery_id}/replay"
    headers = {"Authorization": f"Bearer {token}"}
    blocked = db_client.post(path, json={"reason": "manual"}, headers=headers)
    assert blocked.status_code == 409

    monkeypatch.setattr(
        "app.services.delivery_replays.get_settings",
        lambda: Settings(delivery_replay_cooldown_seconds=0),
    )
    delivery = db_session.get(Delivery, delivery_id)
    delivery.replay_count = 5
    delivery.last_replayed_at = None
    # Keep the model consistency check valid while representing five prior generations.
    delivery.last_replayed_at = delivery.created_at
    db_session.commit()
    maximum = db_client.post(path, json={"reason": "manual"}, headers=headers)
    assert maximum.status_code == 409


def test_replay_tenant_rolling_quota_ignores_requests_outside_window(db_client, db_session) -> None:
    user_id, token = create_authenticated_user(db_client, "replay-quota@example.com")
    delivery_id = _create_delivery(db_client, token, "quota")
    _make_replayable(db_session, delivery_id)
    requested_at = datetime.now(UTC)
    db_session.add_all(
        [
            DeliveryReplay(
                delivery_id=delivery_id,
                user_id=UUID(user_id),
                requested_at=(requested_at - timedelta(hours=2) if index == 0 else requested_at),
                previous_status="dead",
                attempt_base=index,
                reason=f"prior accepted request {index}",
                source="api",
                auth_method="jwt",
            )
            for index in range(20)
        ]
    )
    db_session.commit()
    response = db_client.post(
        f"/v1/deliveries/{delivery_id}/replay",
        json={"reason": "one more"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 202, response.text
    assert db_session.scalar(select(func.count()).select_from(DeliveryReplay)) == 21


def test_replay_tenant_rolling_quota_returns_429_for_requests_inside_window(
    db_client, db_session
) -> None:
    user_id, token = create_authenticated_user(db_client, "replay-quota-full@example.com")
    delivery_id = _create_delivery(db_client, token, "quota-full")
    _make_replayable(db_session, delivery_id)
    requested_at = datetime.now(UTC)
    db_session.add_all(
        [
            DeliveryReplay(
                delivery_id=delivery_id,
                user_id=UUID(user_id),
                requested_at=requested_at,
                previous_status="dead",
                attempt_base=index,
                reason=f"recent accepted request {index}",
                source="api",
                auth_method="jwt",
            )
            for index in range(20)
        ]
    )
    db_session.commit()
    response = db_client.post(
        f"/v1/deliveries/{delivery_id}/replay",
        json={"reason": "one more"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 429


def test_bulk_replay_partial_success_validation_and_dispatch_failure(
    db_client, db_session, monkeypatch
) -> None:
    _user_id, token = create_authenticated_user(db_client, "replay-bulk@example.com")
    first = _create_delivery(db_client, token, "bulk-a")
    second = _create_delivery(db_client, token, "bulk-b")
    _make_replayable(db_session, first)
    calls = []

    def fail(delivery_id):
        calls.append(delivery_id)
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr("app.services.delivery_replays.enqueue_delivery", fail)
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "bulk-key"}
    response = db_client.post(
        "/v1/deliveries/replay",
        json={"delivery_ids": [str(first), str(second)], "reason": "operator"},
        headers=headers,
    )
    assert response.status_code == 202
    outcomes = {item["delivery_id"]: item for item in response.json()["items"]}
    assert outcomes[str(first)]["status"] == "accepted"
    assert outcomes[str(second)]["status"] == "rejected"
    assert outcomes[str(second)]["reason"] == "Delivery is not eligible for replay"
    assert calls == [first]
    assert db_session.get(Delivery, first).status == "pending"
    assert db_session.scalar(select(func.count()).select_from(DeliveryReplay)) == 1
    duplicate = db_client.post(
        "/v1/deliveries/replay",
        json={"delivery_ids": [str(first)], "reason": "operator"},
        headers=headers,
    )
    assert duplicate.json()["items"][0]["replay_id"] == outcomes[str(first)]["replay_id"]
    assert len(calls) == 1


def test_bulk_replay_rejects_duplicates_and_over_limit(db_client) -> None:
    _user_id, token = create_authenticated_user(db_client, "replay-bulk-validation@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    delivery_id = "00000000-0000-0000-0000-000000000001"
    duplicate = db_client.post(
        "/v1/deliveries/replay",
        json={"delivery_ids": [delivery_id, delivery_id], "reason": "manual"},
        headers=headers,
    )
    over_limit = db_client.post(
        "/v1/deliveries/replay",
        json={"delivery_ids": [delivery_id] * 101, "reason": "manual"},
        headers=headers,
    )
    assert duplicate.status_code == over_limit.status_code == 422


def test_event_replay_uses_only_original_deliveries_and_tenant_scope(db_client, db_session) -> None:
    _user_id, token = create_authenticated_user(db_client, "replay-event@example.com")
    event_type = "replay.event"
    original_endpoint = db_client.post(
        "/v1/endpoints",
        json={"url": "https://replay.example.com/old", "event_types": [event_type]},
        headers={"Authorization": f"Bearer {token}"},
    )
    event = db_client.post(
        "/v1/events",
        json={"event_type": event_type, "payload": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert original_endpoint.status_code == 201 and event.status_code == 202
    original_ids = [row.id for row in db_session.scalars(select(Delivery)).all()]
    assert len(original_ids) == 1
    _make_replayable(db_session, original_ids[0])
    db_client.post(
        "/v1/endpoints",
        json={"url": "https://replay.example.com/new", "event_types": [event_type]},
        headers={"Authorization": f"Bearer {token}"},
    )
    replay = db_client.post(
        f"/v1/events/{event.json()['id']}/replay",
        json={"reason": "event retry"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert replay.status_code == 202 and len(replay.json()["items"]) == 1
    assert replay.json()["items"][0]["delivery_id"] == str(original_ids[0])
    _other_id, other_token = create_authenticated_user(db_client, "replay-event-other@example.com")
    foreign = db_client.post(
        f"/v1/events/{event.json()['id']}/replay",
        json={"reason": "event retry"},
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert foreign.status_code == 404
