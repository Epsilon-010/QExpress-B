"""let a customer have no phone

Revision ID: f85c2e6da147
Revises: e74b1d5c9a36
Create Date: 2026-12-16 20:10:44.209117

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f85c2e6da147'
down_revision: Union[str, Sequence[str], None] = 'e74b1d5c9a36'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column('customers', 'phone', existing_type=sa.String(length=20), nullable=True)


def downgrade() -> None:
    """Downgrade schema. A customer without phone is kept, with an empty one."""
    op.execute("UPDATE customers SET phone = '' WHERE phone IS NULL")
    op.alter_column('customers', 'phone', existing_type=sa.String(length=20), nullable=False)
