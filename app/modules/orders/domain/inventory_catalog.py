"""The concepts of the yes/no inventory printed on the paper order.

ASSUMPTION, to be confirmed by the workshop owner: this list was written from the usual layout of
the form, not copied from the workshop's own sheet.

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
        "Unidad de luces",
        "1/4 de luces",
        "Antena",
        "Espejos laterales",
        "Cristales",
        "Emblemas",
        "Llantas",
        "Tapones de ruedas",
        "Molduras completas",
        "Tapón de gasolina",
        "Carrocería sin golpes",
        "Bocinas de claxon",
        "Limpiadores (plumas)",
    ),
    *_yes_no(
        "interior",
        None,
        "Instrumentos de tablero",
        "Calefacción",
        "Radio",
        "Bocinas",
        "Encendedor",
        "Espejo retrovisor",
        "Ceniceros",
        "Cinturones",
        "Botones de interiores",
        "Manijas de interiores",
        "Vestiduras",
    ),
    *_yes_no("interior", "mats", "Tapetes de alfombra", "Tapetes de hule"),
    *_yes_no(
        "accessory",
        None,
        "Gato",
        "Maneral de gato",
        "Llave de ruedas",
        "Estuche de herramientas",
        "Triángulo de seguridad",
        "Llanta de refacción",
        "Extinguidor",
    ),
    *_yes_no(
        "accessory",
        "mechanical",
        "Claxon",
        "Tapón de aceite",
        "Tapón de radiador",
        "Varilla de aceite",
        "Filtro de aire",
        "Batería",
    ),
    *_yes_no("accessory", "documents", "Póliza de seguro", "Tarjeta de circulación", "Manual del propietario"),
    CatalogEntry("accessory", None, "Otras", "text"),
)
