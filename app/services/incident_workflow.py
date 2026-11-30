from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.incident import Incident
from app.models.incident_update import (
    KIND_NOTE,
    KIND_STATUS_CHANGE,
    IncidentUpdate,
)
from app.models.user import User

# Where an incident may go next. A report becomes REPORTED when its photos are
# uploaded (see incident_photo.py); everything after that is staff work.
ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "REPORTED": ("ACKNOWLEDGED",),
    "ACKNOWLEDGED": ("IN_PROGRESS", "RESOLVED"),
    "IN_PROGRESS": ("RESOLVED",),
    # A resolved incident can be reopened if the problem comes back.
    "RESOLVED": ("IN_PROGRESS",),
}


def _require_submitted(incident: Incident) -> None:
    if incident.status == "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This incident is still a draft and has no photos yet.",
        )


def change_status(
    db: Session,
    incident: Incident,
    author: User,
    new_status: str,
    note: str | None,
) -> Incident:
    """Move an incident to its next status and record who did it.

    The caller loads ``incident`` with a row lock, so two people acting at the
    same moment cannot both move it from the same starting status.
    """
    _require_submitted(incident)

    allowed = ALLOWED_TRANSITIONS.get(incident.status, ())

    if new_status not in allowed:
        choices = ", ".join(allowed) if allowed else "nothing"
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"An incident that is {incident.status} can only move to: {choices}."
            ),
        )

    try:
        db.add(
            IncidentUpdate(
                incident_id=incident.id,
                author_id=author.id,
                kind=KIND_STATUS_CHANGE,
                from_status=incident.status,
                to_status=new_status,
                note=note,
            )
        )
        incident.status = new_status
        db.commit()
        db.refresh(incident)
        return incident
    except Exception:
        db.rollback()
        raise


def add_note(
    db: Session,
    incident: Incident,
    author: User,
    note: str,
) -> IncidentUpdate:
    _require_submitted(incident)

    update = IncidentUpdate(
        incident_id=incident.id,
        author_id=author.id,
        kind=KIND_NOTE,
        note=note,
    )

    try:
        db.add(update)
        db.commit()
        db.refresh(update)
        return update
    except Exception:
        db.rollback()
        raise


def list_updates(db: Session, incident_id: int) -> list[tuple[IncidentUpdate, User]]:
    """The incident's timeline, oldest first, with each author."""
    rows = db.execute(
        select(IncidentUpdate, User)
        .join(User, User.id == IncidentUpdate.author_id)
        .where(IncidentUpdate.incident_id == incident_id)
        .order_by(IncidentUpdate.created_at, IncidentUpdate.id)
    ).all()

    return [(update, author) for update, author in rows]
