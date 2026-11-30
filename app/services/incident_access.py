"""Who may see which incident.

One place decides this, so the incident detail route, the photo routes and the
status and note routes can never disagree about access.
"""

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.roles import ADMIN_ROLES, Role
from app.models.incident import Incident
from app.models.user import User


def official_visibility(user: User):
    """Officials see submitted incidents, plus any draft they wrote themselves.

    A DRAFT has no photos and has not been reported yet, so another person's
    draft is not something a field official should see or act on.
    """
    return or_(Incident.status != "DRAFT", Incident.reporter_id == user.id)


def get_visible_incident(
    db: Session,
    user: User,
    incident_id: int,
    *,
    for_update: bool = False,
) -> Incident:
    """Return the incident if ``user`` may see it, otherwise raise.

    Citizens see their own incidents. Officials see incidents inside their
    assigned district and tehsil. Admins see everything. A missing incident and
    an incident the user may not see both answer 404, so ids cannot be probed.

    ``for_update`` locks the row until the caller commits, which stops two
    people changing the same incident's status at once.
    """
    role = user.role.upper()

    statement = select(Incident).where(Incident.id == incident_id)

    if role == Role.CITIZEN:
        statement = statement.where(Incident.reporter_id == user.id)

    elif role == Role.OFFICIAL:
        if not user.assigned_district or not user.assigned_tehsil:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your account has no assigned jurisdiction.",
            )

        statement = statement.where(
            func.lower(Incident.district) == user.assigned_district.casefold(),
            func.lower(Incident.tehsil) == user.assigned_tehsil.casefold(),
            official_visibility(user),
        )

    elif role not in ADMIN_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this incident.",
        )

    if for_update:
        statement = statement.with_for_update()

    incident = db.scalar(statement)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    return incident
