"""Endpoint create, update, and response schemas."""

import ipaddress
import json
import socket
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator

from app.core.config import get_settings


def validate_endpoint_url(value: AnyHttpUrl) -> AnyHttpUrl:
    """Allow HTTP(S) URLs while rejecting malformed and obvious local targets."""
    parts = urlsplit(str(value))
    hostname = parts.hostname
    if len(str(value)) > 2048:
        raise ValueError("Endpoint URL must not exceed 2048 characters")
    if parts.scheme not in {"http", "https"} or not hostname:
        raise ValueError("Endpoint URL must use http or https")
    if parts.username is not None or parts.password is not None:
        raise ValueError("Endpoint URL must not include credentials")
    if parts.fragment:
        raise ValueError("Endpoint URL must not include a fragment")
    normalized_host = hostname.rstrip(".").lower()
    if normalized_host in {"localhost", "localhost.localdomain"} or normalized_host.endswith(
        (".localhost", ".local", ".internal", ".home.arpa")
    ):
        raise ValueError("Endpoint URL must not target a local hostname")
    try:
        address = ipaddress.ip_address(normalized_host)
    except ValueError:
        try:
            socket.inet_aton(normalized_host)
        except OSError:
            pass
        else:
            raise ValueError("Endpoint URL must use a canonical IP address") from None
    else:
        if not address.is_global:
            raise ValueError("Endpoint URL must not target a non-public IP address")
    return value


class EndpointCreateRequest(BaseModel):
    """Client-controlled endpoint configuration."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    url: AnyHttpUrl
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    event_types: list[str] | None = Field(default=None, max_length=100)

    _validate_url = field_validator("url")(validate_endpoint_url)

    @field_validator("event_types")
    @classmethod
    def validate_event_types(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized = [item.strip() for item in value]
        if any(not item or len(item) > 255 for item in normalized):
            raise ValueError(
                "Event type subscriptions must be non-empty and at most 255 characters"
            )
        if len(set(normalized)) != len(normalized):
            raise ValueError("Event type subscriptions must not contain duplicates")
        return normalized


class EndpointUpdateRequest(BaseModel):
    """Partial endpoint configuration update; internal fields are forbidden."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    url: AnyHttpUrl = None  # type: ignore[assignment]
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    event_types: list[str] | None = Field(default=None, max_length=100)
    is_active: bool = None  # type: ignore[assignment]

    _validate_url = field_validator("url")(validate_endpoint_url)

    @field_validator("event_types")
    @classmethod
    def validate_event_types(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized = [item.strip() for item in value]
        if any(not item or len(item) > 255 for item in normalized):
            raise ValueError(
                "Event type subscriptions must be non-empty and at most 255 characters"
            )
        if len(set(normalized)) != len(normalized):
            raise ValueError("Event type subscriptions must not contain duplicates")
        return normalized


class EndpointResponse(BaseModel):
    """Public endpoint fields; encrypted secret material is never serialized."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    url: str
    name: str | None
    description: str | None
    event_types: list[str] | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class EndpointCreatedResponse(EndpointResponse):
    """Endpoint response with the newly generated secret shown exactly once."""

    signing_secret: str


class EventIngestRequest(BaseModel):
    """An event type and JSON object payload, with no client-set internal fields."""

    model_config = ConfigDict(extra="forbid")

    event_type: str = Field(min_length=1, max_length=255)
    payload: dict[str, Any]

    @field_validator("event_type")
    @classmethod
    def validate_event_type(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Event type must not be empty")
        return normalized

    @field_validator("payload")
    @classmethod
    def validate_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError("Payload must contain only finite JSON values") from None
        if len(encoded.encode("utf-8")) > get_settings().event_payload_max_bytes:
            raise ValueError("Payload exceeds the configured size limit")
        return value


class EventIngestResponse(BaseModel):
    """Accepted event summary, including the number of pending deliveries."""

    id: UUID
    status: str
    pending_deliveries: int
