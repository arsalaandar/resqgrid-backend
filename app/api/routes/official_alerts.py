from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.roles import Role
from app.db.dependencies import get_db
from app.models.incident import Incident
from app.models.user import User

router = APIRouter(prefix="/api/v1/incidents", tags=["Official alerts"])


@router.get("/assigned/summary")
def assigned_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """How many reports in this official's area still wait for an acknowledgement.

    ``new_count`` is the number of REPORTED incidents in the official's district
    and tehsil. ``latest_id`` is the id of the newest one, so the app can tell
    when a new report has arrived since the last check. Drafts are never
    counted, and neither are reports the official filed themselves.
    """
    if current_user.role.upper() != Role.OFFICIAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This endpoint is for field officials only.",
        )

    if not current_user.assigned_district or not current_user.assigned_tehsil:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has no assigned jurisdiction.",
        )

    in_area = (
        func.lower(Incident.district) == current_user.assigned_district.casefold(),
        func.lower(Incident.tehsil) == current_user.assigned_tehsil.casefold(),
        Incident.status == "REPORTED",
        Incident.reporter_id != current_user.id,
    )

    new_count = db.scalar(select(func.count(Incident.id)).where(*in_area)) or 0
    latest_id = db.scalar(select(func.max(Incident.id)).where(*in_area))

    return {"new_count": new_count, "latest_id": latest_id}
