"""create order work items

Revision ID: aad2c29803e2
Revises: 8f5bf5df5ec0
Create Date: 2026-12-14 19:17:35.692426

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'aad2c29803e2'
down_revision: Union[str, Sequence[str], None] = '8f5bf5df5ec0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('order_work_items',
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('description', sa.String(length=300), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('unit_price_cents', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('worker_id', sa.Uuid(), nullable=True),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('cancel_reason', sa.String(length=300), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(status = 'cancelled') = (cancel_reason IS NOT NULL)", name=op.f('ck_order_work_items_cancel_reason')),
    sa.CheckConstraint("kind IN ('labor', 'part', 'outsourced')", name=op.f('ck_order_work_items_kind')),
    sa.CheckConstraint("status IN ('pending', 'in_progress', 'done', 'cancelled')", name=op.f('ck_order_work_items_status')),
    sa.CheckConstraint('quantity BETWEEN 1 AND 9999', name=op.f('ck_order_work_items_quantity')),
    sa.CheckConstraint('unit_price_cents BETWEEN 0 AND 99999999', name=op.f('ck_order_work_items_unit_price_cents')),
    sa.ForeignKeyConstraint(['order_id'], ['service_orders.id'], name=op.f('fk_order_work_items_order_id_service_orders')),
    sa.ForeignKeyConstraint(['worker_id'], ['workers.id'], name=op.f('fk_order_work_items_worker_id_workers')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_order_work_items')),
    sa.UniqueConstraint('order_id', 'position', name=op.f('uq_order_work_items_order_id'))
    )
    op.create_index(op.f('ix_order_work_items_order_id'), 'order_work_items', ['order_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_order_work_items_order_id'), table_name='order_work_items')
    op.drop_table('order_work_items')
