"""Declarative base and model metadata."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Base for future SQLAlchemy models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# Ensure Alembic sees every mapped table when it imports Base.metadata.
from app.models import api_key as _api_key  # noqa: E402,F401
from app.models import delivery as _delivery  # noqa: E402,F401
from app.models import delivery_attempt as _delivery_attempt  # noqa: E402,F401
from app.models import delivery_replay as _delivery_replay  # noqa: E402,F401
from app.models import endpoint as _endpoint  # noqa: E402,F401
from app.models import event as _event  # noqa: E402,F401
from app.models import rate_limit_counter as _rate_limit_counter  # noqa: E402,F401
from app.models import user as _user  # noqa: E402,F401
