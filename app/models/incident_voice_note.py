from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class IncidentVoiceNote(Base):
    __tablename__ = "incident_voice_notes"
    # One voice message per incident, enforced by the database.
    __table_args__ = (
        UniqueConstraint("incident_id", name="uq_incident_voice_notes_incident_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Random storage key, never a user-controlled path.
    storage_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)

    content_type: Mapped[str] = mapped_column(String(100), nullable=False)

    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
