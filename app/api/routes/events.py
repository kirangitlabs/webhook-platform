"""Event ingestion route."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import AuthenticatedIdentity, get_authenticated_identity, get_current_user, get_db
from app.core.config import get_settings
from app.models.user import User
from app.schemas.delivery import DeliveryReplayBatchResponse, DeliveryReplayRequest
from app.schemas.endpoint import EventIngestRequest, EventIngestResponse
from app.services.delivery_replays import ReplayError, request_event_delivery_replays
from app.services.events import (
    IdempotencyPayloadMismatch,
    find_idempotent_event_result,
    ingest_event,
)
from app.services.rate_limiting import RateLimitUnavailable, check_rate_limit

router = APIRouter()


@router.post("", response_model=EventIngestResponse, status_code=status.HTTP_202_ACCEPTED)
def create_event(
    payload: EventIngestRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=1, max_length=255)
    ] = None,
) -> EventIngestResponse:
    """Accept an event and transactionally create its pending fan-out rows."""
    try:
        existing = find_idempotent_event_result(
            db,
            current_user.id,
            payload.event_type,
            payload.payload,
            idempotency_key,
        )
    except IdempotencyPayloadMismatch:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency-Key was already used with a different event payload",
        ) from None
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return EventIngestResponse(
            id=existing.event.id,
            status=existing.event.status,
            pending_deliveries=existing.pending_deliveries,
        )
    settings = get_settings()
    try:
        decision = check_rate_limit(
            db,
            scope="event_user",
            identity=str(current_user.id),
            limit=settings.event_rate_limit_requests,
            window_seconds=settings.rate_limit_window_seconds,
        )
    except RateLimitUnavailable:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limiting is temporarily unavailable",
            headers={"Retry-After": "1"},
        ) from None
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Event ingestion rate limit exceeded",
            headers={"Retry-After": str(decision.retry_after)},
        )
    try:
        result = ingest_event(
            db, current_user.id, payload.event_type, payload.payload, idempotency_key
        )
    except IdempotencyPayloadMismatch:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency-Key was already used with a different event payload",
        ) from None
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return EventIngestResponse(
        id=result.event.id,
        status=result.event.status,
        pending_deliveries=result.pending_deliveries,
    )


@router.post("/{event_id}/replay", response_model=DeliveryReplayBatchResponse, status_code=202)
def replay_event(
    event_id: UUID,
    payload: DeliveryReplayRequest,
    identity: Annotated[AuthenticatedIdentity, Depends(get_authenticated_identity)],
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> DeliveryReplayBatchResponse:
    """Replay only delivery rows originally created for this tenant event."""
    try:
        return request_event_delivery_replays(
            db,
            identity=identity,
            event_id=event_id,
            reason=payload.reason,
            idempotency_key=idempotency_key,
        )
    except ReplayError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
