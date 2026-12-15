"""match the inventory concepts with the paper form

Revision ID: 7c1f0b6e2a54
Revises: 9435774fba89
Create Date: 2026-12-15 10:00:00.000000

"""
from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7c1f0b6e2a54'
down_revision: Union[str, Sequence[str], None] = '9435774fba89'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# A concept is (section, subsection, name, position). Both lists are copies, so the migration keeps
# working when the code changes. Each pair is what a concept was and what it is on the workshop's
# own sheet: the row keeps its id, so the answers of existing orders stay with it.
KEPT = [
    (("exterior", None, "Unidad de luces", 1), ("exterior", None, "Unidad de luz", 1)),
    (("exterior", None, "Antena", 3), ("exterior", None, "Antena", 2)),
    (("exterior", None, "Espejos laterales", 4), ("exterior", None, "Espejos laterales", 3)),
    (("exterior", None, "Emblemas", 6), ("exterior", None, "Emblemas", 5)),
    (("exterior", None, "Llantas", 7), ("exterior", None, "Llantas (4)", 6)),
    (("exterior", None, "Tapones de ruedas", 8), ("exterior", None, "Tapones de rueda (4)", 7)),
    (("exterior", None, "Molduras completas", 9), ("exterior", None, "Molduras completas", 8)),
    (("exterior", None, "Tapón de gasolina", 10), ("exterior", None, "Tapón de gasolina", 9)),
    (("accessory", "mechanical", "Claxon", 34), ("exterior", None, "Claxon", 11)),
    (("accessory", "documents", "Manual del propietario", 42), ("exterior", "documents", "Manual", 12)),
    (("accessory", None, "Otras", 43), ("exterior", None, "Otras", 15)),
    (("interior", None, "Instrumentos de tablero", 14), ("interior", None, "Instrumentos de tablero", 16)),
    (("interior", None, "Calefacción", 15), ("interior", None, "Calefacción", 19)),
    (("exterior", None, "Limpiadores (plumas)", 13), ("interior", None, "Limpiadores", 20)),
    (("interior", None, "Radio", 16), ("interior", None, "Radio / Tipo", 21)),
    (("interior", None, "Encendedor", 18), ("interior", None, "Encendedor", 23)),
    (("interior", None, "Espejo retrovisor", 19), ("interior", None, "Espejo retrovisor", 24)),
    (("interior", None, "Botones de interiores", 22), ("interior", None, "Botones de interiores", 27)),
    (("interior", None, "Manijas de interiores", 23), ("interior", None, "Manijas de interiores", 28)),
    (("exterior", None, "Cristales", 5), ("interior", None, "Cristales", 29)),
    (("interior", None, "Vestiduras", 24), ("interior", None, "Vestiduras", 30)),
    (("accessory", None, "Extinguidor", 33), ("accessory", None, "Extintor", 31)),
    (("accessory", None, "Gato", 27), ("accessory", None, "Gato", 32)),
    (("accessory", None, "Maneral de gato", 28), ("accessory", None, "Maneral de gato", 33)),
    (("accessory", None, "Llave de ruedas", 29), ("accessory", None, "Llave de ruedas", 34)),
    (("accessory", None, "Estuche de herramientas", 30), ("accessory", None, "Estuche de herramientas", 35)),
    (("accessory", None, "Triángulo de seguridad", 31), ("accessory", None, "Triángulo de seguridad", 36)),
    (("accessory", None, "Llanta de refacción", 32), ("accessory", None, "Llanta de refacción", 37)),
    (("accessory", "mechanical", "Tapón de aceite", 35), ("accessory", "mechanical", "Tapón de aceite", 40)),
    (("accessory", "mechanical", "Tapón de radiador", 36), ("accessory", "mechanical", "Tapón de radiador", 41)),
    (("accessory", "mechanical", "Varilla de aceite", 37), ("accessory", "mechanical", "Varilla de aceite", 42)),
    (("accessory", "mechanical", "Batería", 39), ("accessory", "mechanical", "Batería (MCA)", 44)),
]

# Not on the sheet. The rows stay, out of use, because an order may have an answer about them.
RETIRED = [
    ("exterior", None, "1/4 de luces", 2),
    ("exterior", None, "Carrocería sin golpes", 11),
    ("exterior", None, "Bocinas de claxon", 12),
    ("interior", None, "Bocinas", 17),
    ("interior", None, "Ceniceros", 20),
    ("interior", None, "Cinturones", 21),
    ("interior", "mats", "Tapetes de alfombra", 25),
    ("interior", "mats", "Tapetes de hule", 26),
    ("accessory", "mechanical", "Filtro de aire", 38),
    ("accessory", "documents", "Póliza de seguro", 40),
    ("accessory", "documents", "Tarjeta de circulación", 41),
]

ADDED = [
    ("exterior", None, "Toldo corredizo", 4),
    ("exterior", None, "Golpes carrocería", 10),
    ("exterior", "documents", "Portadocumentos", 13),
    ("exterior", "documents", "Permiso provisional", 14),
    ("interior", None, "Mecanismos de limp.", 17),
    ("interior", None, "Intermitentes", 18),
    ("interior", None, "Botones de radio", 22),
    ("interior", None, "Ceniceros / Cinturones", 25),
    ("interior", "mats", "Plástico alfombra", 26),
    ("accessory", None, "Cables p/corriente", 38),
    ("accessory", None, "Dado tuerca de seg.", 39),
    ("accessory", "mechanical", "Filtro de aceite", 43),
    ("accessory", "mechanical", "Rines", 45),
]

concepts = sa.table(
    "inventory_concepts",
    sa.column("id", sa.Uuid()),
    sa.column("section", sa.String()),
    sa.column("subsection", sa.String()),
    sa.column("name", sa.String()),
    sa.column("value_type", sa.String()),
    sa.column("position", sa.Integer()),
    sa.column("is_active", sa.Boolean()),
)
answers = sa.table("order_inventory_items", sa.column("concept_id", sa.Uuid()))


def _change(changes):
    """Turn each concept into its new form. Ids are read first: the new name of one may be the old one of another."""
    connection = op.get_bind()
    ids = [
        connection.execute(sa.select(concepts.c.id).where(concepts.c.section == old[0], concepts.c.name == old[2])).scalar_one()
        for old, _ in changes
    ]
    for concept_id, (_, (section, subsection, name, position)) in zip(ids, changes, strict=True):
        op.execute(
            concepts.update()
            .where(concepts.c.id == concept_id)
            .values(section=section, subsection=subsection, name=name, position=position)
        )


def _set_retired_active(is_active):
    for section, _, name, _ in RETIRED:
        op.execute(
            concepts.update()
            .where(concepts.c.section == section, concepts.c.name == name)
            .values(is_active=is_active)
        )


def upgrade() -> None:
    """Upgrade schema."""
    _set_retired_active(False)
    _change(KEPT)
    op.bulk_insert(
        concepts,
        [
            {"id": uuid4(), "section": section, "subsection": subsection, "name": name, "value_type": "yes_no", "position": position, "is_active": True}
            for section, subsection, name, position in ADDED
        ],
    )


def downgrade() -> None:
    """Downgrade schema. The answers about the added concepts go with them: the old catalog has no place for those."""
    added = sa.or_(*[sa.and_(concepts.c.section == section, concepts.c.name == name) for section, _, name, _ in ADDED])
    op.execute(answers.delete().where(answers.c.concept_id.in_(sa.select(concepts.c.id).where(added))))
    op.execute(concepts.delete().where(added))
    _change([(new, old) for old, new in KEPT])
    _set_retired_active(True)
