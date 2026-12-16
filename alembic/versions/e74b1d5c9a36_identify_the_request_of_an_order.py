"""identify the request of an order

Revision ID: e74b1d5c9a36
Revises: d63f9a2c4e81
Create Date: 2026-12-16 17:05:12.418230

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e74b1d5c9a36'
down_revision: Union[str, Sequence[str], None] = 'd63f9a2c4e81'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema. The orders already stored have no request; nulls never repeat each other."""
    op.add_column('service_orders', sa.Column('request_id', sa.Uuid(), nullable=True))
    op.add_column('service_orders', sa.Column('request_fingerprint', sa.String(length=64), nullable=True))
    op.create_unique_constraint(op.f('uq_service_orders_request_id'), 'service_orders', ['request_id'])
    op.create_check_constraint(
        op.f('ck_service_orders_request'),
        'service_orders',
        '(request_id IS NULL) = (request_fingerprint IS NULL)',
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f('ck_service_orders_request'), 'service_orders', type_='check')
    op.drop_constraint(op.f('uq_service_orders_request_id'), 'service_orders', type_='unique')
    op.drop_column('service_orders', 'request_fingerprint')
    op.drop_column('service_orders', 'request_id')
