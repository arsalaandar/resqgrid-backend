import hashlib
import json
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.incident import Incident
from app.schemas.incident import IncidentCreate


def create_incident(
    db: Session,
    reporter_id: int,
    payload: IncidentCreate,
) -> Incident:
    """Create an incident draft awaiting mandatory photo validation."""

    data = payload.model_dump()
    data["departmental_details"] = payload.departmental_details.model_dump()

    incident = Incident(
        reporter_id=reporter_id,
        status="DRAFT",
        **data,
    )

    try:
        db.add(incident)
        db.commit()
        db.refresh(incident)
        return incident
    except Exception:
        db.rollback()
        raise


def request_fingerprint(payload: IncidentCreate) -> str:
    """A stable hash of the request body, to tell a retry from a different request."""
    canonical = json.dumps(
        payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _find_by_key(db: Session, reporter_id: int, key: str) -> Incident | None:
    return db.scalar(
        select(Incident).where(
            Incident.reporter_id == reporter_id,
            Incident.idempotency_key == key,
        )
    )


def create_incident_once(
    db: Session,
    reporter_id: int,
    payload: IncidentCreate,
    idempotency_key: str,
) -> tuple[Incident, bool]:
    """Create an incident, or return the one this key already created.

    Returns (incident, created). A retry with the same key and the same body
    gets the original incident back and creates nothing. The same key with a
    different body is refused, so a client bug cannot silently lose a report.
    """
    fingerprint = request_fingerprint(payload)
    existing = _find_by_key(db, reporter_id, idempotency_key)

    if existing is None:
        data = payload.model_dump()
        data["departmental_details"] = payload.departmental_details.model_dump()

        incident = Incident(
            reporter_id=reporter_id,
            status="DRAFT",
            idempotency_key=idempotency_key,
            idempotency_hash=fingerprint,
            **data,
        )

        try:
            db.add(incident)
            db.commit()
            db.refresh(incident)
            return incident, True
        except IntegrityError:
            # A concurrent request with the same key won the race. Use its row.
            db.rollback()
            existing = _find_by_key(db, reporter_id, idempotency_key)
            if existing is None:
                raise
        except Exception:
            db.rollback()
            raise

    if existing.idempotency_hash != fingerprint:
        raise HTTPException(
            status_code=409,
            detail="This Idempotency-Key was already used with different data.",
        )

    return existing, False


def purge_stale_drafts(db: Session, older_than_days: int = 7) -> int:
    """Delete DRAFT incidents that were never completed with photos.

    Drafts become REPORTED only when valid photos are uploaded, so an old
    draft is an abandoned report. Returns the number of rows deleted.
    """
    if older_than_days < 1:
        raise ValueError("older_than_days must be at least 1.")

    cutoff = datetime.now(UTC) - timedelta(days=older_than_days)

    try:
        result = db.execute(
            delete(Incident).where(
                Incident.status == "DRAFT",
                Incident.created_at < cutoff,
            )
        )
        db.commit()
        return result.rowcount or 0
    except Exception:
        db.rollback()
        raise
