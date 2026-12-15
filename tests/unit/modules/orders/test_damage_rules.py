import math
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.orders.domain.damage import (
    MAX_DAMAGE_MARKS,
    MAX_DAMAGE_NOTE_LENGTH,
    DamageMark,
    DamageType,
    DamageView,
    ensure_room_for_another_mark,
    normalize_coordinate,
    normalize_damage_note,
)
from app.modules.orders.domain.errors import (
    InvalidDamageNoteError,
    InvalidDamagePositionError,
    TooManyDamageMarksError,
)


def test_the_diagram_has_the_five_views_of_the_paper_form_and_five_kinds_of_damage() -> None:
    assert [view.value for view in DamageView] == ["left", "right", "top", "front", "rear"]
    assert [kind.value for kind in DamageType] == ["dent", "scratch", "crack", "missing", "other"]


@pytest.mark.parametrize("value", [0, 0.0, 0.5, 1, 1.0, 5e-324, 0.9999999999999999])
def test_a_coordinate_from_zero_to_one_is_kept_as_a_float(value: float) -> None:
    coordinate = normalize_coordinate(value)

    assert coordinate == value
    assert type(coordinate) is float


@pytest.mark.parametrize("value", [-0.0000001, 1.0000001, -1, 2, math.nan, math.inf, -math.inf])
def test_a_coordinate_outside_the_drawing_or_not_finite_is_rejected(value: float) -> None:
    with pytest.raises(InvalidDamagePositionError, match="Invalid damage mark position"):
        normalize_coordinate(value)


@given(st.floats(min_value=0, max_value=1))
def test_every_coordinate_inside_the_drawing_is_accepted_unchanged(value: float) -> None:
    assert normalize_coordinate(value) == value


@given(st.floats(allow_nan=True, allow_infinity=True).filter(lambda value: not 0 <= value <= 1))
def test_no_coordinate_outside_the_drawing_is_accepted(value: float) -> None:
    with pytest.raises(InvalidDamagePositionError):
        normalize_coordinate(value)


def test_a_damage_note_is_trimmed_and_a_blank_one_is_no_note() -> None:
    assert normalize_damage_note("  deep, near the handle ") == "deep, near the handle"
    assert normalize_damage_note("   ") is None
    assert normalize_damage_note("") is None
    assert normalize_damage_note("n" * MAX_DAMAGE_NOTE_LENGTH) == "n" * MAX_DAMAGE_NOTE_LENGTH
    assert MAX_DAMAGE_NOTE_LENGTH == 200


@pytest.mark.parametrize("note", ["n" * (MAX_DAMAGE_NOTE_LENGTH + 1), "line\nbreak", "tab\there"])
def test_a_damage_note_too_long_or_with_control_characters_is_rejected(note: str) -> None:
    with pytest.raises(InvalidDamageNoteError, match="Invalid damage mark note"):
        normalize_damage_note(note)


def test_an_order_takes_marks_until_it_holds_the_most_allowed() -> None:
    assert MAX_DAMAGE_MARKS == 200
    ensure_room_for_another_mark(0)
    ensure_room_for_another_mark(MAX_DAMAGE_MARKS - 1)

    for held in (MAX_DAMAGE_MARKS, MAX_DAMAGE_MARKS + 1):
        with pytest.raises(TooManyDamageMarksError, match="This order already has the most damage marks allowed"):
            ensure_room_for_another_mark(held)


def test_the_audit_snapshot_of_a_mark_holds_what_can_be_compared() -> None:
    mark = DamageMark(
        id=uuid4(),
        order_id=uuid4(),
        view=DamageView.LEFT,
        x=0.25,
        y=0.75,
        damage_type=DamageType.DENT,
        note=None,
        created_at=datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
    )

    assert mark.audit_snapshot() == {"view": "left", "x": 0.25, "y": 0.75, "damage_type": "dent", "note": None}
