"""Liveness and dependency readiness endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from redis import Redis
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db

router = APIRouter(prefix="/health")


@router.get("")
def liveness() -> dict[str, str]:
    """Report that the API process is running."""
    return {"status": "ok"}


@router.get("/ready")
def readiness(db: Session = Depends(get_db)) -> dict[str, str]:  # noqa: B008
    """Check PostgreSQL and Redis before accepting traffic."""
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="PostgreSQL unavailable") from exc

    redis_client = Redis.from_url(get_settings().redis_url, socket_connect_timeout=1)
    try:
        if not redis_client.ping():
            raise HTTPException(status_code=503, detail="Redis unavailable")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Redis unavailable") from exc
    finally:
        redis_client.close()
    return {"status": "ready"}
