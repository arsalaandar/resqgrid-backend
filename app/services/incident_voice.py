import logging
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.incident import Incident
from app.models.incident_voice_note import IncidentVoiceNote

logger = logging.getLogger(__name__)

# Voice notes can be added while the report is new, not after officials act on it.
OPEN_STATUSES = ("DRAFT", "REPORTED")


def detect_audio_type(head: bytes) -> tuple[str, str] | None:
    """Return (content_type, extension) from the file's first bytes, or None.

    The filename and the declared content type come from the client and can be
    anything, so the container format is read from the data itself.
    """
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "audio/webm", "webm"
    if head[:4] == b"OggS":
        return "audio/ogg", "ogg"
    if head[4:8] == b"ftyp":
        return "audio/mp4", "m4a"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav", "wav"
    return None


def upload_voice_note(
    db: Session,
    incident_id: int,
    reporter_id: int,
    upload: UploadFile,
) -> IncidentVoiceNote:
    max_bytes = settings.VOICE_NOTE_MAX_SIZE_BYTES

    try:
        content = upload.file.read(max_bytes + 1)
    finally:
        upload.file.close()

    if not content:
        raise HTTPException(status_code=422, detail="The voice message is empty.")

    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"The voice message must be {max_bytes // (1024 * 1024)} MB "
            "or smaller.",
        )

    detected = detect_audio_type(content[:16])
    if detected is None:
        raise HTTPException(
            status_code=415,
            detail="Only WebM, Ogg, MP4 and WAV audio is allowed.",
        )
    content_type, extension = detected

    # Lock the incident row so two uploads cannot both pass the checks below.
    incident = db.scalar(
        select(Incident)
        .where(
            Incident.id == incident_id,
            Incident.reporter_id == reporter_id,
        )
        .with_for_update()
    )

    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found.")

    if incident.status not in OPEN_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="A voice message can no longer be added to this incident.",
        )

    existing = db.scalar(
        select(IncidentVoiceNote.id).where(IncidentVoiceNote.incident_id == incident_id)
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail="This incident already has a voice message.",
        )

    storage_dir = Path(settings.VOICE_NOTE_STORAGE_DIR)
    storage_dir.mkdir(parents=True, exist_ok=True)

    storage_key = f"{uuid4().hex}.{extension}"
    destination = storage_dir / storage_key
    committed = False

    try:
        # Exclusive creation prevents overwriting an existing file.
        with destination.open("xb") as output:
            output.write(content)

        note = IncidentVoiceNote(
            incident_id=incident_id,
            storage_key=storage_key,
            content_type=content_type,
            size_bytes=len(content),
        )
        db.add(note)
        db.commit()
        committed = True
        return note

    except Exception:
        db.rollback()
        if not committed:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not clean up a rejected voice message.")
        raise
