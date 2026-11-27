"""face security: liveness challenges, replay detection, token revocation, login limits

Revision ID: b7e2c4a91f10
Revises: d3311f061d34
Create Date: 2026-11-26 18:00:00

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2c4a91f10"
down_revision: Union[str, Sequence[str], None] = "d3311f061d34"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("token_version", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "attendance_events",
        sa.Column("reason", sa.String(length=32), nullable=False, server_default=""),
    )
    op.add_column("attendance_events", sa.Column("encoding", sa.JSON(), nullable=True))
    op.add_column(
        "attendance_events", sa.Column("image_sha256", sa.String(length=64), nullable=True)
    )
    op.create_index(
        "ix_attendance_events_image_sha256", "attendance_events", ["image_sha256"]
    )

    op.create_table(
        "liveness_challenges",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("issued_to_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("device_pk", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_liveness_challenges_user_id", "liveness_challenges", ["user_id"])
    op.create_index(
        "ix_liveness_challenges_issued_to_id", "liveness_challenges", ["issued_to_id"]
    )
    op.create_index("ix_liveness_challenges_created_at", "liveness_challenges", ["created_at"])

    op.create_table(
        "login_failures",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("ts", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_login_failures_key", "login_failures", ["key"])
    op.create_index("ix_login_failures_ts", "login_failures", ["ts"])


def downgrade() -> None:
    op.drop_table("login_failures")
    op.drop_table("liveness_challenges")
    op.drop_index("ix_attendance_events_image_sha256", table_name="attendance_events")
    op.drop_column("attendance_events", "image_sha256")
    op.drop_column("attendance_events", "encoding")
    op.drop_column("attendance_events", "reason")
    op.drop_column("users", "token_version")
