"""identify the request of a payment

Revision ID: c52e8f1b3d70
Revises: b41d7c0a9e15
Create Date: 2026-12-15 10:41:07.902113

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c52e8f1b3d70'
down_revision: Union[str, Sequence[str], None] = 'b41d7c0a9e15'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema. The payments already stored have no request id; nulls never repeat each other."""
    op.add_column('payments', sa.Column('request_id', sa.Uuid(), nullable=True))
    op.create_unique_constraint(op.f('uq_payments_request_id'), 'payments', ['request_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f('uq_payments_request_id'), 'payments', type_='unique')
    op.drop_column('payments', 'request_id')
