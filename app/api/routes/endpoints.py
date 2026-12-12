"""Tenant-scoped webhook endpoint management routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.endpoint import Endpoint
from app.models.user import User
from app.schemas.endpoint import (
    EndpointCreatedResponse,
    EndpointCreateRequest,
    EndpointResponse,
    EndpointUpdateRequest,
)
from app.services.endpoints import (
    create_endpoint,
    deactivate_endpoint,
    get_endpoint,
    list_endpoints,
    update_endpoint,
)

router = APIRouter()


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Endpoint not found")


@router.post("", response_model=EndpointCreatedResponse, status_code=status.HTTP_201_CREATED)
def create(
    payload: EndpointCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> EndpointCreatedResponse:
    """Create an endpoint and disclose its raw signing secret exactly once."""
    endpoint, secret = create_endpoint(
        db,
        current_user.id,
        url=str(payload.url),
        name=payload.name,
        description=payload.description,
        event_types=payload.event_types,
    )
    public_fields = EndpointResponse.model_validate(endpoint).model_dump()
    return EndpointCreatedResponse(
        **public_fields,
        signing_secret=secret,
    )


@router.get("", response_model=list[EndpointResponse])
def list_for_user(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[Endpoint]:
    """List endpoints belonging only to the authenticated user."""
    return list_endpoints(db, current_user.id)


@router.get("/{endpoint_id}", response_model=EndpointResponse)
def retrieve(
    endpoint_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Endpoint:
    """Retrieve a tenant-owned endpoint without secret material."""
    endpoint = get_endpoint(db, current_user.id, endpoint_id)
    if endpoint is None:
        raise _not_found()
    return endpoint


@router.patch("/{endpoint_id}", response_model=EndpointResponse)
def update(
    endpoint_id: UUID,
    payload: EndpointUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Endpoint:
    """Update a tenant-owned endpoint; signing secrets cannot be changed here."""
    updates = payload.model_dump(exclude_unset=True)
    if "url" in updates and updates["url"] is not None:
        updates["url"] = str(updates["url"])
    endpoint = update_endpoint(db, current_user.id, endpoint_id, updates)
    if endpoint is None:
        raise _not_found()
    return endpoint


@router.delete("/{endpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(
    endpoint_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Deactivate an endpoint while retaining records referenced by deliveries."""
    if not deactivate_endpoint(db, current_user.id, endpoint_id):
        raise _not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
