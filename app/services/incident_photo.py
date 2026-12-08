import hashlib
import logging
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.incident import Incident
from app.models.incident_photo import IncidentPhoto
from app.services.photo_capture import PhotoCapture, verify_capture
from app.services.photo_gps import distance_meters, extract_photo_gps

logger = logging.getLogger(__name__)

DIMENSIONS_TOO_LARGE = "An uploaded photo has dimensions that are too large."

ALLOWED_FORMATS = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


def _sanitize_image(content: bytes, image_format: str) -> bytes:
    """Re-encode an image without its metadata.

    Embedded EXIF/XMP data can expose a citizen's exact location, device and
    capture time, and re-encoding also discards any data appended to the file.
    GPS has already been read from the original bytes at this point. The ICC
    profile is kept because it affects colour, not privacy.
    """
    with Image.open(BytesIO(content)) as image:
        # Bake the EXIF orientation into the pixels so the photo still
        # displays upright after the orientation tag is dropped.
        oriented = ImageOps.exif_transpose(image)
        icc_profile = image.info.get("icc_profile")

        save_kwargs: dict = {}
        if icc_profile:
            save_kwargs["icc_profile"] = icc_profile

        if image_format == "JPEG":
            if oriented.mode not in ("RGB", "L"):
                oriented = oriented.convert("RGB")
            save_kwargs.update(quality=90, optimize=True)
        elif image_format == "WEBP":
            save_kwargs.update(quality=90)
        elif image_format == "PNG":
            save_kwargs.update(optimize=True)

        output = BytesIO()
        # No exif= argument: metadata is intentionally not carried over.
        oriented.save(output, format=image_format, **save_kwargs)
        return output.getvalue()


def upload_incident_photos(
    db: Session,
    incident_id: int,
    reporter_id: int,
    files: list[UploadFile],
    captures: list[PhotoCapture] | None = None,
) -> list[IncidentPhoto]:
    """Validate and store mandatory photos before reporting an incident.

    `captures` holds the in-app camera's details for each photo, in the same
    order as `files`. Without it, a photo is accepted only if the server allows
    gallery uploads, and then its embedded EXIF GPS is used instead.
    """

    min_count = settings.INCIDENT_PHOTO_MIN_COUNT
    max_count = settings.INCIDENT_PHOTO_MAX_COUNT

    if not min_count <= len(files) <= max_count:
        raise HTTPException(
            status_code=422,
            detail=f"Upload between {min_count} and {max_count} photos.",
        )

    if captures is None and not settings.INCIDENT_PHOTO_ALLOW_EXIF_UPLOAD:
        raise HTTPException(
            status_code=422,
            detail="Photos must be taken with the in-app camera.",
        )

    if captures is not None and len(captures) != len(files):
        raise HTTPException(
            status_code=422,
            detail="Send one set of capture details for each photo.",
        )

    # Lock the incident row to prevent concurrent uploads from both
    # submitting the same draft.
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

    if incident.status != "DRAFT":
        raise HTTPException(
            status_code=409,
            detail="Photos can only be uploaded to an incident draft.",
        )

    storage_dir = Path(settings.INCIDENT_PHOTO_STORAGE_DIR)
    storage_dir.mkdir(parents=True, exist_ok=True)

    written_paths: list[Path] = []
    photo_records: list[IncidentPhoto] = []
    seen_hashes: set[str] = set()
    committed = False
    total_bytes = 0

    try:
        for index, upload in enumerate(files):
            content = upload.file.read(settings.INCIDENT_PHOTO_MAX_SIZE_BYTES + 1)

            if not content:
                raise HTTPException(
                    status_code=422,
                    detail="An uploaded photo is empty.",
                )

            if len(content) > settings.INCIDENT_PHOTO_MAX_SIZE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Each photo must be 10 MB or smaller.",
                )

            total_bytes += len(content)
            if total_bytes > settings.INCIDENT_PHOTO_MAX_TOTAL_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="The combined size of the photos is too large.",
                )

            # Validate actual image content, not the supplied filename.
            try:
                with Image.open(BytesIO(content)) as image:
                    image_format = image.format

                    # Reject oversized bitmaps from the header alone, before
                    # any pixel data is decoded.
                    pixels = image.width * image.height
                    if pixels > settings.INCIDENT_PHOTO_MAX_PIXELS:
                        raise HTTPException(
                            status_code=422,
                            detail=DIMENSIONS_TOO_LARGE,
                        )

                    image.verify()
            except Image.DecompressionBombError as exc:
                raise HTTPException(
                    status_code=422,
                    detail=DIMENSIONS_TOO_LARGE,
                ) from exc
            except (
                UnidentifiedImageError,
                OSError,
                ValueError,
                SyntaxError,  # Pillow raises this for some corrupt PNGs.
            ) as exc:
                raise HTTPException(
                    status_code=422,
                    detail="An uploaded file is not a valid image.",
                ) from exc

            if image_format not in ALLOWED_FORMATS:
                raise HTTPException(
                    status_code=415,
                    detail="Only JPEG, PNG and WEBP photos are allowed.",
                )

            if captures is not None:
                # The in-app camera sent where and when the photo was taken.
                # These values come from the phone, so they are checked
                # against the incident and kept with the photo.
                capture = captures[index]
                verify_capture(capture, incident.latitude, incident.longitude)

                digest = hashlib.sha256(content).hexdigest()
                if digest in seen_hashes:
                    raise HTTPException(
                        status_code=422,
                        detail="The same photo was added more than once.",
                    )
                seen_hashes.add(digest)

                source = "camera"
                photo_lat = capture.latitude
                photo_lon = capture.longitude
                accuracy = capture.accuracy_m
                captured_at = capture.captured_at
            else:
                # Gallery upload: require valid embedded EXIF GPS coordinates.
                # This is read from the original bytes; it is client-supplied
                # metadata and can be forged, so it is a consistency check
                # rather than proof of location.
                try:
                    photo_lat, photo_lon = extract_photo_gps(content)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "Photo rejected: valid embedded GPS coordinates "
                            "are required. Capture a new GPS-tagged photo."
                        ),
                    ) from exc

                distance = distance_meters(
                    incident.latitude,
                    incident.longitude,
                    photo_lat,
                    photo_lon,
                )

                if distance > settings.INCIDENT_PHOTO_MAX_DISTANCE_METERS:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "Photo rejected: its embedded GPS coordinates "
                            "are too far from the incident location."
                        ),
                    )

                source = "exif"
                accuracy = None
                captured_at = None

            # Store a metadata-free re-encoded copy, never the original bytes.
            try:
                stored_content = _sanitize_image(content, image_format)
            except Image.DecompressionBombError as exc:
                raise HTTPException(
                    status_code=422,
                    detail=DIMENSIONS_TOO_LARGE,
                ) from exc
            except (OSError, ValueError, SyntaxError) as exc:
                raise HTTPException(
                    status_code=422,
                    detail="An uploaded file is not a valid image.",
                ) from exc

            storage_key = f"{uuid4().hex}.{image_format.lower()}"
            destination = storage_dir / storage_key

            # Exclusive creation prevents overwriting an existing file.
            with destination.open("xb") as output:
                output.write(stored_content)

            written_paths.append(destination)

            photo_records.append(
                IncidentPhoto(
                    incident_id=incident_id,
                    storage_key=storage_key,
                    original_filename=Path(upload.filename or "incident_photo").name[
                        :255
                    ],
                    content_type=ALLOWED_FORMATS[image_format],
                    size_bytes=len(stored_content),
                    source=source,
                    capture_latitude=photo_lat,
                    capture_longitude=photo_lon,
                    capture_accuracy_m=accuracy,
                    captured_at=captured_at,
                )
            )

        # Save photo records and update the incident status in one
        # database transaction.
        db.add_all(photo_records)
        incident.status = "REPORTED"
        db.commit()
        committed = True

        return photo_records

    except Exception:
        db.rollback()

        if not committed:
            for path in written_paths:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.exception("Could not clean up a rejected photo.")

        raise

    finally:
        for upload in files:
            upload.file.close()
