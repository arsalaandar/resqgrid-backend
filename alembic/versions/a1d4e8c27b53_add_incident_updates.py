"""add incident updates (staff notes and status history)

Revision ID: a1d4e8c27b53
Revises: f3a9c2d4b6e1
Create Date: 2026-11-30 13:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a1d4e8c27b53"
down_revision: Union[str, Sequence[str], None] = "f3a9c2d4b6e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "incident_updates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("from_status", sa.String(length=20), nullable=True),
        sa.Column("to_status", sa.String(length=20), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('NOTE', 'STATUS_CHANGE')",
            name="ck_incident_updates_kind",
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"], ["incidents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_incident_updates_author_id",
        "incident_updates",
        ["author_id"],
        unique=False,
    )
    op.create_index(
        "ix_incident_updates_incident_created",
        "incident_updates",
        ["incident_id", "created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        "ix_incident_updates_incident_created", table_name="incident_updates"
    )
    op.drop_index("ix_incident_updates_author_id", table_name="incident_updates")
    op.drop_table("incident_updates")
