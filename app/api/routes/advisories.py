from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.rate_limit import limiter
from app.db.dependencies import get_db
from app.services.advisories import refresh_if_stale, snapshot

router = APIRouter(prefix="/api/v1/public", tags=["Public"])


@router.get("/advisories")
@limiter.limit("60/minute")
def list_advisories(request: Request, db: Session = Depends(get_db)):
    """Recent J&K alerts copied from the public NDMA SACHET feed."""
    refresh_if_stale(db)
    return snapshot(db)
