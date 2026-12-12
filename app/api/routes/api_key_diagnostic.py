"""Diagnostic endpoint for confirming API key identity."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import ApiKeyIdentity, get_api_key_identity
from app.schemas.api_key import ApiKeyWhoAmIResponse

router = APIRouter()


@router.get("/whoami", response_model=ApiKeyWhoAmIResponse)
def whoami(
    identity: Annotated[ApiKeyIdentity, Depends(get_api_key_identity)],
) -> ApiKeyWhoAmIResponse:
    """Confirm which user and key authenticated this diagnostic request."""
    return ApiKeyWhoAmIResponse(user_id=identity.user.id, api_key_id=identity.api_key.id)
