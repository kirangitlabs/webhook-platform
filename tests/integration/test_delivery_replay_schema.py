"""Database constraints for the Phase 6a replay schema."""

import uuid

import pytest
from app.models.api_key import ApiKey
from app.models.delivery import Delivery
from app.models.delivery_replay import DeliveryReplay
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def test_replay_foreign_keys_enforce_tenancy_and_api_key_set_null(
    db_connection,
) -> None:
    """Replay FK prevents tenant mismatch and preserves audit rows on key deletion."""
    db = Session(bind=db_connection, join_transaction_mode="create_savepoint")
    user = User(email=f"replay-owner-{uuid.uuid4()}@example.test", password_hash="hash")
    other_user = User(email=f"replay-other-{uuid.uuid4()}@example.test", password_hash="hash")
    db.add_all([user, other_user])
    db.flush()

    key = ApiKey(
        user_id=user.id,
        name="replay audit test",
        prefix=uuid.uuid4().hex[:12],
        key_hash="a" * 64,
    )
    endpoint = Endpoint(
        user_id=user.id,
        url="https://example.test/webhook",
        signing_secret_encrypted=b"encrypted",
    )
    event = Event(
        user_id=user.id,
        event_type="replay.test",
        payload={},
        payload_hash="b" * 64,
    )
    db.add_all([key, endpoint, event])
    db.flush()
    delivery = Delivery(user_id=user.id, endpoint_id=endpoint.id, event_id=event.id)
    db.add(delivery)
    db.flush()

    replay = DeliveryReplay(
        delivery_id=delivery.id,
        user_id=user.id,
        previous_status="dead",
        attempt_base=0,
        reason="manual",
        source="api",
        auth_method="api_key",
        api_key_id=key.id,
    )
    db.add(replay)
    db.flush()

    replay.idempotency_key = "replay-idempotency"
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            DeliveryReplay(
                delivery_id=delivery.id,
                user_id=user.id,
                previous_status="dead",
                attempt_base=0,
                reason="manual",
                source="api",
                auth_method="jwt",
                idempotency_key="replay-idempotency",
            )
        )
        db.flush()

    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            DeliveryReplay(
                delivery_id=delivery.id,
                user_id=other_user.id,
                previous_status="dead",
                attempt_base=0,
                reason="manual",
                source="api",
                auth_method="jwt",
            )
        )
        db.flush()

    db.delete(key)
    db.flush()
    db.refresh(replay)
    assert replay.api_key_id is None

    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(
            text("UPDATE deliveries SET replay_count = 1 WHERE id = :delivery_id"),
            {"delivery_id": delivery.id},
        )

    db.delete(delivery)
    db.flush()
    assert db.get(DeliveryReplay, replay.id) is None
    db.close()
