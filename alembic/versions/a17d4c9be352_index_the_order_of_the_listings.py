"""index the order of the listings

Revision ID: a17d4c9be352
Revises: f85c2e6da147
Create Date: 2026-12-16 21:34:52.660318

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a17d4c9be352'
down_revision: Union[str, Sequence[str], None] = 'f85c2e6da147'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema. A page is read from its first row on, without sorting the whole table."""
    op.create_index('ix_customers_lower_name_id', 'customers', [sa.text('lower(name)'), 'id'])
    op.create_index('ix_workers_lower_name_id', 'workers', [sa.text('lower(name)'), 'id'])
    op.create_index(
        'ix_vehicles_lower_brand_lower_model_id',
        'vehicles',
        [sa.text('lower(brand)'), sa.text('lower(model)'), 'id'],
    )
    op.create_index('ix_audit_log_created_at_id', 'audit_log', ['created_at', 'id'])
    op.create_index('ix_service_orders_received_at_folio_number', 'service_orders', ['received_at', 'folio_number'])
    # The new one starts with the same column.
    op.drop_index('ix_service_orders_received_at', table_name='service_orders')


def downgrade() -> None:
    """Downgrade schema."""
    op.create_index('ix_service_orders_received_at', 'service_orders', ['received_at'])
    op.drop_index('ix_service_orders_received_at_folio_number', table_name='service_orders')
    op.drop_index('ix_audit_log_created_at_id', table_name='audit_log')
    op.drop_index('ix_vehicles_lower_brand_lower_model_id', table_name='vehicles')
    op.drop_index('ix_workers_lower_name_id', table_name='workers')
    op.drop_index('ix_customers_lower_name_id', table_name='customers')
