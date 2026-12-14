"""Pure replay request and response validation tests."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from app.schemas.delivery import DeliveryReplayRequest, DeliveryReplayResponse
from app.services.delivery_replays import ReplayError, normalize_idempotency_key
from pydantic import ValidationError


def test_replay_reason_is_trimmed_and_length_is_checked_after_trimming() -> None:
    request = DeliveryReplayRequest(reason="  manual operator replay  ")
    assert request.reason == "manual operator replay"
    assert DeliveryReplayRequest(reason=f"  {'x' * 255}  ").reason == "x" * 255
    with pytest.raises(ValidationError):
        DeliveryReplayRequest(reason=" " * 255)
    with pytest.raises(ValidationError):
        DeliveryReplayRequest(reason="x" * 256)


@pytest.mark.parametrize("value", [None, "", "   ", "x" * 256])
def test_idempotency_key_rejects_empty_or_overlong_normalized_values(value: str | None) -> None:
    if value is None:
        assert normalize_idempotency_key(value) is None
    else:
        with pytest.raises(ReplayError):
            normalize_idempotency_key(value)


def test_idempotency_key_trims_without_changing_case() -> None:
    assert normalize_idempotency_key("  Case-Sensitive  ") == "Case-Sensitive"


def test_replay_response_allowlists_persisted_fields() -> None:
    response = DeliveryReplayResponse(
        replay_id=uuid4(),
        delivery_id=uuid4(),
        status="accepted",
        requested_at=datetime.now(UTC),
        attempt_base=9,
    )
    assert set(response.model_dump()) == {
        "replay_id",
        "delivery_id",
        "status",
        "requested_at",
        "attempt_base",
    }
