"""The yes/no inventory of the vehicle: what it carries when it is received."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID, uuid4

from app.modules.orders.domain.errors import (
    DuplicateInventoryConceptError,
    InvalidInventoryAnswerError,
    InvalidInventoryNoteError,
    UnknownInventoryConceptError,
)
from app.shared.domain.text import optional_text

MAX_CONCEPT_NAME_LENGTH = 80
MAX_INVENTORY_NOTE_LENGTH = 200

INVENTORY_AUDIT_ENTITY = "order_inventory"


class Section(StrEnum):
    """The three columns of the inventory on the paper form, left to right."""

    EXTERIOR = "exterior"
    INTERIOR = "interior"
    ACCESSORY = "accessory"


class Subsection(StrEnum):
    DOCUMENTS = "documents"
    MATS = "mats"
    MECHANICAL = "mechanical"


class ValueType(StrEnum):
    YES_NO = "yes_no"
    TEXT = "text"


@dataclass(frozen=True)
class InventoryConcept:
    id: UUID
    section: Section
    subsection: Subsection | None
    name: str
    value_type: ValueType
    position: int
    is_active: bool


@dataclass(frozen=True)
class InventoryAnswer:
    """What was written next to a concept, as it arrives."""

    concept_id: UUID
    present: bool | None
    note: str | None


@dataclass(frozen=True)
class InventoryItem:
    """`present` is the yes/no of a yes/no concept; a text concept keeps its value in `note`."""

    id: UUID
    order_id: UUID
    concept_id: UUID
    present: bool | None
    note: str | None


def _item(order_id: UUID, answer: InventoryAnswer, concept: InventoryConcept) -> InventoryItem:
    note = optional_text(answer.note or "", MAX_INVENTORY_NOTE_LENGTH, InvalidInventoryNoteError)
    if concept.value_type is ValueType.YES_NO and answer.present is None:
        raise InvalidInventoryAnswerError("A yes/no concept needs yes or no")
    if concept.value_type is ValueType.TEXT and (answer.present is not None or note is None):
        raise InvalidInventoryAnswerError("A text concept needs a note and no yes or no")
    return InventoryItem(id=uuid4(), order_id=order_id, concept_id=concept.id, present=answer.present, note=note)


def build_inventory(
    order_id: UUID, answers: Iterable[InventoryAnswer], active_concepts: Iterable[InventoryConcept]
) -> list[InventoryItem]:
    """The whole inventory of an order from its answers, in the order they were given.

    Every answer refers to a different concept of the active catalog.
    """
    concepts = {concept.id: concept for concept in active_concepts}
    items: dict[UUID, InventoryItem] = {}
    for answer in answers:
        concept = concepts.get(answer.concept_id)
        if concept is None:
            raise UnknownInventoryConceptError
        if concept.id in items:
            raise DuplicateInventoryConceptError
        items[concept.id] = _item(order_id, answer, concept)
    return list(items.values())


def inventory_snapshot(items: Iterable[InventoryItem]) -> dict[str, object]:
    """What the audit trail compares: `<concept id>.present` and `<concept id>.note`, only when set."""
    snapshot: dict[str, object] = {}
    for item in items:
        if item.present is not None:
            snapshot[f"{item.concept_id}.present"] = item.present
        if item.note is not None:
            snapshot[f"{item.concept_id}.note"] = item.note
    return snapshot
