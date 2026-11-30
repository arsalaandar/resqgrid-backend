from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.permissions import require_roles
from app.core.roles import Role
from app.db.dependencies import get_db
from app.models.incident_update import IncidentUpdate
from app.models.user import User
from app.schemas.incident import IncidentResponse
from app.schemas.incident_updates import (
    IncidentUpdateResponse,
    NoteCreate,
    StatusChangeRequest,
)
from app.services.incident_access import get_visible_incident
from app.services.incident_workflow import add_note, change_status, list_updates

router = APIRouter(
    prefix="/api/v1/incidents",
    tags=["Incident Workflow"],
)

# Staff only. Officials are further limited to their own district and tehsil by
# get_visible_incident; citizens never see internal notes.
staff = require_roles(Role.OFFICIAL, Role.ADMIN, Role.SUPER_ADMIN)


def _to_response(update: IncidentUpdate, author: User) -> IncidentUpdateResponse:
    return IncidentUpdateResponse(
        id=update.id,
        incident_id=update.incident_id,
        kind=update.kind,
        from_status=update.from_status,
        to_status=update.to_status,
        note=update.note,
        author_id=author.id,
        author_role=author.role.upper(),
        author_designation=author.designation,
        created_at=update.created_at,
    )


@router.get(
    "/{incident_id}/updates",
    response_model=list[IncidentUpdateResponse],
)
def get_updates(
    incident_id: int,
    current_user: User = Depends(staff),
    db: Session = Depends(get_db),
):
    """The staff timeline of notes and status changes, oldest first."""
    get_visible_incident(db, current_user, incident_id)
    return [_to_response(u, a) for u, a in list_updates(db, incident_id)]


@router.post(
    "/{incident_id}/status",
    response_model=IncidentResponse,
)
def update_status(
    incident_id: int,
    payload: StatusChangeRequest,
    current_user: User = Depends(staff),
    db: Session = Depends(get_db),
):
    incident = get_visible_incident(db, current_user, incident_id, for_update=True)
    return change_status(db, incident, current_user, payload.status, payload.note)


@router.post(
    "/{incident_id}/notes",
    response_model=IncidentUpdateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_note(
    incident_id: int,
    payload: NoteCreate,
    current_user: User = Depends(staff),
    db: Session = Depends(get_db),
):
    incident = get_visible_incident(db, current_user, incident_id)
    update = add_note(db, incident, current_user, payload.note)
    return _to_response(update, current_user)
