"""add capture details to incident photos

Revision ID: d8f2b6a3c914
Revises: c4e8a1b9d2f7
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d8f2b6a3c914"
down_revision: str | Sequence[str] | None = "c4e8a1b9d2f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "incident_photos",
        sa.Column("source", sa.String(20), nullable=False, server_default="exif"),
    )
    op.add_column(
        "incident_photos", sa.Column("capture_latitude", sa.Float(), nullable=True)
    )
    op.add_column(
        "incident_photos", sa.Column("capture_longitude", sa.Float(), nullable=True)
    )
    op.add_column(
        "incident_photos", sa.Column("capture_accuracy_m", sa.Float(), nullable=True)
    )
    op.add_column(
        "incident_photos",
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("incident_photos", "captured_at")
    op.drop_column("incident_photos", "capture_accuracy_m")
    op.drop_column("incident_photos", "capture_longitude")
    op.drop_column("incident_photos", "capture_latitude")
    op.drop_column("incident_photos", "source")