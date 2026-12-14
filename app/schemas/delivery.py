"""Allowlisted delivery log responses."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

DeliveryStatus = Literal["pending", "retrying", "succeeded", "dead"]


class DeliveryLastAttempt(BaseModel):
    """Safe summary of the highest numbered attempt."""

    model_config = ConfigDict(extra="forbid")

    attempt_number: int
    outcome: str
    http_status: int | None
    error_category: str | None
    completed_at: datetime | None


class DeliveryListItem(BaseModel):
    """Delivery fields safe for tenant-scoped list and detail responses."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    event_id: UUID
    event_type: str
    endpoint_id: UUID
    endpoint_name: str | None
    status: DeliveryStatus
    attempt_count: int
    replay_count: int
    last_attempt: DeliveryLastAttempt | None
    next_attempt_at: datetime | None
    created_at: datetime


class DeliveryDetailItem(DeliveryListItem):
    """Delivery list fields plus current detail state."""

    updated_at: datetime
    in_flight: bool


class DeliveryPage(BaseModel):
    """Keyset-paginated delivery list."""

    model_config = ConfigDict(extra="forbid")

    items: list[DeliveryListItem]
    next_cursor: str | None


class DeliveryAttemptItem(BaseModel):
    """Allowlisted outcome and timing data for one delivery attempt."""

    model_config = ConfigDict(extra="forbid")

    attempt_number: int
    replay_generation: int
    outcome: str
    http_status: int | None
    error_category: str | None
    error_message: str | None
    started_at: datetime
    completed_at: datetime | None
    duration_ms: float | None


class DeliveryAttemptsResponse(BaseModel):
    """Attempt history in ascending attempt-number order."""

    model_config = ConfigDict(extra="forbid")

    items: list[DeliveryAttemptItem]


class DeliveryReplayRequest(BaseModel):
    """Validated user supplied replay reason."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=255)

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class DeliveryReplayResponse(BaseModel):
    """Persisted acceptance information for one replay request."""

    model_config = ConfigDict(extra="forbid")

    replay_id: UUID
    delivery_id: UUID
    status: Literal["accepted"]
    requested_at: datetime
    attempt_base: int


class BulkDeliveryReplayRequest(DeliveryReplayRequest):
    """Replay a bounded set of existing deliveries."""

    delivery_ids: list[UUID] = Field(min_length=1, max_length=100)

    @field_validator("delivery_ids")
    @classmethod
    def unique_delivery_ids(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("delivery_ids must not contain duplicates")
        return value


class DeliveryReplayItem(BaseModel):
    """Outcome for one delivery in a bulk or event replay."""

    model_config = ConfigDict(extra="forbid")

    delivery_id: UUID
    status: Literal["accepted", "rejected"]
    replay_id: UUID | None = None
    requested_at: datetime | None = None
    attempt_base: int | None = None
    reason: str | None = None


class DeliveryReplayBatchResponse(BaseModel):
    """Itemized replay outcomes."""

    model_config = ConfigDict(extra="forbid")

    items: list[DeliveryReplayItem]
