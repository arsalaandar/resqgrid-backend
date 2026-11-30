from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

KIND_NOTE = "NOTE"
KIND_STATUS_CHANGE = "STATUS_CHANGE"


class IncidentUpdate(Base):
    """One entry in an incident's staff timeline: a note or a status change."""

    __tablename__ = "incident_updates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
    )

    author_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    kind: Mapped[str] = mapped_column(String(20), nullable=False)

    # Only set for STATUS_CHANGE entries.
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Required for NOTE entries, optional comment on a STATUS_CHANGE.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('NOTE', 'STATUS_CHANGE')",
            name="ck_incident_updates_kind",
        ),
        Index(
            "ix_incident_updates_incident_created",
            "incident_id",
            "created_at",
            "id",
        ),
    )
