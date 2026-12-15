from uuid import UUID, uuid4

import pytest

from app.modules.orders.domain.errors import (
    DuplicateInventoryConceptError,
    InvalidInventoryAnswerError,
    InvalidInventoryNoteError,
    UnknownInventoryConceptError,
)
from app.modules.orders.domain.inventory import (
    MAX_INVENTORY_NOTE_LENGTH,
    InventoryAnswer,
    InventoryConcept,
    InventoryItem,
    Section,
    Subsection,
    ValueType,
    build_inventory,
    inventory_snapshot,
)
from app.modules.orders.domain.inventory_catalog import INVENTORY_CATALOG

ORDER = uuid4()


def _concept(value_type: ValueType = ValueType.YES_NO, name: str = "Antena") -> InventoryConcept:
    return InventoryConcept(
        id=uuid4(),
        section=Section.EXTERIOR,
        subsection=None,
        name=name,
        value_type=value_type,
        position=1,
        is_active=True,
    )


def _build(answers: list[InventoryAnswer], *concepts: InventoryConcept) -> list[InventoryItem]:
    return build_inventory(ORDER, answers, concepts)


def test_an_inventory_has_one_item_per_answer_in_the_order_they_were_sent() -> None:
    antenna, glass, others = _concept(), _concept(name="Cristales"), _concept(ValueType.TEXT, "Otras")

    items = _build(
        [
            InventoryAnswer(glass.id, present=False, note=" cracked "),
            InventoryAnswer(antenna.id, present=True, note=None),
            InventoryAnswer(others.id, present=None, note=" roof rack "),
        ],
        antenna,
        glass,
        others,
    )

    assert [(item.order_id, item.concept_id, item.present, item.note) for item in items] == [
        (ORDER, glass.id, False, "cracked"),
        (ORDER, antenna.id, True, None),
        (ORDER, others.id, None, "roof rack"),
    ]
    assert all(isinstance(item.id, UUID) and item.id.version == 4 for item in items)
    assert len({item.id for item in items}) == 3


def test_an_empty_inventory_is_allowed() -> None:
    assert _build([], _concept()) == []


def test_a_blank_note_on_a_yes_no_concept_is_no_note() -> None:
    antenna = _concept()

    [item] = _build([InventoryAnswer(antenna.id, present=True, note="  ")], antenna)

    assert item.note is None


def test_a_concept_outside_the_active_catalog_is_rejected() -> None:
    with pytest.raises(UnknownInventoryConceptError, match="Unknown inventory concept"):
        _build([InventoryAnswer(uuid4(), present=True, note=None)], _concept())


def test_a_concept_cannot_be_answered_twice() -> None:
    antenna = _concept()

    with pytest.raises(DuplicateInventoryConceptError, match="An inventory concept is repeated"):
        _build(
            [
                InventoryAnswer(antenna.id, present=True, note=None),
                InventoryAnswer(antenna.id, present=False, note=None),
            ],
            antenna,
        )


def test_a_yes_no_concept_needs_yes_or_no() -> None:
    antenna = _concept()

    with pytest.raises(InvalidInventoryAnswerError, match="A yes/no concept needs yes or no"):
        _build([InventoryAnswer(antenna.id, present=None, note="missing")], antenna)


def test_a_text_concept_carries_its_value_in_the_note() -> None:
    others = _concept(ValueType.TEXT, "Otras")

    for answer in (
        InventoryAnswer(others.id, present=True, note="roof rack"),
        InventoryAnswer(others.id, present=None, note=None),
        InventoryAnswer(others.id, present=None, note=" "),
    ):
        with pytest.raises(InvalidInventoryAnswerError, match="A text concept needs a note and no yes or no"):
            _build([answer], others)


def test_a_note_has_a_length_limit() -> None:
    antenna = _concept()

    [item] = _build([InventoryAnswer(antenna.id, present=True, note="n" * MAX_INVENTORY_NOTE_LENGTH)], antenna)
    assert item.note == "n" * MAX_INVENTORY_NOTE_LENGTH
    with pytest.raises(InvalidInventoryNoteError, match="Invalid inventory note"):
        _build([InventoryAnswer(antenna.id, present=True, note="n" * (MAX_INVENTORY_NOTE_LENGTH + 1))], antenna)


def test_the_audit_snapshot_of_an_inventory_is_flat_and_skips_empty_values() -> None:
    antenna, others = _concept(), _concept(ValueType.TEXT, "Otras")
    items = _build(
        [
            InventoryAnswer(antenna.id, present=False, note="broken"),
            InventoryAnswer(others.id, present=None, note="roof rack"),
        ],
        antenna,
        others,
    )

    assert inventory_snapshot(items) == {
        f"{antenna.id}.present": False,
        f"{antenna.id}.note": "broken",
        f"{others.id}.note": "roof rack",
    }
    assert inventory_snapshot([]) == {}


def test_the_catalog_lists_the_concepts_of_the_paper_order() -> None:
    columns: dict[str, list[str]] = {}
    for entry in INVENTORY_CATALOG:
        columns.setdefault(entry.section, []).append(entry.name)

    # Each column top to bottom as printed, without its heading rows nor the fuel level.
    assert columns == {
        "exterior": [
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
            "Manual",
            "Portadocumentos",
            "Permiso provisional",
            "Otras",
        ],
        "interior": [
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
            "Plástico alfombra",
            "Botones de interiores",
            "Manijas de interiores",
            "Cristales",
            "Vestiduras",
        ],
        "accessory": [
            "Extintor",
            "Gato",
            "Maneral de gato",
            "Llave de ruedas",
            "Estuche de herramientas",
            "Triángulo de seguridad",
            "Llanta de refacción",
            "Cables p/corriente",
            "Dado tuerca de seg.",
            "Tapón de aceite",
            "Tapón de radiador",
            "Varilla de aceite",
            "Filtro de aceite",
            "Batería (MCA)",
            "Rines",
        ],
    }
    assert list(columns) == [section.value for section in Section]


def test_the_catalog_puts_the_concepts_under_the_headings_of_the_paper_order() -> None:
    by_heading: dict[str, list[str]] = {}
    for entry in INVENTORY_CATALOG:
        if entry.subsection is not None:
            by_heading.setdefault(f"{entry.section}/{entry.subsection}", []).append(entry.name)

    assert by_heading == {
        "exterior/documents": ["Manual", "Portadocumentos", "Permiso provisional"],
        "interior/mats": ["Plástico alfombra"],
        "accessory/mechanical": [
            "Tapón de aceite",
            "Tapón de radiador",
            "Varilla de aceite",
            "Filtro de aceite",
            "Batería (MCA)",
            "Rines",
        ],
    }
    assert [entry.name for entry in INVENTORY_CATALOG if entry.value_type == "text"] == ["Otras"]
    assert {entry.subsection for entry in INVENTORY_CATALOG} == {None, *(s.value for s in Subsection)}
