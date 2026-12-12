"""HTTP-level readiness endpoint coverage."""

from unittest.mock import MagicMock, patch

from app.db.session import get_db
from app.main import app


def test_readiness_endpoint_success(client) -> None:
    db = MagicMock()
    app.dependency_overrides[get_db] = lambda: db
    redis = MagicMock()
    redis.ping.return_value = True
    try:
        with patch("app.api.routes.health.Redis.from_url", return_value=redis):
            response = client.get("/health/ready")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_readiness_endpoint_dependency_failure(client) -> None:
    db = MagicMock()
    db.execute.side_effect = RuntimeError("database down")
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = client.get("/health/ready")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503


def test_readiness_endpoint_redis_failure(client) -> None:
    db = MagicMock()
    app.dependency_overrides[get_db] = lambda: db
    redis = MagicMock()
    redis.ping.side_effect = RuntimeError("redis down")
    try:
        with patch("app.api.routes.health.Redis.from_url", return_value=redis):
            response = client.get("/health/ready")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
