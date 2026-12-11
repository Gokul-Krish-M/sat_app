"""Phones not registered to anyone (login allowed, clock-in only on one's own phone)

Revision ID: a1c5e7d9f024
Revises: 9e4f2a6b8c13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c5e7d9f024"
down_revision: str | Sequence[str] | None = "9e4f2a6b8c13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("devices", "owner_user_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM devices WHERE owner_user_id IS NULL")
    op.alter_column("devices", "owner_user_id", existing_type=sa.Integer(), nullable=False)
