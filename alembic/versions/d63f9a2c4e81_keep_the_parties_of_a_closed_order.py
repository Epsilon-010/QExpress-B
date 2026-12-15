"""keep the parties of a closed order

Revision ID: d63f9a2c4e81
Revises: c52e8f1b3d70
Create Date: 2026-12-15 14:20:09.551872

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'd63f9a2c4e81'
down_revision: Union[str, Sequence[str], None] = 'c52e8f1b3d70'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema. What a closed order had when it was closed was not stored: it keeps today's data."""
    op.add_column('service_orders', sa.Column('closed_snapshot', postgresql.JSONB(), nullable=True))
    op.execute(
        """
        UPDATE service_orders AS o
        SET closed_snapshot = jsonb_build_object(
            'customer', jsonb_build_object(
                'id', c.id, 'name', c.name, 'phone', c.phone,
                'address', c.address, 'postal_code', c.postal_code, 'rfc', c.rfc
            ),
            'vehicle', jsonb_build_object(
                'id', v.id, 'brand', v.brand, 'model', v.model, 'type', v.type, 'color', v.color,
                'plates', v.plates, 'vin', v.vin, 'engine_number', v.engine_number
            )
        )
        FROM customers AS c, vehicles AS v
        WHERE c.id = o.customer_id AND v.id = o.vehicle_id AND o.status IN ('delivered', 'cancelled')
        """
    )


def downgrade() -> None:
    """Downgrade schema. A closed order shows its customer and its vehicle as they are now again."""
    op.drop_column('service_orders', 'closed_snapshot')
