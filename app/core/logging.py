"""Minimal standard-library logging configuration."""

import logging

from app.core.config import get_settings


def configure_logging() -> None:
    """Configure process-wide logging from environment settings."""
    logging.basicConfig(
        level=get_settings().log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
