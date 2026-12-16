from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.rate_limit import limiter
from app.db.dependencies import get_db
from app.services.road_advisory import refresh_if_stale, snapshot

router = APIRouter(prefix="/api/v1/public", tags=["Public"])


@router.get("/road-advisory")
@limiter.limit("60/minute")
def road_advisory(request: Request, db: Session = Depends(get_db)):
    """Latest text of the J&K Traffic Police road advisory, unchanged."""
    refresh_if_stale(db)
    return snapshot(db)
