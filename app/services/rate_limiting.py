"""Atomic PostgreSQL fixed-window rate limiting."""

import hashlib
import math
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.rate_limit_counter import RateLimitCounter


@dataclass(frozen=True)
class RateLimitDecision:
    """Whether a request is allowed and the retry delay when it is not."""

    allowed: bool
    retry_after: int


class RateLimitUnavailable(Exception):
    """Raised when the limiter cannot safely reach its PostgreSQL store."""


def check_rate_limit(
    db: Session, *, scope: str, identity: str, limit: int, window_seconds: int
) -> RateLimitDecision:
    """Atomically consume one request from a fixed window, failing closed on DB errors."""
    key_hash = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    table = RateLimitCounter.__table__
    window_start = func.to_timestamp(
        func.floor(func.extract("epoch", func.clock_timestamp()) / window_seconds) * window_seconds
    )
    expired_before = window_start - timedelta(seconds=window_seconds)
    cleanup = delete(table).where(table.c.window_start < expired_before)
    statement = insert(table).values(
        scope=scope,
        key_hash=key_hash,
        window_start=window_start,
        request_count=1,
    )
    statement = statement.on_conflict_do_update(
        constraint="uq_rate_limit_scope_key",
        set_={
            "request_count": case(
                (statement.excluded.window_start > table.c.window_start, 1),
                (
                    (statement.excluded.window_start == table.c.window_start)
                    & (table.c.request_count <= limit),
                    table.c.request_count + 1,
                ),
                else_=table.c.request_count,
            ),
            "window_start": func.greatest(table.c.window_start, statement.excluded.window_start),
        },
    ).returning(table.c.request_count, table.c.window_start)
    try:
        db.execute(cleanup)
        count, starts_at = db.execute(statement).one()
        database_now = db.scalar(select(func.clock_timestamp()))
        db.commit()
    except Exception as exc:
        db.rollback()
        raise RateLimitUnavailable from exc

    retry_after = max(
        1,
        math.ceil((starts_at + timedelta(seconds=window_seconds) - database_now).total_seconds()),
    )
    return RateLimitDecision(allowed=count <= limit, retry_after=retry_after)
