"""PostgreSQL-backed delivery log API tests."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from app.models.api_key import ApiKey
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.models.delivery_replay import DeliveryReplay
from app.models.user import User
from app.services.deliveries import build_delivery_list_statement
from sqlalchemy import inspect, select, text

from tests.integration.helpers import create_authenticated_user

DELIVERY_KEYS = {
    "id",
    "event_id",
    "event_type",
    "endpoint_id",
    "endpoint_name",
    "status",
    "attempt_count",
    "replay_count",
    "last_attempt",
    "next_attempt_at",
    "created_at",
}
LAST_ATTEMPT_KEYS = {
    "attempt_number",
    "outcome",
    "http_status",
    "error_category",
    "completed_at",
}
ATTEMPT_KEYS = {
    "attempt_number",
    "replay_generation",
    "outcome",
    "http_status",
    "error_category",
    "error_message",
    "started_at",
    "completed_at",
    "duration_ms",
}


def _create_delivery(client, token: str, suffix: str) -> tuple[UUID, UUID, UUID]:
    event_type = f"invoice.created.{suffix}"
    endpoint = client.post(
        "/v1/endpoints",
        json={
            "url": "https://logs.example.com/hook",
            "name": f"endpoint-{suffix}",
            "event_types": [event_type],
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert endpoint.status_code == 201, endpoint.text
    event = client.post(
        "/v1/events",
        json={"event_type": event_type, "payload": {"id": suffix}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert event.status_code == 202, event.text
    with_delivery = client.get(
        f"/v1/deliveries?event_id={event.json()['id']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert with_delivery.status_code == 200, with_delivery.text
    item = next(
        row for row in with_delivery.json()["items"] if row["event_id"] == event.json()["id"]
    )
    return UUID(item["id"]), UUID(event.json()["id"]), UUID(endpoint.json()["id"])


def _create_api_key(client, token: str) -> tuple[UUID, str]:
    response = client.post(
        "/v1/api-keys",
        json={"name": "delivery log access"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"]), response.json()["key"]


def test_delivery_log_routes_accept_jwt_and_api_key_and_allowlist_responses(
    db_client, db_session
) -> None:
    _user_id, token = create_authenticated_user(db_client, "delivery-log-auth@example.com")
    delivery_id, _event_id, _endpoint_id = _create_delivery(db_client, token, "auth")
    key_id, raw_key = _create_api_key(db_client, token)

    for headers in (
        {"Authorization": f"Bearer {token}"},
        {"X-API-Key": raw_key},
    ):
        listing = db_client.get("/v1/deliveries", headers=headers)
        detail = db_client.get(f"/v1/deliveries/{delivery_id}", headers=headers)
        attempts = db_client.get(f"/v1/deliveries/{delivery_id}/attempts", headers=headers)

        assert listing.status_code == detail.status_code == attempts.status_code == 200
        assert set(listing.json()) == {"items", "next_cursor"}
        item = next(row for row in listing.json()["items"] if row["id"] == str(delivery_id))
        detail_item = detail.json()
        assert set(item) == DELIVERY_KEYS
        assert set(detail_item) == DELIVERY_KEYS | {"updated_at", "in_flight"}
        if item["last_attempt"] is not None:
            assert set(item["last_attempt"]) == LAST_ATTEMPT_KEYS
        assert attempts.json() == {"items": []}

    stored_key = db_session.get(ApiKey, key_id)
    assert stored_key is not None and stored_key.last_used_at is not None


@pytest.mark.parametrize(
    "path",
    [
        "/v1/deliveries",
        "/v1/deliveries/00000000-0000-0000-0000-000000000000",
        "/v1/deliveries/00000000-0000-0000-0000-000000000000/attempts",
    ],
)
def test_delivery_log_routes_reject_missing_and_invalid_credentials(db_client, path: str) -> None:
    for headers in ({}, {"Authorization": "Bearer invalid"}, {"X-API-Key": "malformed"}):
        response = db_client.get(path, headers=headers)
        assert response.status_code == 401
        assert response.json() == {"detail": "Could not validate credentials"}


def test_both_credentials_return_400_before_api_key_validation(db_client, db_session) -> None:
    _user_id, token = create_authenticated_user(db_client, "ambiguous-auth@example.com")
    _delivery_id, _event_id, _endpoint_id = _create_delivery(db_client, token, "ambiguous")
    key_id, raw_key = _create_api_key(db_client, token)
    key = db_session.get(ApiKey, key_id)
    assert key is not None and key.last_used_at is None

    response = db_client.get(
        "/v1/deliveries",
        headers={"Authorization": "Bearer invalid", "X-API-Key": raw_key},
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Provide either a bearer token or an API key, not both"}
    db_session.refresh(key)
    assert key.last_used_at is None


def test_revoked_key_and_inactive_user_are_rejected(db_client, db_session) -> None:
    user_id, token = create_authenticated_user(db_client, "inactive-log-user@example.com")
    _delivery_id, _event_id, _endpoint_id = _create_delivery(db_client, token, "inactive")
    key_id, raw_key = _create_api_key(db_client, token)
    assert (
        db_client.delete(
            f"/v1/api-keys/{key_id}", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 204
    )
    assert db_client.get("/v1/deliveries", headers={"X-API-Key": raw_key}).status_code == 401
    _inactive_key_id, inactive_key = _create_api_key(db_client, token)

    user = db_session.get(User, UUID(user_id))
    assert user is not None
    user.is_active = False
    db_session.commit()
    assert (
        db_client.get("/v1/deliveries", headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )
    assert db_client.get("/v1/deliveries", headers={"X-API-Key": inactive_key}).status_code == 401


def test_foreign_delivery_and_filters_are_tenant_scoped(db_client) -> None:
    _user_a, token_a = create_authenticated_user(db_client, "delivery-tenant-a@example.com")
    _user_b, token_b = create_authenticated_user(db_client, "delivery-tenant-b@example.com")
    delivery_b, event_b, endpoint_b = _create_delivery(db_client, token_b, "tenant-b")

    for path in (f"/v1/deliveries/{delivery_b}", f"/v1/deliveries/{delivery_b}/attempts"):
        assert db_client.get(path, headers={"Authorization": f"Bearer {token_a}"}).content == (
            b'{"detail":"Delivery not found"}'
        )
    assert (
        db_client.get("/v1/deliveries", headers={"Authorization": f"Bearer {token_a}"}).json()[
            "items"
        ]
        == []
    )
    for filter_name, value in (("event_id", event_b), ("endpoint_id", endpoint_b)):
        response = db_client.get(
            f"/v1/deliveries?{filter_name}={value}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert response.status_code == 200 and response.json()["items"] == []
    for foreign_path in (f"/v1/deliveries/{delivery_b}", f"/v1/deliveries/{delivery_b}/attempts"):
        missing_id = uuid4()
        missing_path = (
            f"/v1/deliveries/{missing_id}/attempts"
            if foreign_path.endswith("/attempts")
            else f"/v1/deliveries/{missing_id}"
        )
        foreign = db_client.get(foreign_path, headers={"Authorization": f"Bearer {token_a}"})
        missing = db_client.get(missing_path, headers={"Authorization": f"Bearer {token_a}"})
        assert foreign.content == missing.content == b'{"detail":"Delivery not found"}'


def test_joined_foreign_event_and_endpoint_are_not_exposed(db_client, db_session) -> None:
    user_a_id, token_a = create_authenticated_user(db_client, "mismatched-delivery-a@example.com")
    _user_b_id, token_b = create_authenticated_user(db_client, "mismatched-delivery-b@example.com")
    endpoint = db_client.post(
        "/v1/endpoints",
        json={
            "url": "https://foreign.example.com/hook",
            "event_types": ["only.foreign.endpoint"],
        },
        headers={"Authorization": f"Bearer {token_b}"},
    )
    event = db_client.post(
        "/v1/events",
        json={"event_type": "unmatched.foreign.event", "payload": {}},
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert endpoint.status_code == 201 and event.status_code == 202
    delivery = Delivery(
        user_id=UUID(user_a_id),
        endpoint_id=UUID(endpoint.json()["id"]),
        event_id=UUID(event.json()["id"]),
    )
    db_session.add(delivery)
    db_session.commit()

    assert (
        db_client.get("/v1/deliveries", headers={"Authorization": f"Bearer {token_a}"}).json()[
            "items"
        ]
        == []
    )
    assert (
        db_client.get(
            f"/v1/deliveries/{delivery.id}", headers={"Authorization": f"Bearer {token_a}"}
        ).status_code
        == 404
    )
    assert (
        db_client.get(
            f"/v1/deliveries/{delivery.id}/attempts",
            headers={"Authorization": f"Bearer {token_a}"},
        ).status_code
        == 404
    )


def test_pagination_ties_and_inserts_between_pages(db_client, db_session) -> None:
    _user_id, token = create_authenticated_user(db_client, "delivery-page@example.com")
    delivery_ids = [_create_delivery(db_client, token, f"page-{i}")[0] for i in range(3)]
    tied_at = datetime(2026, 12, 1, 12, 0, 0, 123456, tzinfo=UTC)
    for delivery_id in delivery_ids:
        db_session.get(Delivery, delivery_id).created_at = tied_at
    db_session.commit()

    first = db_client.get("/v1/deliveries?limit=2", headers={"Authorization": f"Bearer {token}"})
    assert first.status_code == 200
    first_ids = [UUID(item["id"]) for item in first.json()["items"]]
    assert first_ids == sorted(delivery_ids, reverse=True)[:2]
    assert first.json()["next_cursor"] is not None

    inserted_id, _event, _endpoint = _create_delivery(db_client, token, "inserted-after-page")
    db_session.get(Delivery, inserted_id).created_at = tied_at - timedelta(microseconds=1)
    db_session.commit()
    second = db_client.get(
        "/v1/deliveries?limit=2&cursor=" + first.json()["next_cursor"],
        headers={"Authorization": f"Bearer {token}"},
    )
    assert second.status_code == 200
    second_ids = [UUID(item["id"]) for item in second.json()["items"]]
    assert second_ids == [sorted(delivery_ids, reverse=True)[2], inserted_id]
    assert not set(first_ids).intersection(second_ids)
    assert second.json()["next_cursor"] is None


def test_status_and_event_type_filters_accept_repeatable_values(db_client, db_session) -> None:
    _user_id, token = create_authenticated_user(db_client, "delivery-filter@example.com")
    dead_id, _event, _endpoint = _create_delivery(db_client, token, "filter-dead")
    pending_id, _event, _endpoint = _create_delivery(db_client, token, "filter-pending")
    dead_delivery = db_session.get(Delivery, dead_id)
    assert dead_delivery is not None
    dead_delivery.status = "dead"
    db_session.commit()

    repeated = db_client.get(
        "/v1/deliveries?status=pending&status=dead",
        headers={"Authorization": f"Bearer {token}"},
    )
    specific_event = db_client.get(
        "/v1/deliveries?event_type=invoice.created.filter-dead",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert repeated.status_code == specific_event.status_code == 200
    assert {UUID(item["id"]) for item in repeated.json()["items"]} == {dead_id, pending_id}
    assert [UUID(item["id"]) for item in specific_event.json()["items"]] == [dead_id]


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=101", "limit=abc", "status=unknown", "cursor=bad!"]
)
def test_invalid_delivery_list_inputs_return_422(db_client, query: str) -> None:
    _user_id, token = create_authenticated_user(db_client, f"invalid-filter-{uuid4()}@example.com")
    response = db_client.get(
        f"/v1/deliveries?{query}", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 422


def test_date_filters_are_inclusive_exclusive_and_require_aware_values(
    db_client, db_session
) -> None:
    _user_id, token = create_authenticated_user(db_client, "delivery-dates@example.com")
    delivery_ids = [_create_delivery(db_client, token, f"date-{i}")[0] for i in range(3)]
    start = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    for index, delivery_id in enumerate(delivery_ids):
        db_session.get(Delivery, delivery_id).created_at = start + timedelta(days=index)
    db_session.commit()

    response = db_client.get(
        "/v1/deliveries",
        params={
            "created_from": start.isoformat(),
            "created_to": (start + timedelta(days=2)).isoformat(),
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert {UUID(item["id"]) for item in response.json()["items"]} == set(delivery_ids[:2])
    naive = db_client.get(
        "/v1/deliveries?created_from=2026-12-02T00:00:00",
        headers={"Authorization": f"Bearer {token}"},
    )
    inverted = db_client.get(
        "/v1/deliveries",
        params={
            "created_from": (start + timedelta(days=1)).isoformat(),
            "created_to": start.isoformat(),
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert naive.status_code == inverted.status_code == 422


def test_live_lease_is_hidden_and_expired_lease_is_not_in_flight(db_client, db_session) -> None:
    _user_id, token = create_authenticated_user(db_client, "delivery-lease@example.com")
    delivery_id, _event, _endpoint = _create_delivery(db_client, token, "lease")
    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    delivery.status = "retrying"
    delivery.lease_token = uuid4()
    delivery.lease_expires_at = datetime.now(UTC) + timedelta(minutes=2)
    delivery.next_attempt_at = delivery.lease_expires_at
    db_session.commit()

    detail = db_client.get(
        f"/v1/deliveries/{delivery_id}", headers={"Authorization": f"Bearer {token}"}
    ).json()
    assert detail["in_flight"] is True
    assert detail["next_attempt_at"] is None
    listing = db_client.get(
        f"/v1/deliveries?event_id={delivery.event_id}",
        headers={"Authorization": f"Bearer {token}"},
    ).json()
    assert listing["items"][0]["next_attempt_at"] is None

    delivery.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    delivery.next_attempt_at = delivery.lease_expires_at
    db_session.commit()
    detail = db_client.get(
        f"/v1/deliveries/{delivery_id}", headers={"Authorization": f"Bearer {token}"}
    ).json()
    assert detail["in_flight"] is False
    assert detail["next_attempt_at"] is not None


def test_attempts_include_zero_statuses_generations_and_redacted_errors(
    db_client, db_session
) -> None:
    user_id, token = create_authenticated_user(db_client, "delivery-attempt-log@example.com")
    delivery_id, _event, _endpoint = _create_delivery(db_client, token, "attempts")
    zero = db_client.get(
        f"/v1/deliveries/{delivery_id}/attempts", headers={"Authorization": f"Bearer {token}"}
    )
    assert zero.status_code == 200 and zero.json() == {"items": []}

    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    outcomes = ["in_progress", "stale_worker", "network_error", "http_error", "succeeded"]
    for number, outcome in enumerate(outcomes, start=1):
        db_session.add(
            DeliveryAttempt(
                delivery_id=delivery_id,
                attempt_number=number,
                outcome=outcome,
                error_message=(
                    "https://receiver.example.com/hook 203.0.113.9 "
                    "token=abcdefghijklmnopqrstuvwxyz0123456789"
                    if number == 1
                    else None
                ),
            )
        )
    db_session.add_all(
        [
            DeliveryReplay(
                delivery_id=delivery_id,
                user_id=UUID(user_id),
                previous_status="dead",
                attempt_base=2,
                reason="manual",
                source="api",
                auth_method="jwt",
            ),
            DeliveryReplay(
                delivery_id=delivery_id,
                user_id=UUID(user_id),
                previous_status="dead",
                attempt_base=4,
                reason="manual",
                source="api",
                auth_method="api_key",
            ),
        ]
    )
    db_session.commit()

    history = db_client.get(
        f"/v1/deliveries/{delivery_id}/attempts", headers={"Authorization": f"Bearer {token}"}
    ).json()["items"]
    assert [row["attempt_number"] for row in history] == [1, 2, 3, 4, 5]
    assert [row["replay_generation"] for row in history] == [0, 0, 1, 1, 2]
    assert [row["outcome"] for row in history] == outcomes
    assert all(set(row) == ATTEMPT_KEYS for row in history)
    assert history[0]["error_message"] is not None
    assert len(history[0]["error_message"]) <= 200
    for secret in ("receiver.example.com", "203.0.113.9", "abcdefghijklmnopqrstuvwxyz0123456789"):
        assert secret not in history[0]["error_message"]
    assert db_session.scalar(
        select(DeliveryAttempt.error_message).where(
            DeliveryAttempt.delivery_id == delivery_id, DeliveryAttempt.attempt_number == 1
        )
    ).startswith("https://receiver.example.com")
    detail = db_client.get(
        f"/v1/deliveries/{delivery_id}", headers={"Authorization": f"Bearer {token}"}
    ).json()
    listing = db_client.get(
        f"/v1/deliveries?event_id={_event}",
        headers={"Authorization": f"Bearer {token}"},
    ).json()["items"][0]
    assert detail["attempt_count"] == listing["attempt_count"] == 5
    assert set(detail["last_attempt"]) == set(listing["last_attempt"]) == LAST_ATTEMPT_KEYS


def test_delivery_openapi_schemas_do_not_expose_forbidden_fields(client) -> None:
    document = client.get("/openapi.json").json()
    forbidden = {
        "payload",
        "url",
        "headers",
        "signature",
        "signing_secret",
        "lease_token",
        "lease_expires_at",
        "secret",
        "key_hash",
        "api_key_id",
    }
    delivery_paths = (
        "/v1/deliveries",
        "/v1/deliveries/{delivery_id}",
        "/v1/deliveries/{delivery_id}/attempts",
    )
    seen: set[str] = set()

    def inspect_schema(schema: dict) -> None:
        ref = schema.get("$ref")
        if ref is not None:
            name = ref.rsplit("/", 1)[-1]
            if name in seen:
                return
            seen.add(name)
            inspect_schema(document["components"]["schemas"][name])
            return
        properties = schema.get("properties", {})
        assert forbidden.isdisjoint(properties)
        for child in properties.values():
            inspect_schema(child)
        if "items" in schema:
            inspect_schema(schema["items"])

    for path in delivery_paths:
        response_schema = document["paths"][path]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        inspect_schema(response_schema)


def test_delivery_list_query_explain_uses_tenant_indexes(db_connection) -> None:
    db_connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
    user_id = uuid4()
    endpoint_id = uuid4()
    db_connection.execute(
        text("INSERT INTO users (id, email, password_hash) VALUES (:id, :email, 'unused')"),
        {"id": user_id, "email": f"explain-{user_id}@example.test"},
    )
    db_connection.execute(
        text(
            "INSERT INTO endpoints (id, user_id, url, signing_secret_encrypted) "
            "VALUES (:id, :user_id, 'https://explain.example.test/hook', decode('01', 'hex'))"
        ),
        {"id": endpoint_id, "user_id": user_id},
    )
    db_connection.execute(
        text(
            "INSERT INTO events "
            "(id, user_id, event_type, payload, payload_hash, status, created_at) "
            "SELECT gen_random_uuid(), :user_id, "
            "CASE WHEN n % 100 = 0 THEN 'pending-event' ELSE 'done-event' END, "
            "'{}'::jsonb, repeat('a', 64), 'accepted', now() - n * interval '1 second' "
            "FROM generate_series(1, 5000) AS n"
        ),
        {"user_id": user_id},
    )
    db_connection.execute(
        text(
            "INSERT INTO deliveries "
            "(id, event_id, endpoint_id, user_id, status, next_attempt_at, created_at, updated_at) "
            "SELECT gen_random_uuid(), events.id, :endpoint_id, :user_id, "
            "CASE WHEN events.event_type = 'pending-event' THEN 'pending' ELSE 'succeeded' END, "
            "CASE WHEN events.event_type = 'pending-event' THEN now() ELSE NULL END, "
            "events.created_at, now() FROM events WHERE events.user_id = :user_id"
        ),
        {"endpoint_id": endpoint_id, "user_id": user_id},
    )
    db_connection.exec_driver_sql("ANALYZE endpoints")
    db_connection.exec_driver_sql("ANALYZE events")
    db_connection.exec_driver_sql("ANALYZE deliveries")
    statements = (
        (build_delivery_list_statement(user_id).limit(25), "ix_deliveries_user_id_created_at"),
        (
            build_delivery_list_statement(user_id, statuses=["pending"]).limit(25),
            "ix_deliveries_user_id_status_created_at",
        ),
    )
    for statement, expected_index in statements:
        sql = statement.compile(
            dialect=db_connection.dialect,
            compile_kwargs={"literal_binds": True},
        )
        plan = " ".join(row[0] for row in db_connection.exec_driver_sql(f"EXPLAIN {sql}").all())
        assert "Seq Scan on deliveries" not in plan
        if expected_index is not None:
            assert expected_index in plan, plan
    indexes = {index["name"] for index in inspect(db_connection).get_indexes("deliveries")}
    assert "ix_deliveries_user_id_status_created_at" in indexes
