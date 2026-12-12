"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.router import api_router
from app.core.config import get_settings
from app.core.endpoint_secrets import validate_endpoint_encryption_key
from app.core.logging import configure_logging
from app.core.security import validate_secret_key

configure_logging()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Validate production signing configuration before serving requests."""
    validate_secret_key(get_settings())
    validate_endpoint_encryption_key()
    yield


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    application = FastAPI(title="Webhook Platform", version="0.1.0", lifespan=lifespan)
    application.include_router(api_router)
    return application


app = create_app()
