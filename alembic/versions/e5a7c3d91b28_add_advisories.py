"""add advisories

Revision ID: e5a7c3d91b28
Revises: d8f2b6a3c914
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5a7c3d91b28"
down_revision: str | Sequence[str] | None = "d8f2b6a3c914"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "advisories",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_url", sa.String(1000), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("districts", sa.String(500), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("source_url", name="uq_advisories_source_url"),
    )
    op.create_index("ix_advisories_published_at", "advisories", ["published_at"])


def downgrade() -> None:
    op.drop_index("ix_advisories_published_at", table_name="advisories")
    op.drop_table("advisories")