"""Top-level API router."""

from fastapi import APIRouter

from app.api.routes.api_key_diagnostic import router as api_key_diagnostic_router
from app.api.routes.api_keys import router as api_keys_router
from app.api.routes.auth import router as auth_router
from app.api.routes.health import router as health_router

api_router = APIRouter()
api_router.include_router(health_router, tags=["health"])
api_router.include_router(auth_router, prefix="/v1/auth", tags=["authentication"])
api_router.include_router(api_keys_router, prefix="/v1/api-keys", tags=["API keys"])
api_router.include_router(
    api_key_diagnostic_router, prefix="/v1/api-key", tags=["API key diagnostics"]
)
