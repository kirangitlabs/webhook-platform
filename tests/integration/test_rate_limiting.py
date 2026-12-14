"""PostgreSQL-backed rate limiter API, reset, isolation, and concurrency tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from app.core.config import Settings
from app.main import app
from app.models.rate_limit_counter import RateLimitCounter
from app.services.rate_limiting import (
    RateLimitUnavailable,
    check_rate_limit,
)
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import sessionmaker

from tests.integration.helpers import create_authenticated_user


def _settings(*, login_limit: int = 10, event_limit: int = 120) -> Settings:
    return Settings(
        _env_file=None,
        rate_limit_window_seconds=60,
        login_rate_limit_requests=login_limit,
        event_rate_limit_requests=event_limit,
    )


def test_login_counts_failed_attempts_and_returns_retry_after(db_client, monkeypatch) -> None:
    settings = _settings(login_limit=1)
    monkeypatch.setattr("app.api.routes.auth.get_settings", lambda: settings)
    body = {"email": "missing@example.com", "password": "wrong-password"}

    first = db_client.post("/v1/auth/login", json=body)
    limited = db_client.post("/v1/auth/login", json=body)
    with TestClient(app, client=("198.51.100.17", 54321)) as second_ip_client:
        different_ip = second_ip_client.post("/v1/auth/login", json=body)

    assert first.status_code == different_ip.status_code == 401
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["retry-after"]) <= 60


def test_event_limit_is_per_user_and_idempotency_still_replays(db_client, monkeypatch) -> None:
    settings = _settings(event_limit=1)
    monkeypatch.setattr("app.api.routes.events.get_settings", lambda: settings)
    _user_a, token_a = create_authenticated_user(db_client, "limited-a@example.com")
    _user_b, token_b = create_authenticated_user(db_client, "limited-b@example.com")
    payload = {"event_type": "order.created", "payload": {"order_id": "same"}}
    headers = {"Authorization": f"Bearer {token_a}", "Idempotency-Key": "same-key"}

    first = db_client.post("/v1/events", json=payload, headers=headers)
    duplicate = db_client.post("/v1/events", json=payload, headers=headers)
    distinct_event = db_client.post(
        "/v1/events",
        json={"event_type": "order.updated", "payload": {"order_id": "new"}},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    other_user = db_client.post(
        "/v1/events", json=payload, headers={"Authorization": f"Bearer {token_b}"}
    )

    assert first.status_code == 202
    assert duplicate.status_code == 200
    assert distinct_event.status_code == 429
    assert 1 <= int(distinct_event.headers["retry-after"]) <= 60
    assert other_user.status_code == 202


def test_rate_limit_window_resets(db_session) -> None:
    identity = f"reset-{uuid4()}"
    first = check_rate_limit(
        db_session, scope="unit", identity=identity, limit=1, window_seconds=60
    )
    assert first.allowed
    db_session.execute(
        update(RateLimitCounter)
        .where(RateLimitCounter.scope == "unit")
        .values(window_start=RateLimitCounter.window_start - timedelta(seconds=120))
    )
    db_session.commit()

    reset = check_rate_limit(
        db_session, scope="unit", identity=identity, limit=1, window_seconds=60
    )
    assert reset.allowed


def test_distinct_identities_have_separate_counters(db_session) -> None:
    ip_a = check_rate_limit(
        db_session, scope="login_ip", identity="192.0.2.1", limit=1, window_seconds=60
    )
    ip_b = check_rate_limit(
        db_session, scope="login_ip", identity="192.0.2.2", limit=1, window_seconds=60
    )
    user_a = check_rate_limit(
        db_session, scope="event_user", identity="user-a", limit=1, window_seconds=60
    )
    user_b = check_rate_limit(
        db_session, scope="event_user", identity="user-b", limit=1, window_seconds=60
    )
    assert all(result.allowed for result in (ip_a, ip_b, user_a, user_b))


def test_concurrent_requests_cannot_exceed_limit(test_engine) -> None:
    identity = f"concurrent-{uuid4()}"
    sessions = sessionmaker(bind=test_engine, expire_on_commit=False)

    def consume(_index: int) -> bool:
        with sessions() as db:
            return check_rate_limit(
                db,
                scope="concurrent",
                identity=identity,
                limit=5,
                window_seconds=60,
            ).allowed

    with ThreadPoolExecutor(max_workers=12) as pool:
        decisions = list(pool.map(consume, range(24)))
    assert sum(decisions) == 5


def test_limiter_database_failure_fails_closed() -> None:
    class BrokenSession:
        def execute(self, _statement):
            raise RuntimeError("database unavailable")

        def rollback(self):
            pass

    try:
        check_rate_limit(
            BrokenSession(), scope="unit", identity="broken", limit=1, window_seconds=60
        )
    except RateLimitUnavailable:
        pass
    else:
        raise AssertionError("database failure did not fail closed")


def test_limiter_database_failure_returns_503(db_client, monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise RateLimitUnavailable

    monkeypatch.setattr("app.api.routes.auth.check_rate_limit", fail)
    response = db_client.post(
        "/v1/auth/login", json={"email": "x@example.com", "password": "wrong-password"}
    )
    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
