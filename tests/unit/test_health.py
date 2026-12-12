"""Health endpoint tests."""

from unittest.mock import MagicMock, patch

from app.api.routes.health import readiness
from fastapi import HTTPException


def test_liveness_returns_ok(client) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_success() -> None:
    db = MagicMock()
    redis = MagicMock()
    redis.ping.return_value = True
    with patch("app.api.routes.health.Redis.from_url", return_value=redis):
        assert readiness(db) == {"status": "ready"}
    db.execute.assert_called_once()
    redis.close.assert_called_once()


def test_readiness_database_failure() -> None:
    db = MagicMock()
    db.execute.side_effect = RuntimeError("database down")
    try:
        readiness(db)
    except HTTPException as exc:
        assert exc.status_code == 503
    else:
        raise AssertionError("expected database failure to return 503")


def test_readiness_redis_failure() -> None:
    db = MagicMock()
    redis = MagicMock()
    redis.ping.side_effect = RuntimeError("redis down")
    with patch("app.api.routes.health.Redis.from_url", return_value=redis):
        try:
            readiness(db)
        except HTTPException as exc:
            assert exc.status_code == 503
        else:
            raise AssertionError("expected Redis failure to return 503")
    redis.close.assert_called_once()
