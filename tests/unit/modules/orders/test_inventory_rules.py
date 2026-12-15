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
    by_group: dict[tuple[str, str | None], list[str]] = {}
    for entry in INVENTORY_CATALOG:
        by_group.setdefault((entry.section, entry.subsection), []).append(entry.name)

    assert list(by_group) == [
        ("exterior", None),
        ("interior", None),
        ("interior", "mats"),
        ("accessory", None),
        ("accessory", "mechanical"),
        ("accessory", "documents"),
    ]
    assert (len(by_group["exterior", None]), len(by_group["interior", None]), len(by_group["accessory", None])) == (
        13,
        11,
        8,
    )
    assert by_group["interior", "mats"] == ["Tapetes de alfombra", "Tapetes de hule"]
    assert by_group["accessory", "documents"] == [
        "Póliza de seguro",
        "Tarjeta de circulación",
        "Manual del propietario",
    ]
    assert len(by_group["accessory", "mechanical"]) == 6
    assert [entry.name for entry in INVENTORY_CATALOG if entry.value_type == "text"] == ["Otras"]
    assert len(INVENTORY_CATALOG) == 43
    assert {entry.section for entry in INVENTORY_CATALOG} == {section.value for section in Section}
    assert {entry.subsection for entry in INVENTORY_CATALOG} == {None, *(s.value for s in Subsection)}
    assert len({(entry.section, entry.name) for entry in INVENTORY_CATALOG}) == 43
