"""Pure delivery retry policy tests."""

from datetime import UTC, datetime

import pytest
from app.services.retry_policy import (
    MAX_ATTEMPTS,
    MAX_BACKOFF_SECONDS,
    FailureClass,
    calculate_backoff,
    classify_failure,
    decide_retry,
    parse_retry_after,
)


@pytest.mark.parametrize(
    ("error_category", "status_code", "expected"),
    [
        ("timeout", None, FailureClass.RETRYABLE),
        ("connection_error", None, FailureClass.RETRYABLE),
        ("request_error", None, FailureClass.PERMANENT),
        (None, 408, FailureClass.RETRYABLE),
        (None, 425, FailureClass.RETRYABLE),
        (None, 429, FailureClass.RETRYABLE),
        (None, 500, FailureClass.RETRYABLE),
        (None, 599, FailureClass.RETRYABLE),
        (None, 301, FailureClass.PERMANENT),
        (None, 400, FailureClass.PERMANENT),
        (None, 404, FailureClass.PERMANENT),
        (None, 499, FailureClass.PERMANENT),
        (None, None, FailureClass.PERMANENT),
    ],
)
def test_classifies_failures(error_category, status_code, expected) -> None:
    assert classify_failure(error_category=error_category, status_code=status_code) is expected


@pytest.mark.parametrize(
    ("attempt_number", "cap"),
    [(1, 30), (2, 60), (3, 120), (4, 240), (7, 1920), (8, 3600), (20, 3600)],
)
def test_equal_jitter_backoff_bounds_and_cap(attempt_number, cap) -> None:
    low = calculate_backoff(attempt_number, uniform=lambda _a, _b: 0)
    high = calculate_backoff(attempt_number, uniform=lambda _a, b: b)

    assert low == cap / 2
    assert high == cap
    assert cap <= MAX_BACKOFF_SECONDS


def test_first_retry_is_between_15_and_30_seconds() -> None:
    assert calculate_backoff(1, uniform=lambda _a, _b: 0) == 15
    assert calculate_backoff(1, uniform=lambda _a, b: b) == 30


def test_backoff_uses_injected_random_source() -> None:
    bounds = []

    def midpoint(low, high):
        bounds.append((low, high))
        return (low + high) / 2

    assert calculate_backoff(2, uniform=midpoint) == 45
    assert bounds == [(0.0, 30.0)]


@pytest.mark.parametrize(
    ("attempt_number", "uniform_value"),
    [(0, 0), (-1, 0), (1, -0.1), (1, 15.1), (1, float("inf")), (1, float("nan"))],
)
def test_backoff_rejects_invalid_inputs(attempt_number, uniform_value) -> None:
    with pytest.raises(ValueError):
        calculate_backoff(attempt_number, uniform=lambda _a, _b: uniform_value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("30", 30),
        ("7200", 3600),
        ("0", 0),
        ("-1", None),
        ("inf", None),
        ("not-a-date", None),
        ("", None),
        (None, None),
    ],
)
def test_parses_retry_after_delta_seconds_safely(value, expected) -> None:
    assert parse_retry_after(value) == expected


def test_parses_http_date_retry_after_using_explicit_now() -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

    assert parse_retry_after("Sat, 12 Dec 2026 12:00:45 GMT", now=now) == 45
    assert parse_retry_after("Sat, 12 Dec 2026 14:00:00 GMT", now=now) == 3600
    assert parse_retry_after("Sat, 12 Dec 2026 11:59:00 GMT", now=now) is None
    assert parse_retry_after("Sat, 12 Dec 2026 12:01:00 GMT") is None


def test_permanent_failures_are_terminal_without_delay() -> None:
    decision = decide_retry(attempt_number=1, status_code=422, uniform=lambda _a, _b: 0)

    assert not decision.should_retry
    assert decision.delay_seconds is None
    assert decision.reason == "permanent_failure"


def test_retryable_failure_uses_equal_jitter() -> None:
    decision = decide_retry(
        attempt_number=1,
        error_category="timeout",
        uniform=lambda _a, b: b,
    )

    assert decision.should_retry
    assert decision.delay_seconds == 30
    assert decision.reason == "retryable_failure"


def test_retry_after_429_takes_precedence_when_longer_and_is_capped() -> None:
    decision = decide_retry(
        attempt_number=1,
        status_code=429,
        retry_after="7200",
        uniform=lambda _a, b: b,
    )

    assert decision.should_retry
    assert decision.delay_seconds == MAX_BACKOFF_SECONDS


def test_retry_after_429_does_not_shorten_policy_backoff() -> None:
    decision = decide_retry(
        attempt_number=1,
        status_code=429,
        retry_after="2",
        uniform=lambda _a, _b: 0,
    )

    assert decision.should_retry
    assert decision.delay_seconds == 15


def test_retry_after_is_ignored_for_statuses_other_than_429() -> None:
    decision = decide_retry(
        attempt_number=1,
        status_code=503,
        retry_after="300",
        uniform=lambda _a, _b: 0,
    )

    assert decision.delay_seconds == 15


def test_eighth_attempt_is_terminal_for_retryable_failure() -> None:
    decision = decide_retry(
        attempt_number=MAX_ATTEMPTS,
        status_code=503,
        uniform=lambda _a, _b: 0,
    )

    assert not decision.should_retry
    assert decision.delay_seconds is None
    assert decision.reason == "maximum_attempts_reached"


@pytest.mark.parametrize("attempt_number", [0, MAX_ATTEMPTS + 1])
def test_retry_decision_rejects_attempt_outside_allowed_range(attempt_number) -> None:
    with pytest.raises(ValueError):
        decide_retry(
            attempt_number=attempt_number,
            status_code=503,
            uniform=lambda _a, _b: 0,
        )
