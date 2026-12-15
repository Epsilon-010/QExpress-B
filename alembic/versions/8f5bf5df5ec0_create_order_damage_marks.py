"""create order damage marks

Revision ID: 8f5bf5df5ec0
Revises: 32ed31a3704d
Create Date: 2026-12-14 18:42:00.940913

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8f5bf5df5ec0'
down_revision: Union[str, Sequence[str], None] = '32ed31a3704d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('order_damage_marks',
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('view', sa.String(length=10), nullable=False),
    sa.Column('x', sa.Double(), nullable=False),
    sa.Column('y', sa.Double(), nullable=False),
    sa.Column('damage_type', sa.String(length=20), nullable=False),
    sa.Column('note', sa.String(length=200), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("damage_type IN ('dent', 'scratch', 'crack', 'missing', 'other')", name=op.f('ck_order_damage_marks_damage_type')),
    sa.CheckConstraint("view IN ('left', 'right', 'top', 'front', 'rear')", name=op.f('ck_order_damage_marks_view')),
    sa.CheckConstraint('x BETWEEN 0 AND 1', name=op.f('ck_order_damage_marks_x')),
    sa.CheckConstraint('y BETWEEN 0 AND 1', name=op.f('ck_order_damage_marks_y')),
    sa.ForeignKeyConstraint(['order_id'], ['service_orders.id'], name=op.f('fk_order_damage_marks_order_id_service_orders')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_order_damage_marks'))
    )
    op.create_index(op.f('ix_order_damage_marks_order_id'), 'order_damage_marks', ['order_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_order_damage_marks_order_id'), table_name='order_damage_marks')
    op.drop_table('order_damage_marks')
