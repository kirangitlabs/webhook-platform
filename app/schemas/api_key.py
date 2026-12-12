"""API key request and response schemas."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ApiKeyCreateRequest(BaseModel):
    """Name for a newly issued key."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)


class ApiKeyCreateResponse(BaseModel):
    """New API key details, including the raw value shown once."""

    id: uuid.UUID
    name: str
    prefix: str
    key: str
    created_at: datetime


class ApiKeyResponse(BaseModel):
    """Safe API key details that never include raw key material."""

    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyWhoAmIResponse(BaseModel):
    """Identity details returned by the API key diagnostic route."""

    user_id: uuid.UUID
    api_key_id: uuid.UUID
