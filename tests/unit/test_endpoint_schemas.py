"""Endpoint and event request validation tests."""

import pytest
from app.core.config import get_settings
from app.schemas.endpoint import EndpointCreateRequest, EventIngestRequest
from pydantic import ValidationError


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/hook",
        "not-a-url",
        "http://user:password@example.com/hook",
        "http://localhost/hook",
        "http://127.0.0.1/hook",
        "http://2130706433/hook",
        "http://metadata.google.internal/hook",
        "https://example.com/hook#fragment",
    ],
)
def test_unsafe_or_malformed_endpoint_urls_are_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        EndpointCreateRequest(url=url)


def test_endpoint_subscriptions_are_normalized_and_extra_fields_rejected() -> None:
    endpoint = EndpointCreateRequest(
        url="https://hooks.example.com/receive",
        event_types=[" invoice.created "],
    )
    assert endpoint.event_types == ["invoice.created"]
    with pytest.raises(ValidationError):
        EndpointCreateRequest(url="https://hooks.example.com/receive", user_id="forged")


def test_event_request_payload_limits_and_internal_field_rejection(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "event_payload_max_bytes", 20)
    assert EventIngestRequest(event_type="invoice.created", payload={"ok": True})
    with pytest.raises(ValidationError, match="size limit"):
        EventIngestRequest(event_type="invoice.created", payload={"large": "x" * 50})
    with pytest.raises(ValidationError):
        EventIngestRequest(event_type="invoice.created", payload={}, user_id="forged")
