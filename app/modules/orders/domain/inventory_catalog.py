"""The concepts of the yes/no inventory printed on the paper order.

Copied from the workshop's own sheet, column by column and top to bottom. Two kinds of row are not
concepts: the headings (documents, mats, mechanical), which are the subsections, and the fuel level
("Litros"), which is a field of the order.

The catalog lives in the `inventory_concepts` table and the migrations fill it. This list is what
that table has to hold: changing it means a new migration that changes the rows as well (a test
compares both). The names are in Spanish because the workshop staff reads them.
"""

from typing import NamedTuple


class CatalogEntry(NamedTuple):
    section: str
    subsection: str | None
    name: str
    value_type: str


def _yes_no(section: str, subsection: str | None, *names: str) -> list[CatalogEntry]:
    return [CatalogEntry(section, subsection, name, "yes_no") for name in names]


# In the order they are shown; the position of a concept is its place in this list, from 1.
INVENTORY_CATALOG: tuple[CatalogEntry, ...] = (
    *_yes_no(
        "exterior",
        None,
        "Unidad de luz",
        "Antena",
        "Espejos laterales",
        "Toldo corredizo",
        "Emblemas",
        "Llantas (4)",
        "Tapones de rueda (4)",
        "Molduras completas",
        "Tapón de gasolina",
        "Golpes carrocería",
        "Claxon",
    ),
    *_yes_no("exterior", "documents", "Manual", "Portadocumentos", "Permiso provisional"),
    CatalogEntry("exterior", None, "Otras", "text"),
    *_yes_no(
        "interior",
        None,
        "Instrumentos de tablero",
        "Mecanismos de limp.",
        "Intermitentes",
        "Calefacción",
        "Limpiadores",
        "Radio / Tipo",
        "Botones de radio",
        "Encendedor",
        "Espejo retrovisor",
        "Ceniceros / Cinturones",
    ),
    *_yes_no("interior", "mats", "Plástico alfombra"),
    *_yes_no(
        "interior",
        None,
        "Botones de interiores",
        "Manijas de interiores",
        "Cristales",
        "Vestiduras",
    ),
    *_yes_no(
        "accessory",
        None,
        "Extintor",
        "Gato",
        "Maneral de gato",
        "Llave de ruedas",
        "Estuche de herramientas",
        "Triángulo de seguridad",
        "Llanta de refacción",
        "Cables p/corriente",
        "Dado tuerca de seg.",
    ),
    *_yes_no(
        "accessory",
        "mechanical",
        "Tapón de aceite",
        "Tapón de radiador",
        "Varilla de aceite",
        "Filtro de aceite",
        "Batería (MCA)",
        "Rines",
    ),
)
