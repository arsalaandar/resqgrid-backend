from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import settings
from app.db.dependencies import get_db
from app.models.incident_photo import IncidentPhoto
from app.models.user import User
from app.services.incident_access import get_visible_incident
from app.services.incident_photo import upload_incident_photos
from app.services.photo_capture import parse_captures

router = APIRouter(
    prefix="/api/v1/incidents",
    tags=["Incident Photos"],
)


class IncidentPhotoResponse(BaseModel):
    id: int
    incident_id: int
    original_filename: str
    content_type: str
    size_bytes: int

    model_config = ConfigDict(from_attributes=True)


class IncidentPhotoDetail(IncidentPhotoResponse):
    created_at: datetime
    source: str
    capture_latitude: float | None = None
    capture_longitude: float | None = None
    capture_accuracy_m: float | None = None
    captured_at: datetime | None = None


class IncidentPhotoUploadResponse(BaseModel):
    incident_id: int
    uploaded_count: int
    photos: list[IncidentPhotoResponse]


@router.post(
    "/{incident_id}/photos",
    response_model=IncidentPhotoUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_photos(
    incident_id: int,
    files: list[UploadFile] = File(...),
    # JSON list with one entry per photo, in the same order as the files:
    # [{"latitude", "longitude", "accuracy_m", "captured_at"}, ...]
    captures: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # A plain (sync) route runs in FastAPI's threadpool, so image decoding,
    # file writes and blocking database calls do not stall the event loop.
    parsed = parse_captures(captures, len(files)) if captures is not None else None

    photos = upload_incident_photos(
        db=db,
        incident_id=incident_id,
        reporter_id=current_user.id,
        files=files,
        captures=parsed,
    )

    return IncidentPhotoUploadResponse(
        incident_id=incident_id,
        uploaded_count=len(photos),
        photos=photos,
    )


@router.get(
    "/{incident_id}/photos",
    response_model=list[IncidentPhotoDetail],
)
def list_photos(
    incident_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List an incident's photos. Visible to whoever may see the incident."""
    get_visible_incident(db, current_user, incident_id)

    return db.scalars(
        select(IncidentPhoto)
        .where(IncidentPhoto.incident_id == incident_id)
        .order_by(IncidentPhoto.id)
    ).all()


@router.get("/{incident_id}/photos/{photo_id}/image")
def get_photo_image(
    incident_id: int,
    photo_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Send one photo's bytes, after the same access check as the incident."""
    get_visible_incident(db, current_user, incident_id)

    photo = db.scalar(
        select(IncidentPhoto).where(
            IncidentPhoto.id == photo_id,
            IncidentPhoto.incident_id == incident_id,
        )
    )

    if photo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Photo not found.",
        )

    # storage_key is a server-generated random name, but resolve the path and
    # confirm it stays inside the storage folder anyway.
    storage_dir = Path(settings.INCIDENT_PHOTO_STORAGE_DIR).resolve()
    path = (storage_dir / photo.storage_key).resolve()

    if storage_dir not in path.parents or not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Photo not found.",
        )

    return FileResponse(
        path,
        media_type=photo.content_type,
        headers={
            # Evidence photos are private: allow the browser to reuse one for a
            # few minutes but never let a shared cache keep it.
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )
