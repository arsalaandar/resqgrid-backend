"""add incident idempotency key

Revision ID: c4e8a1b9d2f7
Revises: b7c3d9f1a246
Create Date: 2026-12-03 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c4e8a1b9d2f7"
down_revision: Union[str, Sequence[str], None] = "b7c3d9f1a246"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "incidents",
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "incidents",
        sa.Column("idempotency_hash", sa.String(length=64), nullable=True),
    )
    op.create_unique_constraint(
        "uq_incidents_reporter_idempotency_key",
        "incidents",
        ["reporter_id", "idempotency_key"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "uq_incidents_reporter_idempotency_key", "incidents", type_="unique"
    )
    op.drop_column("incidents", "idempotency_hash")
    op.drop_column("incidents", "idempotency_key")