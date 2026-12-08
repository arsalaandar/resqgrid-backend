from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class IncidentPhoto(Base):
    __tablename__ = "incident_photos"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        index=True,
    )

    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Random storage key, not a user-controlled filesystem path.
    storage_key: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
    )

    # Original filename is metadata only; never use it as the storage path.
    original_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    content_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    size_bytes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    # "camera" when the in-app camera took the photo and sent its capture
    # details, "exif" when the location came from the file's own metadata.
    source: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="exif",
        server_default="exif",
    )

    # Where the phone said it was when the photo was taken. Client-supplied,
    # so it is checked against the incident, not treated as proof.
    capture_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    capture_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    capture_accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    captured_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
