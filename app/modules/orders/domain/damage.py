"""The damage diagram: marks on the five views of the car for what it already has when it is received."""

import math
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.modules.orders.domain.errors import (
    InvalidDamageNoteError,
    InvalidDamagePositionError,
    TooManyDamageMarksError,
)
from app.shared.domain.text import optional_text

# Far more than a car full of dents needs; a bound keeps an order from growing without end.
MAX_DAMAGE_MARKS = 200
MAX_DAMAGE_NOTE_LENGTH = 200

DAMAGE_MARK_AUDIT_ENTITY = "order_damage_mark"


class DamageView(StrEnum):
    """The five drawings of the car on the paper form."""

    LEFT = "left"
    RIGHT = "right"
    TOP = "top"
    FRONT = "front"
    REAR = "rear"


class DamageType(StrEnum):
    DENT = "dent"
    SCRATCH = "scratch"
    CRACK = "crack"
    MISSING = "missing"
    OTHER = "other"


def normalize_coordinate(value: float) -> float:
    """A position along one side of the drawing: 0 is one edge and 1 the opposite one."""
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise InvalidDamagePositionError
    return float(value)


def normalize_damage_note(raw: str) -> str | None:
    return optional_text(raw, MAX_DAMAGE_NOTE_LENGTH, InvalidDamageNoteError)


def ensure_room_for_another_mark(held: int) -> None:
    """`held` is how many marks the order has now."""
    if held >= MAX_DAMAGE_MARKS:
        raise TooManyDamageMarksError


@dataclass(frozen=True)
class DamageMark:
    """One mark on a view. `x` and `y` go from 0 to 1, so the mark can be drawn at any size."""

    id: UUID
    order_id: UUID
    view: DamageView
    x: float
    y: float
    damage_type: DamageType
    note: str | None
    created_at: datetime

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares."""
        return {
            "view": self.view.value,
            "x": self.x,
            "y": self.y,
            "damage_type": self.damage_type.value,
            "note": self.note,
        }
