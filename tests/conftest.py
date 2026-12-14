"""Shared HTTP and real-PostgreSQL integration fixtures."""

import base64
import os
import secrets
from collections.abc import Generator
from pathlib import Path

import pytest

os.environ.setdefault(
    "ENDPOINT_ENCRYPTION_KEY",
    base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
)

from alembic import command
from alembic.config import Config
from app.api.deps import get_db
from app.core.config import get_settings
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """Create an HTTP client without requiring a database connection."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def test_engine() -> Generator[Engine, None, None]:
    """Apply Alembic migrations to the dedicated TEST_DATABASE_URL database."""
    settings = get_settings()
    database_url = settings.test_database_url
    if not database_url:
        pytest.skip("set TEST_DATABASE_URL to run PostgreSQL integration tests")
    test_url = make_url(database_url)
    application_url = make_url(settings.database_url)
    if (test_url.host, test_url.port, test_url.database) == (
        application_url.host,
        application_url.port,
        application_url.database,
    ):
        raise RuntimeError("TEST_DATABASE_URL must point to a database separate from DATABASE_URL")
    engine = create_engine(database_url, pool_pre_ping=True)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    yield engine
    engine.dispose()


@pytest.fixture
def db_connection(test_engine: Engine) -> Generator:
    """Wrap an integration test in a PostgreSQL transaction for final rollback."""
    connection = test_engine.connect()
    transaction = connection.begin()
    try:
        yield connection
    finally:
        transaction.rollback()
        connection.close()


@pytest.fixture
def db_session(db_connection) -> Generator[Session, None, None]:
    """Provide a database session bound to the integration transaction."""
    db = Session(
        bind=db_connection,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def db_client(db_connection, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    """Override request sessions to use the isolated integration transaction."""
    monkeypatch.setattr(
        "app.services.events.enqueue_delivery",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "app.services.delivery_replays.enqueue_delivery", lambda *args, **kwargs: None
    )

    def override_get_db() -> Generator[Session, None, None]:
        db = Session(
            bind=db_connection,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)
