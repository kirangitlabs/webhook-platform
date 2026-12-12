"""FastAPI application entry point."""

from fastapi import FastAPI

from app.api.router import api_router
from app.core.logging import configure_logging

configure_logging()
app = FastAPI(title="Webhook Platform", version="0.1.0")
app.include_router(api_router)
