"""Offices (geo-fence) and company clock-in settings (liveness on/off)

Revision ID: 9e4f2a6b8c13
Revises: 7d2b6e1c9a55
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9e4f2a6b8c13"
down_revision: str | Sequence[str] | None = "7d2b6e1c9a55"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "clock_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("liveness_required", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.create_table(
        "offices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("lat", sa.Double(), nullable=False),
        sa.Column("lng", sa.Double(), nullable=False),
        sa.Column("radius_m", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("offices")
    op.drop_table("clock_settings")
