"""let a notice be cancelled

Revision ID: b41d7c0a9e15
Revises: 7c1f0b6e2a54
Create Date: 2026-12-15 10:12:41.318204

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b41d7c0a9e15'
down_revision: Union[str, Sequence[str], None] = '7c1f0b6e2a54'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema. The notices already stored stand: none of them is cancelled."""
    op.add_column('order_notifications', sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('order_notifications', sa.Column('cancel_reason', sa.String(length=300), nullable=True))
    op.create_check_constraint(
        op.f('ck_order_notifications_cancellation'),
        'order_notifications',
        '(cancelled_at IS NULL) = (cancel_reason IS NULL)',
    )


def downgrade() -> None:
    """Downgrade schema. A cancelled notice counts again: the older schema cannot tell it apart."""
    op.drop_constraint(op.f('ck_order_notifications_cancellation'), 'order_notifications', type_='check')
    op.drop_column('order_notifications', 'cancel_reason')
    op.drop_column('order_notifications', 'cancelled_at')
