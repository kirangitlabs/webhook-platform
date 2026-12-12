"""Event ingestion route."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.user import User
from app.schemas.endpoint import EventIngestRequest, EventIngestResponse
from app.services.events import IdempotencyPayloadMismatch, ingest_event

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
