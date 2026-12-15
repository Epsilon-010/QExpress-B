"""constrain the payment method of an order

Revision ID: 4fe7ce6916f9
Revises: e769203aad18
Create Date: 2026-12-14 20:44:00.112263

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4fe7ce6916f9'
down_revision: Union[str, Sequence[str], None] = 'e769203aad18'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_check_constraint(
        op.f("ck_service_orders_payment_method"),
        "service_orders",
        "payment_method IN ('cash', 'card', 'transfer', 'other')",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_service_orders_payment_method"), "service_orders", type_="check")
