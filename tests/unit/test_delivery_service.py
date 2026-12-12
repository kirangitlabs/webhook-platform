"""Delivery worker service tests using an in-process HTTP receiver."""

import hashlib
import hmac
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
import respx
from app.services.delivery import process_delivery


def test_delivery_posts_signed_body_and_persists_attempt(monkeypatch, caplog) -> None:
    delivery_id = uuid4()
    endpoint_id = uuid4()
    secret = "unit-test-signing-secret"
    body_payload = {"order_id": "ord_123", "total": 42}
    delivery = SimpleNamespace(
        id=delivery_id,
        status="pending",
        next_attempt_at=None,
        lease_expires_at=None,
        lease_token=None,
    )
    endpoint = SimpleNamespace(
        id=endpoint_id,
        url="https://receiver.example.test/hook",
        signing_secret_encrypted=b"encrypted",
    )
    event = SimpleNamespace(payload=body_payload)
    db = MagicMock()
    db.__enter__.return_value = db
    db.execute.return_value.one_or_none.return_value = (delivery, endpoint, event)
    db.execute.return_value.rowcount = 1
    db.scalar.side_effect = [datetime.now(UTC), 0, datetime.now(UTC), delivery_id]
    monkeypatch.setattr("app.services.delivery.SessionLocal", lambda: db)
    monkeypatch.setattr("app.services.delivery.decrypt_endpoint_secret", lambda *_: secret)

    with respx.mock(assert_all_called=True) as router:
        route = router.post(endpoint.url).mock(return_value=httpx.Response(202))
        result = process_delivery(delivery_id)

    request = route.calls.last.request
    raw_body = json.dumps(body_payload, ensure_ascii=False, separators=(",", ":")).encode()
    timestamp, signature = request.headers["X-Webhook-Signature"].split(",v1=")
    timestamp = timestamp.removeprefix("t=")
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha256)
    assert request.content == raw_body
    assert signature == expected.hexdigest()
    assert request.headers["X-Webhook-Delivery-Id"] == str(delivery_id)
    assert result == "succeeded"
    assert delivery.status == "succeeded"
    attempt = db.add.call_args.args[0]
    assert attempt.attempt_number == 1
    assert attempt.response_status_code == 202
    assert attempt.completed_at >= attempt.started_at
    assert attempt.response_duration_ms >= 0
    assert attempt.outcome == "succeeded"
    assert attempt.error_category is None
    assert secret not in caplog.text
    assert "ord_123" not in caplog.text
    assert endpoint.url not in caplog.text
    assert db.commit.call_count == 2
    db.__exit__.assert_called_once()


def test_failure_to_persist_claim_does_not_send_http_request(monkeypatch) -> None:
    delivery_id = uuid4()
    delivery = SimpleNamespace(
        id=delivery_id,
        status="pending",
        next_attempt_at=None,
        lease_expires_at=None,
        lease_token=None,
    )
    endpoint = SimpleNamespace(
        id=uuid4(),
        url="https://receiver.example.test/hook",
        signing_secret_encrypted=b"encrypted",
    )
    event = SimpleNamespace(payload={"order_id": "ord_456"})
    db = MagicMock()
    db.__enter__.return_value = db
    db.execute.return_value.one_or_none.return_value = (delivery, endpoint, event)
    db.scalar.side_effect = [datetime.now(UTC), 0, datetime.now(UTC)]
    db.commit.side_effect = RuntimeError("database unavailable")
    monkeypatch.setattr("app.services.delivery.SessionLocal", lambda: db)
    monkeypatch.setattr("app.services.delivery.decrypt_endpoint_secret", lambda *_: "secret")

    with respx.mock(assert_all_called=False) as router:
        route = router.post(endpoint.url).mock(return_value=httpx.Response(200))
        with pytest.raises(RuntimeError, match="database unavailable"):
            process_delivery(delivery_id)

    assert route.call_count == 0
    db.__exit__.assert_called_once()
