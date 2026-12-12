"""Reusable tenant-scoped SQL statement helpers."""

from typing import Any
from uuid import UUID

from sqlalchemy import Select


def user_owned[ModelT](statement: Select[Any], model: type[ModelT], user_id: UUID) -> Select[Any]:
    """Scope a future or current user-owned resource query to one tenant."""
    return statement.where(model.user_id == user_id)  # type: ignore[attr-defined]
