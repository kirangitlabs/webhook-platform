"""Pure cursor, filter, and redaction tests for delivery logs."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from app.core.redaction import redact_error_message
from app.services.deliveries import (
    decode_delivery_cursor,
    encode_delivery_cursor,
    validate_delivery_filters,
)


def test_delivery_cursor_round_trips_timezone_and_microseconds() -> None:
    created_at = datetime(2026, 12, 12, 4, 5, 6, 123456, tzinfo=UTC)
    delivery_id = uuid4()

    decoded = decode_delivery_cursor(encode_delivery_cursor(created_at, delivery_id))

    assert decoded.created_at == created_at
    assert decoded.delivery_id == delivery_id


@pytest.mark.parametrize("cursor", ["", "not-base64", "e30", "!!!!", "eyJpZCI6MX0"])
def test_malformed_delivery_cursors_are_rejected(cursor: str) -> None:
    with pytest.raises(ValueError, match="cursor"):
        decode_delivery_cursor(cursor)


def test_delivery_filter_validation_accepts_aware_dates_and_repeated_statuses() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = datetime(2026, 1, 2, tzinfo=UTC)
    statuses, event_type = validate_delivery_filters(
        statuses=["pending", "dead"],
        event_type=" order.created ",
        created_from=start,
        created_to=end,
    )
    assert statuses == ["pending", "dead"]
    assert event_type == "order.created"


@pytest.mark.parametrize(
    ("statuses", "event_type", "created_from", "created_to", "message"),
    [
        (["unknown"], None, None, None, "status"),
        (None, "   ", None, None, "event_type"),
        (None, None, datetime(2026, 1, 1), None, "timezone"),
        (
            None,
            None,
            datetime(2026, 1, 2, tzinfo=UTC),
            datetime(2026, 1, 1, tzinfo=UTC),
            "created_from",
        ),
    ],
)
def test_invalid_delivery_filters_are_rejected(
    statuses, event_type, created_from, created_to, message
) -> None:
    with pytest.raises(ValueError, match=message):
        validate_delivery_filters(
            statuses=statuses,
            event_type=event_type,
            created_from=created_from,
            created_to=created_to,
        )


def test_redaction_removes_urls_hosts_addresses_and_credentials() -> None:
    message = (
        "url=https://receiver.example.com/hook host=internal.example.net "
        "ip=203.0.113.8 ipv6=2001:db8::1 token=abcdefghijklmnopqrstuvwxyz0123456789"
    )

    result = redact_error_message(message)

    assert result is not None
    for secret in (
        "receiver.example.com",
        "internal.example.net",
        "203.0.113.8",
        "2001:db8::1",
        "abcdefghijklmnopqrstuvwxyz0123456789",
    ):
        assert secret not in result
    assert "[REDACTED_URL]" in result
    assert "[REDACTED_HOST]" in result
    assert "[REDACTED_IP]" in result
    assert "token=[REDACTED]" in result


def test_redaction_truncates_after_replacing_sensitive_values() -> None:
    result = redact_error_message("problem " * 30 + "https://secret.example.com/path")
    assert result is not None
    assert len(result) == 200
    assert "secret.example.com" not in result
    assert redact_error_message(None) is None
