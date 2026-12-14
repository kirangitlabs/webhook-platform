"""Tenant-scoped delivery and attempt log endpoints."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import AuthenticatedIdentity, get_authenticated_identity, get_db
from app.schemas.delivery import (
    BulkDeliveryReplayRequest,
    DeliveryAttemptsResponse,
    DeliveryDetailItem,
    DeliveryPage,
    DeliveryReplayBatchResponse,
    DeliveryReplayRequest,
    DeliveryReplayResponse,
)
from app.services.deliveries import (
    decode_delivery_cursor,
    get_delivery,
    list_deliveries,
    list_delivery_attempts,
    validate_delivery_filters,
)
from app.services.delivery_replays import (
    ReplayError,
    request_delivery_replay,
    request_delivery_replays,
)

router = APIRouter()


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Delivery not found")


@router.get("", response_model=DeliveryPage)
def list_for_user(
    identity: Annotated[AuthenticatedIdentity, Depends(get_authenticated_identity)],
    db: Annotated[Session, Depends(get_db)],
    status_filter: Annotated[list[str] | None, Query(alias="status")] = None,
    endpoint_id: UUID | None = None,
    event_id: UUID | None = None,
    event_type: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
) -> DeliveryPage:
    """List authenticated-tenant deliveries with keyset pagination."""
    try:
        statuses, normalized_event_type = validate_delivery_filters(
            statuses=status_filter,
            event_type=event_type,
            created_from=created_from,
            created_to=created_to,
        )
        decoded_cursor = decode_delivery_cursor(cursor) if cursor is not None else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return list_deliveries(
        db,
        identity.user.id,
        statuses=statuses,
        endpoint_id=endpoint_id,
        event_id=event_id,
        event_type=normalized_event_type,
        created_from=created_from,
        created_to=created_to,
        limit=limit,
        cursor=decoded_cursor,
    )


@router.post("/replay", response_model=DeliveryReplayBatchResponse, status_code=202)
def replay_many(
    payload: BulkDeliveryReplayRequest,
    identity: Annotated[AuthenticatedIdentity, Depends(get_authenticated_identity)],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> DeliveryReplayBatchResponse:
    """Accept eligible tenant-owned deliveries as a single replay batch."""
    try:
        return request_delivery_replays(
            db,
            identity=identity,
            delivery_ids=payload.delivery_ids,
            reason=payload.reason,
            idempotency_key=idempotency_key,
        )
    except ReplayError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None


@router.get("/{delivery_id}", response_model=DeliveryDetailItem)
def retrieve(
    delivery_id: UUID,
    identity: Annotated[AuthenticatedIdentity, Depends(get_authenticated_identity)],
    db: Annotated[Session, Depends(get_db)],
) -> DeliveryDetailItem:
    """Return a safe tenant-owned delivery detail view."""
    delivery = get_delivery(db, identity.user.id, delivery_id)
    if delivery is None:
        raise _not_found()
    return delivery


@router.get("/{delivery_id}/attempts", response_model=DeliveryAttemptsResponse)
def attempts(
    delivery_id: UUID,
    identity: Annotated[AuthenticatedIdentity, Depends(get_authenticated_identity)],
    db: Annotated[Session, Depends(get_db)],
) -> DeliveryAttemptsResponse:
    """Return oldest-first attempt history for a tenant-owned delivery."""
    result = list_delivery_attempts(db, identity.user.id, delivery_id)
    if result is None:
        raise _not_found()
    return result


@router.post("/{delivery_id}/replay", response_model=DeliveryReplayResponse, status_code=202)
def replay(
    delivery_id: UUID,
    payload: DeliveryReplayRequest,
    identity: Annotated[AuthenticatedIdentity, Depends(get_authenticated_identity)],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> DeliveryReplayResponse:
    """Accept an eligible tenant-owned delivery replay."""
    try:
        return request_delivery_replay(
            db,
            identity=identity,
            delivery_id=delivery_id,
            reason=payload.reason,
            idempotency_key=idempotency_key,
        )
    except ReplayError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
