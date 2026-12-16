"""add road advisories

Revision ID: f1b8d4e62a97
Revises: e5a7c3d91b28
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1b8d4e62a97"
down_revision: str | Sequence[str] | None = "e5a7c3d91b28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "road_advisories",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_url", sa.String(1000), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("source_url", name="uq_road_advisories_source_url"),
    )


def downgrade() -> None:
    op.drop_table("road_advisories")