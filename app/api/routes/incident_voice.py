from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import settings
from app.db.dependencies import get_db
from app.models.incident_voice_note import IncidentVoiceNote
from app.models.user import User
from app.services.incident_access import get_visible_incident
from app.services.incident_voice import upload_voice_note

router = APIRouter(
    prefix="/api/v1/incidents",
    tags=["Incident Voice Notes"],
)


class VoiceNoteResponse(BaseModel):
    id: int
    incident_id: int
    content_type: str
    size_bytes: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


@router.post(
    "/{incident_id}/voice",
    response_model=VoiceNoteResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_voice(
    incident_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The reporter adds one voice message to their own incident."""
    return upload_voice_note(
        db=db,
        incident_id=incident_id,
        reporter_id=current_user.id,
        upload=file,
    )


@router.get("/{incident_id}/voice", response_model=list[VoiceNoteResponse])
def list_voice_notes(
    incident_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    get_visible_incident(db, current_user, incident_id)

    return db.scalars(
        select(IncidentVoiceNote)
        .where(IncidentVoiceNote.incident_id == incident_id)
        .order_by(IncidentVoiceNote.id)
    ).all()


@router.get("/{incident_id}/voice/{note_id}/audio")
def get_voice_audio(
    incident_id: int,
    note_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    get_visible_incident(db, current_user, incident_id)

    note = db.scalar(
        select(IncidentVoiceNote).where(
            IncidentVoiceNote.id == note_id,
            IncidentVoiceNote.incident_id == incident_id,
        )
    )

    if note is None:
        raise HTTPException(status_code=404, detail="Voice message not found.")

    storage_dir = Path(settings.VOICE_NOTE_STORAGE_DIR).resolve()
    path = (storage_dir / note.storage_key).resolve()

    if storage_dir not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Voice message not found.")

    return FileResponse(
        path,
        media_type=note.content_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )
