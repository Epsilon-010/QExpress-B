"""create order notifications and payments

Revision ID: e769203aad18
Revises: aad2c29803e2
Create Date: 2026-12-14 20:12:53.247706

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e769203aad18'
down_revision: Union[str, Sequence[str], None] = 'aad2c29803e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('order_notifications',
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('channel', sa.String(length=20), nullable=False),
    sa.Column('phone', sa.String(length=20), nullable=False),
    sa.Column('notified_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('notified_by', sa.Uuid(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("channel IN ('call', 'message')", name=op.f('ck_order_notifications_channel')),
    sa.ForeignKeyConstraint(['notified_by'], ['users.id'], name=op.f('fk_order_notifications_notified_by_users')),
    sa.ForeignKeyConstraint(['order_id'], ['service_orders.id'], name=op.f('fk_order_notifications_order_id_service_orders')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_order_notifications'))
    )
    op.create_index(op.f('ix_order_notifications_notified_by'), 'order_notifications', ['notified_by'], unique=False)
    op.create_index(op.f('ix_order_notifications_order_id'), 'order_notifications', ['order_id'], unique=False)
    op.create_table('payments',
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('method', sa.String(length=20), nullable=False),
    sa.Column('amount_cents', sa.BigInteger(), nullable=False),
    sa.Column('paid_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('received_by', sa.Uuid(), nullable=False),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancel_reason', sa.String(length=300), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("method IN ('cash', 'card', 'transfer', 'other')", name=op.f('ck_payments_method')),
    sa.CheckConstraint('(cancelled_at IS NULL) = (cancel_reason IS NULL)', name=op.f('ck_payments_cancellation')),
    sa.CheckConstraint('amount_cents > 0 AND amount_cents <= 9999999999', name=op.f('ck_payments_amount_cents')),
    sa.ForeignKeyConstraint(['order_id'], ['service_orders.id'], name=op.f('fk_payments_order_id_service_orders')),
    sa.ForeignKeyConstraint(['received_by'], ['users.id'], name=op.f('fk_payments_received_by_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_payments'))
    )
    op.create_index(op.f('ix_payments_order_id'), 'payments', ['order_id'], unique=False)
    op.create_index(op.f('ix_payments_received_by'), 'payments', ['received_by'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_payments_received_by'), table_name='payments')
    op.drop_index(op.f('ix_payments_order_id'), table_name='payments')
    op.drop_table('payments')
    op.drop_index(op.f('ix_order_notifications_order_id'), table_name='order_notifications')
    op.drop_index(op.f('ix_order_notifications_notified_by'), table_name='order_notifications')
    op.drop_table('order_notifications')
