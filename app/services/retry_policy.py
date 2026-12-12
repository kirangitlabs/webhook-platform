"""Pure retry classification and scheduling policy for webhook deliveries."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum

MAX_ATTEMPTS = 8
INITIAL_BACKOFF_SECONDS = 30.0
MAX_BACKOFF_SECONDS = 3600.0


class FailureClass(StrEnum):
    """Whether a delivery failure is eligible for another attempt."""

    RETRYABLE = "retryable"
    PERMANENT = "permanent"


@dataclass(frozen=True, slots=True)
class RetryDecision:
    """The pure policy result for one failed attempt."""

    should_retry: bool
    delay_seconds: float | None
    reason: str


def classify_failure(
    *, error_category: str | None = None, status_code: int | None = None
) -> FailureClass:
    """Classify a transport error or HTTP response under the approved policy."""
    if status_code is not None:
        if status_code in {408, 425, 429} or 500 <= status_code <= 599:
            return FailureClass.RETRYABLE
        # Redirects, other client errors, and unrecognized response codes are terminal.
        return FailureClass.PERMANENT

    if error_category in {"timeout", "connection_error"}:
        return FailureClass.RETRYABLE
    return FailureClass.PERMANENT


def calculate_backoff(
    attempt_number: int,
    *,
    uniform: Callable[[float, float], float],
) -> float:
    """Calculate equal-jitter backoff after a failed attempt (numbered from one)."""
    if attempt_number < 1:
        raise ValueError("attempt_number must be at least 1")

    cap = min(MAX_BACKOFF_SECONDS, INITIAL_BACKOFF_SECONDS * 2 ** (attempt_number - 1))
    jitter = uniform(0.0, cap / 2)
    if not math.isfinite(jitter) or not 0.0 <= jitter <= cap / 2:
        raise ValueError("uniform source must return a finite value within its bounds")
    return min(MAX_BACKOFF_SECONDS, cap / 2 + jitter)


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse Retry-After delta-seconds or HTTP-date, capped at one hour.

    HTTP dates require an explicit timezone-aware ``now`` value so this helper stays
    deterministic. Invalid, negative, non-finite, or timezone-naive inputs are ignored.
    """
    if value is None:
        return None

    value = value.strip()
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None or now is None or now.tzinfo is None:
            return None
        seconds = (retry_at.astimezone(UTC) - now.astimezone(UTC)).total_seconds()

    if not math.isfinite(seconds) or seconds < 0:
        return None
    return min(seconds, MAX_BACKOFF_SECONDS)


def decide_retry(
    *,
    attempt_number: int,
    error_category: str | None = None,
    status_code: int | None = None,
    retry_after: str | None = None,
    now: datetime | None = None,
    uniform: Callable[[float, float], float],
) -> RetryDecision:
    """Decide whether to retry a failure and, when eligible, its delay."""
    if not 1 <= attempt_number <= MAX_ATTEMPTS:
        raise ValueError(f"attempt_number must be between 1 and {MAX_ATTEMPTS}")

    failure_class = classify_failure(error_category=error_category, status_code=status_code)
    if failure_class is FailureClass.PERMANENT:
        return RetryDecision(False, None, "permanent_failure")
    if attempt_number == MAX_ATTEMPTS:
        return RetryDecision(False, None, "maximum_attempts_reached")

    delay = calculate_backoff(attempt_number, uniform=uniform)
    if status_code == 429:
        server_delay = parse_retry_after(retry_after, now=now)
        if server_delay is not None:
            delay = min(MAX_BACKOFF_SECONDS, max(delay, server_delay))
    return RetryDecision(True, delay, "retryable_failure")
