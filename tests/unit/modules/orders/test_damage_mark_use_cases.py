from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.orders.application.use_cases import (
    AddDamageMark,
    AddDamageMarkCommand,
    GetOrder,
    RemoveDamageMark,
    UpdateDamageMark,
    UpdateDamageMarkCommand,
)
from app.modules.orders.domain.damage import MAX_DAMAGE_MARKS, DamageMark, DamageType, DamageView
from app.modules.orders.domain.errors import (
    DamageMarkNotFoundError,
    InvalidDamageNoteError,
    InvalidDamagePositionError,
    OrderClosedError,
    OrderNotFoundError,
    TooManyDamageMarksError,
)
from app.modules.orders.domain.order import OrderStatus
from app.modules.orders.domain.parties import CustomerRecord, VehicleRecord
from app.shared.domain.errors import InvalidValueError
from tests.unit.modules.fakes import audit_trail
from tests.unit.modules.orders.test_order_use_cases import World


def _add(world: World, order_id: UUID, **overrides: object) -> DamageMark:
    values: dict[str, object] = {"view": DamageView.LEFT, "x": 0.25, "y": 0.75, "damage_type": DamageType.DENT}
    command = AddDamageMarkCommand(**(values | overrides))  # type: ignore[arg-type]  # test helper forwards known fields
    return AddDamageMark(world.uow, world.orders, audit_trail(world.log, world.clock), world.clock)(
        world.advisor.id, order_id, command
    )


def _update(world: World, order_id: UUID, mark_id: UUID, **changes: object) -> DamageMark:
    command = UpdateDamageMarkCommand(**changes)  # type: ignore[arg-type]  # test helper forwards known fields
    return UpdateDamageMark(world.uow, world.orders, audit_trail(world.log, world.clock))(
        world.advisor.id, order_id, mark_id, command
    )


def _remove(world: World, order_id: UUID, mark_id: UUID) -> None:
    RemoveDamageMark(world.uow, world.orders, audit_trail(world.log, world.clock))(world.advisor.id, order_id, mark_id)


def _stored_mark(world: World, order_id: UUID, **overrides: object) -> DamageMark:
    """A mark that already exists, with a clean audit log, commit count and list of locks."""
    mark = _add(world, order_id, **overrides)
    world.log.entries.clear()
    world.orders.locked.clear()
    world.uow.commits = 0
    return mark


def test_adding_a_mark_stores_it_and_its_audit_entry_in_one_commit() -> None:
    world = World()
    order = world.stored()

    mark = _add(world, order.id, view=DamageView.REAR, x=0, y=1, damage_type=DamageType.SCRATCH, note=" deep ")

    assert mark == DamageMark(
        id=mark.id,
        order_id=order.id,
        view=DamageView.REAR,
        x=0.0,
        y=1.0,
        damage_type=DamageType.SCRATCH,
        note="deep",
        created_at=world.clock.now,
    )
    assert mark.id.version == 4
    assert world.orders.marks == {mark.id: mark}
    assert world.orders.locked == [order.id]
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        world.advisor.id,
        AuditAction.CREATE,
        "order_damage_mark",
        mark.id,
        order.id,
    )
    assert entry.changes == {
        "view": {"before": None, "after": "rear"},
        "x": {"before": None, "after": 0.0},
        "y": {"before": None, "after": 1.0},
        "damage_type": {"before": None, "after": "scratch"},
        "note": {"before": None, "after": "deep"},
    }


def test_a_mark_needs_no_note_and_a_blank_one_is_no_note() -> None:
    world = World()
    order = world.stored()

    assert _add(world, order.id).note is None
    assert _add(world, order.id, note="   ").note is None


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"x": -0.01}, InvalidDamagePositionError),
        ({"x": 1.01}, InvalidDamagePositionError),
        ({"y": -0.01}, InvalidDamagePositionError),
        ({"y": float("nan")}, InvalidDamagePositionError),
        ({"y": float("inf")}, InvalidDamagePositionError),
        ({"note": "n" * 201}, InvalidDamageNoteError),
        ({"note": "line\nbreak"}, InvalidDamageNoteError),
    ],
)
def test_a_mark_with_an_invalid_field_is_not_stored(
    overrides: dict[str, object], error: type[InvalidValueError]
) -> None:
    world = World()
    order = world.stored()

    with pytest.raises(error):
        _add(world, order.id, **overrides)

    assert world.orders.marks == {}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_order_holds_at_most_the_allowed_marks_and_the_marks_of_other_orders_do_not_count() -> None:
    world = World()
    full, other = world.stored(), world.stored()
    for _ in range(MAX_DAMAGE_MARKS - 1):
        _add(world, full.id)
    _add(world, other.id)
    last = _stored_mark(world, full.id)

    with pytest.raises(TooManyDamageMarksError, match="This order already has the most damage marks allowed"):
        _add(world, full.id)
    another = _add(world, other.id)

    assert len(world.orders.damage_marks(full.id)) == MAX_DAMAGE_MARKS
    assert last in world.orders.damage_marks(full.id)
    assert len(world.orders.damage_marks(other.id)) == 2
    assert another in world.orders.damage_marks(other.id)
    assert world.orders.locked == [full.id, other.id]
    assert [entry.entity_id for entry in world.log.entries] == [another.id]
    assert world.uow.commits == 1


def test_removing_a_mark_makes_room_for_another() -> None:
    world = World()
    order = world.stored()
    marks = [_add(world, order.id) for _ in range(MAX_DAMAGE_MARKS)]

    _remove(world, order.id, marks[0].id)
    added = _add(world, order.id)

    assert len(world.orders.damage_marks(order.id)) == MAX_DAMAGE_MARKS
    assert added.id in world.orders.marks


def test_updating_a_mark_changes_only_what_is_sent_and_audits_the_difference() -> None:
    world = World()
    order = world.stored()
    mark = _stored_mark(world, order.id, note="deep")
    untouched = _stored_mark(world, order.id, note="other")

    retyped = _update(world, order.id, mark.id, damage_type=DamageType.CRACK)
    renoted = _update(world, order.id, mark.id, note=" long ")

    assert retyped == replace(mark, damage_type=DamageType.CRACK)
    assert renoted == replace(mark, damage_type=DamageType.CRACK, note="long")
    assert world.orders.marks == {mark.id: renoted, untouched.id: untouched}
    assert world.orders.locked == [order.id, order.id]
    assert world.uow.commits == 2
    first, second = world.log.entries
    assert (first.user_id, first.action, first.entity_type, first.entity_id, first.order_id) == (
        world.advisor.id,
        AuditAction.UPDATE,
        "order_damage_mark",
        mark.id,
        order.id,
    )
    assert first.changes == {"damage_type": {"before": "dent", "after": "crack"}}
    assert second.changes == {"note": {"before": "deep", "after": "long"}}


def test_blank_text_clears_the_note_of_a_mark() -> None:
    world = World()
    order = world.stored()
    mark = _stored_mark(world, order.id, note="deep")

    cleared = _update(world, order.id, mark.id, note="")

    assert cleared == replace(mark, note=None)
    assert world.orders.marks[mark.id] == cleared
    [entry] = world.log.entries
    assert entry.changes == {"note": {"before": "deep", "after": None}}


def test_an_update_that_changes_nothing_records_nothing() -> None:
    world = World()
    order = world.stored()
    mark = _stored_mark(world, order.id, note="deep")

    for changes in ({}, {"damage_type": DamageType.DENT, "note": " deep "}):
        assert _update(world, order.id, mark.id, **changes) == mark

    assert world.orders.marks == {mark.id: mark}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_update_with_an_invalid_note_leaves_the_mark_as_it_was() -> None:
    world = World()
    order = world.stored()
    mark = _stored_mark(world, order.id, note="deep")

    with pytest.raises(InvalidDamageNoteError, match="Invalid damage mark note"):
        _update(world, order.id, mark.id, damage_type=DamageType.CRACK, note="n" * 201)

    assert world.orders.marks == {mark.id: mark}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_removing_a_mark_deletes_it_and_audits_what_it_was() -> None:
    world = World()
    order = world.stored()
    mark = _stored_mark(world, order.id, note="deep")
    kept = _stored_mark(world, order.id)

    _remove(world, order.id, mark.id)

    assert world.orders.marks == {kept.id: kept}
    assert world.orders.locked == [order.id]
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        world.advisor.id,
        AuditAction.DELETE,
        "order_damage_mark",
        mark.id,
        order.id,
    )
    assert entry.changes == {
        "view": {"before": "left", "after": None},
        "x": {"before": 0.25, "after": None},
        "y": {"before": 0.75, "after": None},
        "damage_type": {"before": "dent", "after": None},
        "note": {"before": "deep", "after": None},
    }


@pytest.mark.parametrize("status", [OrderStatus.DELIVERED, OrderStatus.CANCELLED])
def test_the_marks_of_a_closed_order_cannot_be_added_changed_nor_removed(status: OrderStatus) -> None:
    world = World()
    order = world.stored()
    mark = _stored_mark(world, order.id)
    world.with_status(order, status)

    for change in (
        lambda: _add(world, order.id),
        lambda: _update(world, order.id, mark.id, note="deep"),
        lambda: _remove(world, order.id, mark.id),
        # The state of the order is told before whether the mark exists.
        lambda: _remove(world, order.id, uuid4()),
    ):
        with pytest.raises(OrderClosedError, match="A cancelled or delivered order cannot be edited"):
            change()

    assert world.orders.marks == {mark.id: mark}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_the_marks_of_an_unknown_order_cannot_be_added_changed_nor_removed() -> None:
    world = World()
    mark = _stored_mark(world, world.stored().id)

    for change in (
        lambda: _add(world, uuid4()),
        lambda: _update(world, uuid4(), mark.id, note="deep"),
        lambda: _remove(world, uuid4(), mark.id),
    ):
        with pytest.raises(OrderNotFoundError, match="Order not found"):
            change()

    assert world.orders.marks == {mark.id: mark}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_unknown_mark_or_a_mark_of_another_order_is_not_found() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    mark = _stored_mark(world, order.id)

    for order_id, mark_id in ((order.id, uuid4()), (other.id, mark.id)):
        with pytest.raises(DamageMarkNotFoundError, match="Damage mark not found"):
            _update(world, order_id, mark_id, note="deep")
        with pytest.raises(DamageMarkNotFoundError, match="Damage mark not found"):
            _remove(world, order_id, mark_id)

    assert world.orders.marks == {mark.id: mark}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_order_is_read_with_its_marks_from_the_oldest_to_the_newest() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    first = _add(world, order.id, view=DamageView.TOP)
    _add(world, other.id)
    world.clock.advance(timedelta(seconds=1))
    second = _add(world, order.id, view=DamageView.FRONT)
    world.clock.advance(timedelta(seconds=-5))
    earliest = _add(world, order.id, view=DamageView.RIGHT)

    detail = GetOrder(world.orders, world.details)(order.id)

    assert detail.damage_marks == [earliest, first, second]
    assert detail.order == order


def test_an_order_without_marks_is_read_as_it_was_before_the_diagram_existed() -> None:
    world = World()
    antenna_free = world.stored(tower="3")

    detail = GetOrder(world.orders, world.details)(antenna_free.id)

    assert detail.damage_marks == []
    assert (detail.order, detail.customer, detail.vehicle, detail.advisor_name, detail.inventory) == (
        antenna_free,
        CustomerRecord.of(world.customer),
        VehicleRecord.of(world.vehicle),
        "Staff 1",
        [],
    )
    assert [step.change.to_status for step in detail.history] == [OrderStatus.RECEIVED]
