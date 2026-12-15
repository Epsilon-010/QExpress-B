"""create service orders and the inventory catalog

Revision ID: 32ed31a3704d
Revises: 5038b90642ef
Create Date: 2026-12-14 17:52:08.684783

"""
from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '32ed31a3704d'
down_revision: Union[str, Sequence[str], None] = '5038b90642ef'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The yes/no inventory of the paper order as (section, subsection, name, value type), in the order
# it is shown. A copy of `INVENTORY_CATALOG` (app/modules/orders/domain/inventory_catalog.py) as it
# was when this migration was written: a migration must keep working when the code changes, so it
# imports nothing from the application. ASSUMPTION to be confirmed by the workshop owner.
INVENTORY_CATALOG = [
    ("exterior", None, "Unidad de luces", "yes_no"),
    ("exterior", None, "1/4 de luces", "yes_no"),
    ("exterior", None, "Antena", "yes_no"),
    ("exterior", None, "Espejos laterales", "yes_no"),
    ("exterior", None, "Cristales", "yes_no"),
    ("exterior", None, "Emblemas", "yes_no"),
    ("exterior", None, "Llantas", "yes_no"),
    ("exterior", None, "Tapones de ruedas", "yes_no"),
    ("exterior", None, "Molduras completas", "yes_no"),
    ("exterior", None, "Tapón de gasolina", "yes_no"),
    ("exterior", None, "Carrocería sin golpes", "yes_no"),
    ("exterior", None, "Bocinas de claxon", "yes_no"),
    ("exterior", None, "Limpiadores (plumas)", "yes_no"),
    ("interior", None, "Instrumentos de tablero", "yes_no"),
    ("interior", None, "Calefacción", "yes_no"),
    ("interior", None, "Radio", "yes_no"),
    ("interior", None, "Bocinas", "yes_no"),
    ("interior", None, "Encendedor", "yes_no"),
    ("interior", None, "Espejo retrovisor", "yes_no"),
    ("interior", None, "Ceniceros", "yes_no"),
    ("interior", None, "Cinturones", "yes_no"),
    ("interior", None, "Botones de interiores", "yes_no"),
    ("interior", None, "Manijas de interiores", "yes_no"),
    ("interior", None, "Vestiduras", "yes_no"),
    ("interior", "mats", "Tapetes de alfombra", "yes_no"),
    ("interior", "mats", "Tapetes de hule", "yes_no"),
    ("accessory", None, "Gato", "yes_no"),
    ("accessory", None, "Maneral de gato", "yes_no"),
    ("accessory", None, "Llave de ruedas", "yes_no"),
    ("accessory", None, "Estuche de herramientas", "yes_no"),
    ("accessory", None, "Triángulo de seguridad", "yes_no"),
    ("accessory", None, "Llanta de refacción", "yes_no"),
    ("accessory", None, "Extinguidor", "yes_no"),
    ("accessory", "mechanical", "Claxon", "yes_no"),
    ("accessory", "mechanical", "Tapón de aceite", "yes_no"),
    ("accessory", "mechanical", "Tapón de radiador", "yes_no"),
    ("accessory", "mechanical", "Varilla de aceite", "yes_no"),
    ("accessory", "mechanical", "Filtro de aire", "yes_no"),
    ("accessory", "mechanical", "Batería", "yes_no"),
    ("accessory", "documents", "Póliza de seguro", "yes_no"),
    ("accessory", "documents", "Tarjeta de circulación", "yes_no"),
    ("accessory", "documents", "Manual del propietario", "yes_no"),
    ("accessory", None, "Otras", "text"),
]


def upgrade() -> None:
    """Upgrade schema."""
    inventory_concepts = op.create_table('inventory_concepts',
    sa.Column('section', sa.String(length=20), nullable=False),
    sa.Column('subsection', sa.String(length=20), nullable=True),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('value_type', sa.String(length=20), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("section IN ('exterior', 'interior', 'accessory')", name=op.f('ck_inventory_concepts_section')),
    sa.CheckConstraint("subsection IN ('documents', 'mats', 'mechanical')", name=op.f('ck_inventory_concepts_subsection')),
    sa.CheckConstraint("value_type IN ('yes_no', 'text')", name=op.f('ck_inventory_concepts_value_type')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_inventory_concepts'))
    )
    # Ids are UUID4 made here, like every id of the system; the position is the place in the list.
    op.bulk_insert(
        inventory_concepts,
        [
            {"id": uuid4(), "section": section, "subsection": subsection, "name": name, "value_type": value_type, "position": position}
            for position, (section, subsection, name, value_type) in enumerate(INVENTORY_CATALOG, start=1)
        ],
    )
    op.create_table('service_orders',
    sa.Column('folio_number', sa.Integer(), nullable=False),
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('vehicle_id', sa.Uuid(), nullable=False),
    sa.Column('advisor_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('promised_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('odometer_km', sa.Integer(), nullable=True),
    sa.Column('fuel_level', sa.String(length=3), nullable=True),
    sa.Column('tower', sa.String(length=20), nullable=True),
    sa.Column('color_tag', sa.String(length=20), nullable=True),
    sa.Column('notify_phone', sa.String(length=20), nullable=True),
    sa.Column('notes', sa.String(length=2000), nullable=True),
    sa.Column('payment_method', sa.String(length=20), nullable=True),
    sa.Column('tracking_token', sa.String(length=64), nullable=True),
    sa.Column('tracking_token_created_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("fuel_level IN ('1/4', '1/2', '3/4', '1/1')", name=op.f('ck_service_orders_fuel_level')),
    sa.CheckConstraint("status IN ('received', 'diagnosing', 'awaiting_approval', 'in_progress', 'finished', 'notified', 'delivered', 'cancelled')", name=op.f('ck_service_orders_status')),
    sa.CheckConstraint('folio_number > 0', name=op.f('ck_service_orders_folio_number')),
    sa.CheckConstraint('odometer_km BETWEEN 0 AND 9999999', name=op.f('ck_service_orders_odometer_km')),
    sa.CheckConstraint('promised_at >= received_at', name=op.f('ck_service_orders_promised_at')),
    sa.ForeignKeyConstraint(['advisor_id'], ['users.id'], name=op.f('fk_service_orders_advisor_id_users')),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_service_orders_customer_id_customers')),
    sa.ForeignKeyConstraint(['vehicle_id'], ['vehicles.id'], name=op.f('fk_service_orders_vehicle_id_vehicles')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_service_orders')),
    sa.UniqueConstraint('folio_number', name=op.f('uq_service_orders_folio_number')),
    sa.UniqueConstraint('tracking_token', name=op.f('uq_service_orders_tracking_token'))
    )
    op.create_index(op.f('ix_service_orders_advisor_id'), 'service_orders', ['advisor_id'], unique=False)
    op.create_index(op.f('ix_service_orders_customer_id'), 'service_orders', ['customer_id'], unique=False)
    op.create_index(op.f('ix_service_orders_received_at'), 'service_orders', ['received_at'], unique=False)
    op.create_index(op.f('ix_service_orders_status'), 'service_orders', ['status'], unique=False)
    op.create_index(op.f('ix_service_orders_vehicle_id'), 'service_orders', ['vehicle_id'], unique=False)
    op.create_table('order_inventory_items',
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('concept_id', sa.Uuid(), nullable=False),
    sa.Column('present', sa.Boolean(), nullable=True),
    sa.Column('note', sa.String(length=200), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['concept_id'], ['inventory_concepts.id'], name=op.f('fk_order_inventory_items_concept_id_inventory_concepts')),
    sa.ForeignKeyConstraint(['order_id'], ['service_orders.id'], name=op.f('fk_order_inventory_items_order_id_service_orders')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_order_inventory_items')),
    sa.UniqueConstraint('order_id', 'concept_id', name=op.f('uq_order_inventory_items_order_id'))
    )
    op.create_index(op.f('ix_order_inventory_items_concept_id'), 'order_inventory_items', ['concept_id'], unique=False)
    op.create_table('order_status_history',
    sa.Column('order_id', sa.Uuid(), nullable=False),
    sa.Column('from_status', sa.String(length=20), nullable=True),
    sa.Column('to_status', sa.String(length=20), nullable=False),
    sa.Column('changed_by', sa.Uuid(), nullable=False),
    sa.Column('changed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('note', sa.String(length=300), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("from_status IN ('received', 'diagnosing', 'awaiting_approval', 'in_progress', 'finished', 'notified', 'delivered', 'cancelled')", name=op.f('ck_order_status_history_from_status')),
    sa.CheckConstraint("to_status IN ('received', 'diagnosing', 'awaiting_approval', 'in_progress', 'finished', 'notified', 'delivered', 'cancelled')", name=op.f('ck_order_status_history_to_status')),
    sa.ForeignKeyConstraint(['changed_by'], ['users.id'], name=op.f('fk_order_status_history_changed_by_users')),
    sa.ForeignKeyConstraint(['order_id'], ['service_orders.id'], name=op.f('fk_order_status_history_order_id_service_orders')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_order_status_history'))
    )
    op.create_index(op.f('ix_order_status_history_changed_by'), 'order_status_history', ['changed_by'], unique=False)
    op.create_index(op.f('ix_order_status_history_order_id'), 'order_status_history', ['order_id'], unique=False)
    op.create_foreign_key(op.f('fk_audit_log_order_id_service_orders'), 'audit_log', 'service_orders', ['order_id'], ['id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f('fk_audit_log_order_id_service_orders'), 'audit_log', type_='foreignkey')
    op.drop_index(op.f('ix_order_status_history_order_id'), table_name='order_status_history')
    op.drop_index(op.f('ix_order_status_history_changed_by'), table_name='order_status_history')
    op.drop_table('order_status_history')
    op.drop_index(op.f('ix_order_inventory_items_concept_id'), table_name='order_inventory_items')
    op.drop_table('order_inventory_items')
    op.drop_index(op.f('ix_service_orders_vehicle_id'), table_name='service_orders')
    op.drop_index(op.f('ix_service_orders_status'), table_name='service_orders')
    op.drop_index(op.f('ix_service_orders_received_at'), table_name='service_orders')
    op.drop_index(op.f('ix_service_orders_customer_id'), table_name='service_orders')
    op.drop_index(op.f('ix_service_orders_advisor_id'), table_name='service_orders')
    op.drop_table('service_orders')
    op.drop_table('inventory_concepts')
