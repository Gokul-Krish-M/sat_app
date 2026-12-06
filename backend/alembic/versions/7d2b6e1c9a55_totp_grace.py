"""remember a Google Authenticator code for a few minutes per phone

Revision ID: 7d2b6e1c9a55
Revises: 5a1d9c3e7b42
Create Date: 2026-12-06 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7d2b6e1c9a55'
down_revision: Union[str, Sequence[str], None] = '5a1d9c3e7b42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('totp_verified_until', sa.DateTime(), nullable=True))
    op.add_column('users', sa.Column('totp_verified_device', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'totp_verified_device')
    op.drop_column('users', 'totp_verified_until')
