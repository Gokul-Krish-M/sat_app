"""per-employee shift hours

Revision ID: 5a1d9c3e7b42
Revises: 3c8e1f7a2b90
Create Date: 2026-12-04 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5a1d9c3e7b42'
down_revision: Union[str, Sequence[str], None] = '3c8e1f7a2b90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Everyone on the payroll keeps today's 8-hour shift.
    op.add_column('salary_configs', sa.Column(
        'shift_hours', sa.Numeric(8, 2), nullable=False, server_default='8.00'))


def downgrade() -> None:
    op.drop_column('salary_configs', 'shift_hours')
