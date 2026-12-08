import json
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import settings
from app.services.photo_gps import distance_meters

# Ten photos at about 150 characters each, with generous room to spare.
MAX_CAPTURES_JSON_CHARS = 20_000


class PhotoCapture(BaseModel):
    """What the in-app camera recorded at the moment the shutter was pressed."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    accuracy_m: float = Field(gt=0, le=100_000, allow_inf_nan=False)
    captured_at: datetime


def _reject(detail: str) -> HTTPException:
    return HTTPException(status_code=422, detail=detail)


def parse_captures(raw: str, expected: int) -> list[PhotoCapture]:
    """Read the JSON list sent beside the photos: one entry per photo, in order."""
    if len(raw) > MAX_CAPTURES_JSON_CHARS:
        raise _reject("Photo capture details are too large.")

    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise _reject("Photo capture details are not valid JSON.") from exc

    if not isinstance(data, list) or len(data) != expected:
        raise _reject("Send one set of capture details for each photo.")

    try:
        return [PhotoCapture.model_validate(item) for item in data]
    except ValidationError as exc:
        raise _reject("Photo capture details are invalid.") from exc


def verify_capture(
    capture: PhotoCapture,
    incident_latitude: float,
    incident_longitude: float,
    now: datetime | None = None,
) -> None:
    """Refuse a capture that is too vague, too old, from the future or too far.

    The values come from the phone, so a determined person can fake them. These
    checks stop honest mistakes and casual misuse, and what was claimed is kept
    with the photo so officials can see it.
    """
    now = now or datetime.now(UTC)

    if capture.captured_at.tzinfo is None:
        raise _reject("The capture time must include a time zone.")

    if capture.accuracy_m > settings.INCIDENT_PHOTO_MAX_GPS_ACCURACY_METERS:
        raise _reject(
            "Photo rejected: the GPS signal is too weak "
            f"(accurate to {capture.accuracy_m:.0f} m). Move outdoors, wait a "
            "few seconds and take the photo again."
        )

    age = now - capture.captured_at
    skew = timedelta(minutes=settings.INCIDENT_PHOTO_CAPTURE_CLOCK_SKEW_MINUTES)
    max_age = timedelta(minutes=settings.INCIDENT_PHOTO_MAX_CAPTURE_AGE_MINUTES)

    if age < -skew:
        raise _reject(
            "Photo rejected: its capture time is in the future. "
            "Check that your phone's date and time are correct."
        )

    if age > max_age:
        raise _reject(
            "Photo rejected: it was taken too long ago. Take the photo again."
        )

    distance = distance_meters(
        incident_latitude,
        incident_longitude,
        capture.latitude,
        capture.longitude,
    )

    if distance > settings.INCIDENT_PHOTO_MAX_DISTANCE_METERS:
        raise _reject(
            "Photo rejected: it was taken too far from the incident location."
        )
