from collections.abc import Callable
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.orders.application.use_cases import (
    AddWorkItem,
    AddWorkItemCommand,
    ChangeWorkItemStatus,
    GetOrder,
    UpdateWorkItem,
    UpdateWorkItemCommand,
    WorkLine,
)
from app.modules.orders.domain.errors import (
    CancelReasonNotExpectedError,
    CancelReasonRequiredError,
    InvalidCancelReasonError,
    InvalidQuantityError,
    InvalidUnitPriceError,
    InvalidWorkDescriptionError,
    OrderClosedError,
    OrderNotFoundError,
    TooManyWorkItemsError,
    WorkItemClosedError,
    WorkItemNotFoundError,
    WorkStatusChangeNotAllowedError,
)
from app.modules.orders.domain.order import OrderStatus
from app.modules.orders.domain.parties import CustomerRecord, VehicleRecord
from app.modules.orders.domain.work import MAX_WORK_ITEMS, WorkItem, WorkKind, WorkStatus, WorkTotals
from app.modules.workers.application.use_cases import WorkerLookup
from app.modules.workers.domain.errors import WorkerInactiveError, WorkerNotFoundError
from app.shared.domain.errors import DomainError, InvalidValueError
from tests.unit.modules.fakes import audit_trail
from tests.unit.modules.orders.test_order_use_cases import World

PENDING, IN_PROGRESS, DONE, CANCELLED = WorkStatus


def _add(world: World, order_id: UUID, **overrides: object) -> WorkLine:
    values: dict[str, object] = {"kind": WorkKind.LABOR, "description": "Change the brake pads"}
    values |= {"unit_price_cents": 45_000} | overrides
    command = AddWorkItemCommand(**values)  # type: ignore[arg-type]  # test helper forwards known fields
    return AddWorkItem(
        world.uow, world.orders, WorkerLookup(world.workers), audit_trail(world.log, world.clock), world.clock
    )(world.advisor.id, order_id, command)


def _update(world: World, order_id: UUID, item_id: UUID, **changes: object) -> WorkLine:
    command = UpdateWorkItemCommand(**changes)  # type: ignore[arg-type]  # test helper forwards known fields
    return UpdateWorkItem(world.uow, world.orders, WorkerLookup(world.workers), audit_trail(world.log, world.clock))(
        world.advisor.id, order_id, item_id, command
    )


def _move(world: World, order_id: UUID, item_id: UUID, status: WorkStatus, reason: str | None = None) -> WorkLine:
    return ChangeWorkItemStatus(
        world.uow, world.orders, WorkerLookup(world.workers), audit_trail(world.log, world.clock)
    )(world.advisor.id, order_id, item_id, status, reason)


def _clean(world: World) -> None:
    world.log.entries.clear()
    world.orders.locked.clear()
    world.uow.commits = 0


def _stored_item(world: World, order_id: UUID, **overrides: object) -> WorkItem:
    """An item that already exists, with a clean audit log, commit count and list of locks."""
    item = _add(world, order_id, **overrides).item
    _clean(world)
    return item


def _in_status(world: World, order_id: UUID, status: WorkStatus) -> WorkItem:
    item = _add(world, order_id).item
    if status is not PENDING:
        item = _move(world, order_id, item.id, status, "No longer wanted" if status is CANCELLED else None).item
    _clean(world)
    return item


def _nothing_happened(world: World) -> bool:
    return (world.log.entries, world.uow.commits) == ([], 0)


def test_adding_work_stores_it_pending_with_its_audit_entry_in_one_commit() -> None:
    world = World()
    order = world.stored()
    worker = world.new_worker()

    line = _add(
        world,
        order.id,
        kind=WorkKind.PART,
        description="  Brake pads ",
        quantity=2,
        unit_price_cents=35_000,
        worker_id=worker.id,
    )

    assert line == WorkLine(
        item=WorkItem(
            id=line.item.id,
            order_id=order.id,
            kind=WorkKind.PART,
            description="Brake pads",
            quantity=2,
            unit_price_cents=35_000,
            status=PENDING,
            worker_id=worker.id,
            position=1,
            cancel_reason=None,
            created_at=world.clock.now,
        ),
        worker_name="Worker 1",
    )
    assert line.item.id.version == 4
    assert world.orders.work == {line.item.id: line.item}
    assert world.orders.locked == [order.id]
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        world.advisor.id,
        AuditAction.CREATE,
        "order_work_item",
        line.item.id,
        order.id,
    )
    assert entry.changes == {
        "kind": {"before": None, "after": "part"},
        "description": {"before": None, "after": "Brake pads"},
        "quantity": {"before": None, "after": 2},
        "unit_price_cents": {"before": None, "after": 35_000},
        "status": {"before": None, "after": "pending"},
        "worker_id": {"before": None, "after": str(worker.id)},
        "position": {"before": None, "after": 1},
    }


def test_work_needs_no_worker_takes_one_as_quantity_and_the_next_position_of_its_order() -> None:
    world = World()
    order, other = world.stored(), world.stored()

    first = _add(world, order.id)
    _add(world, other.id)
    second = _add(world, order.id, unit_price_cents=0)
    _move(world, order.id, first.item.id, CANCELLED, "No longer wanted")
    third = _add(world, order.id)

    assert (first.item.quantity, first.item.worker_id, first.worker_name) == (1, None, None)
    # A cancelled item keeps its place: positions are never reused.
    assert [line.item.position for line in (first, second, third)] == [1, 2, 3]
    assert [item.position for item in world.orders.work_items(other.id)] == [1]


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"description": "   "}, InvalidWorkDescriptionError),
        ({"description": "d" * 301}, InvalidWorkDescriptionError),
        ({"description": "line\nbreak"}, InvalidWorkDescriptionError),
        ({"quantity": 0}, InvalidQuantityError),
        ({"quantity": 10_000}, InvalidQuantityError),
        ({"unit_price_cents": -1}, InvalidUnitPriceError),
        ({"unit_price_cents": 100_000_000}, InvalidUnitPriceError),
        ({"unit_price_cents": 10.5}, InvalidUnitPriceError),
    ],
)
def test_work_with_an_invalid_field_is_not_stored(overrides: dict[str, object], error: type[InvalidValueError]) -> None:
    world = World()
    order = world.stored()

    with pytest.raises(error):
        _add(world, order.id, **overrides)

    assert world.orders.work == {}
    assert _nothing_happened(world)


def test_work_is_assigned_only_to_a_worker_that_exists_and_is_active() -> None:
    world = World()
    order = world.stored()
    inactive = world.new_worker("Worker 2", is_active=False)

    with pytest.raises(WorkerNotFoundError, match="Worker not found"):
        _add(world, order.id, worker_id=uuid4())
    with pytest.raises(WorkerInactiveError, match="That worker is inactive"):
        _add(world, order.id, worker_id=inactive.id)

    assert world.orders.work == {}
    assert _nothing_happened(world)


def test_an_order_holds_at_most_the_allowed_work_items_and_those_of_other_orders_do_not_count() -> None:
    world = World()
    full, other = world.stored(), world.stored()
    for _ in range(MAX_WORK_ITEMS - 1):
        _add(world, full.id)
    _add(world, other.id)
    last = _stored_item(world, full.id)
    # Cancelling makes no room: the item is still part of the order.
    _move(world, full.id, last.id, CANCELLED, "No longer wanted")
    _clean(world)

    with pytest.raises(TooManyWorkItemsError, match="This order already has the most work items allowed"):
        _add(world, full.id)
    another = _add(world, other.id)

    assert len(world.orders.work_items(full.id)) == MAX_WORK_ITEMS
    assert last.position == MAX_WORK_ITEMS
    assert another.item.position == 2
    assert world.orders.locked == [full.id, other.id]
    assert [entry.entity_id for entry in world.log.entries] == [another.item.id]
    assert world.uow.commits == 1


def test_updating_work_changes_only_what_is_sent_and_audits_the_difference() -> None:
    world = World()
    order = world.stored()
    item = _stored_item(world, order.id)
    untouched = _stored_item(world, order.id, description="Oil change")

    repriced = _update(world, order.id, item.id, unit_price_cents=50_000, quantity=2)
    renamed = _update(world, order.id, item.id, description=" New pads ", kind=WorkKind.PART)

    assert repriced.item == replace(item, unit_price_cents=50_000, quantity=2)
    assert renamed.item == replace(repriced.item, description="New pads", kind=WorkKind.PART)
    assert world.orders.work == {item.id: renamed.item, untouched.id: untouched}
    assert world.orders.locked == [order.id, order.id]
    assert world.uow.commits == 2
    first, second = world.log.entries
    assert (first.user_id, first.action, first.entity_type, first.entity_id, first.order_id) == (
        world.advisor.id,
        AuditAction.UPDATE,
        "order_work_item",
        item.id,
        order.id,
    )
    assert first.changes == {
        "unit_price_cents": {"before": 45_000, "after": 50_000},
        "quantity": {"before": 1, "after": 2},
    }
    assert second.changes == {
        "description": {"before": "Change the brake pads", "after": "New pads"},
        "kind": {"before": "labor", "after": "part"},
    }


def test_a_price_of_zero_is_a_change_and_not_a_missing_field() -> None:
    world = World()
    order = world.stored()
    item = _stored_item(world, order.id)

    free = _update(world, order.id, item.id, unit_price_cents=0)

    assert free.item == replace(item, unit_price_cents=0)
    assert world.log.entries[0].changes == {"unit_price_cents": {"before": 45_000, "after": 0}}


def test_a_change_of_worker_alone_is_audited_as_an_assignment() -> None:
    world = World()
    order = world.stored()
    first, second = world.new_worker("Worker 1"), world.new_worker("Worker 2")
    item = _stored_item(world, order.id)

    assigned = _update(world, order.id, item.id, worker_id=first.id)
    reassigned = _update(world, order.id, item.id, worker_id=second.id)
    released = _update(world, order.id, item.id, worker_id=None)

    assert assigned == WorkLine(replace(item, worker_id=first.id), "Worker 1")
    assert reassigned == WorkLine(replace(item, worker_id=second.id), "Worker 2")
    assert released == WorkLine(item, None)
    assert world.orders.work == {item.id: item}
    assert world.uow.commits == 3
    assert [(entry.action, entry.entity_type, entry.entity_id, entry.order_id) for entry in world.log.entries] == [
        (AuditAction.ASSIGN, "order_work_item", item.id, order.id)
    ] * 3
    assert [entry.changes for entry in world.log.entries] == [
        {"worker_id": {"before": None, "after": str(first.id)}},
        {"worker_id": {"before": str(first.id), "after": str(second.id)}},
        {"worker_id": {"before": str(second.id), "after": None}},
    ]


def test_a_change_of_worker_with_other_fields_is_one_update_that_includes_the_worker() -> None:
    world = World()
    order = world.stored()
    worker = world.new_worker()
    item = _stored_item(world, order.id)

    line = _update(world, order.id, item.id, worker_id=worker.id, quantity=3)

    assert line == WorkLine(replace(item, worker_id=worker.id, quantity=3), "Worker 1")
    [entry] = world.log.entries
    assert entry.action is AuditAction.UPDATE
    assert entry.changes == {
        "worker_id": {"before": None, "after": str(worker.id)},
        "quantity": {"before": 1, "after": 3},
    }


def test_an_update_that_does_not_name_the_worker_keeps_it() -> None:
    world = World()
    order = world.stored()
    worker = world.new_worker()
    item = _stored_item(world, order.id, worker_id=worker.id)

    line = _update(world, order.id, item.id, quantity=2)

    assert line == WorkLine(replace(item, quantity=2), "Worker 1")
    assert world.log.entries[0].changes == {"quantity": {"before": 1, "after": 2}}


def test_work_is_reassigned_only_to_a_worker_that_exists_and_is_active() -> None:
    world = World()
    order = world.stored()
    inactive = world.new_worker("Worker 2", is_active=False)
    item = _stored_item(world, order.id)

    with pytest.raises(WorkerNotFoundError, match="Worker not found"):
        _update(world, order.id, item.id, worker_id=uuid4(), quantity=5)
    with pytest.raises(WorkerInactiveError, match="That worker is inactive"):
        _update(world, order.id, item.id, worker_id=inactive.id)

    assert world.orders.work == {item.id: item}
    assert _nothing_happened(world)


def test_a_worker_deactivated_after_being_assigned_stays_on_the_item() -> None:
    world = World()
    order = world.stored()
    worker = world.new_worker()
    item = _stored_item(world, order.id, worker_id=worker.id)
    world.workers.update(replace(worker, is_active=False))

    same = _update(world, order.id, item.id, worker_id=worker.id)
    edited = _update(world, order.id, item.id, worker_id=worker.id, quantity=2)
    moved = _move(world, order.id, item.id, DONE)

    assert same == WorkLine(item, "Worker 1")
    assert edited == WorkLine(replace(item, quantity=2), "Worker 1")
    assert moved == WorkLine(replace(item, quantity=2, status=DONE), "Worker 1")
    assert [entry.action for entry in world.log.entries] == [AuditAction.UPDATE, AuditAction.STATUS_CHANGE]


def test_an_update_that_changes_nothing_records_nothing() -> None:
    world = World()
    order = world.stored()
    worker = world.new_worker()
    item = _stored_item(world, order.id, worker_id=worker.id)
    same: list[dict[str, object]] = [
        {},
        {"kind": WorkKind.LABOR, "description": " Change the brake pads ", "quantity": 1, "unit_price_cents": 45_000},
        {"worker_id": worker.id},
    ]

    for changes in same:
        assert _update(world, order.id, item.id, **changes) == WorkLine(item, "Worker 1")

    assert world.orders.work == {item.id: item}
    assert _nothing_happened(world)


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"description": "  "}, InvalidWorkDescriptionError),
        ({"description": "d" * 301}, InvalidWorkDescriptionError),
        ({"quantity": 0}, InvalidQuantityError),
        ({"unit_price_cents": -1}, InvalidUnitPriceError),
    ],
)
def test_an_update_with_an_invalid_field_leaves_the_item_as_it_was(
    changes: dict[str, object], error: type[InvalidValueError]
) -> None:
    world = World()
    order = world.stored()
    item = _stored_item(world, order.id)

    with pytest.raises(error):
        _update(world, order.id, item.id, kind=WorkKind.PART, **changes)

    assert world.orders.work == {item.id: item}
    assert _nothing_happened(world)


@pytest.mark.parametrize("status", [DONE, CANCELLED])
def test_a_finished_or_cancelled_item_cannot_be_edited(status: WorkStatus) -> None:
    world = World()
    order = world.stored()
    worker = world.new_worker()
    item = _in_status(world, order.id, status)

    for changes in ({"quantity": 2}, {"worker_id": worker.id}, {"worker_id": uuid4()}, {}):
        with pytest.raises(WorkItemClosedError, match="A finished or cancelled work item cannot be edited"):
            _update(world, order.id, item.id, **changes)

    assert world.orders.work == {item.id: item}
    assert _nothing_happened(world)


@pytest.mark.parametrize(
    ("start", "end"), [(PENDING, IN_PROGRESS), (PENDING, DONE), (IN_PROGRESS, DONE), (DONE, IN_PROGRESS)]
)
def test_a_status_move_is_stored_and_audited_as_a_status_change(start: WorkStatus, end: WorkStatus) -> None:
    world = World()
    order = world.stored()
    item = _in_status(world, order.id, start)

    line = _move(world, order.id, item.id, end)

    assert line == WorkLine(replace(item, status=end), None)
    assert world.orders.work == {item.id: line.item}
    assert world.orders.locked == [order.id]
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        world.advisor.id,
        AuditAction.STATUS_CHANGE,
        "order_work_item",
        item.id,
        order.id,
    )
    assert entry.changes == {"status": {"before": start.value, "after": end.value}}


@pytest.mark.parametrize("start", [PENDING, IN_PROGRESS, DONE])
def test_cancelling_stores_the_reason_and_audits_a_cancellation(start: WorkStatus) -> None:
    world = World()
    order = world.stored()
    item = _in_status(world, order.id, start)

    line = _move(world, order.id, item.id, CANCELLED, "  No longer wanted ")

    assert line.item == replace(item, status=CANCELLED, cancel_reason="No longer wanted")
    assert world.orders.work == {item.id: line.item}
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        AuditAction.CANCEL,
        "order_work_item",
        item.id,
        order.id,
    )
    assert entry.changes == {
        "status": {"before": start.value, "after": "cancelled"},
        "cancel_reason": {"before": None, "after": "No longer wanted"},
    }


@pytest.mark.parametrize(
    ("start", "end", "reason", "error", "message"),
    [
        (PENDING, PENDING, None, WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (IN_PROGRESS, PENDING, None, WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (IN_PROGRESS, IN_PROGRESS, None, WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (DONE, PENDING, None, WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (DONE, DONE, None, WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (CANCELLED, PENDING, None, WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (CANCELLED, IN_PROGRESS, None, WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (CANCELLED, DONE, None, WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (CANCELLED, CANCELLED, "Again", WorkStatusChangeNotAllowedError, "That status change is not allowed"),
        (PENDING, CANCELLED, None, CancelReasonRequiredError, "A reason is needed to cancel"),
        (IN_PROGRESS, CANCELLED, None, CancelReasonRequiredError, "A reason is needed to cancel"),
        (DONE, CANCELLED, None, CancelReasonRequiredError, "A reason is needed to cancel"),
        (PENDING, CANCELLED, "r" * 301, InvalidCancelReasonError, "Invalid cancel reason"),
        (PENDING, IN_PROGRESS, "No longer wanted", CancelReasonNotExpectedError, "A reason is only for cancelling"),
        (PENDING, DONE, "No longer wanted", CancelReasonNotExpectedError, "A reason is only for cancelling"),
        (IN_PROGRESS, DONE, "No longer wanted", CancelReasonNotExpectedError, "A reason is only for cancelling"),
    ],
)
def test_a_refused_status_move_leaves_the_item_as_it_was(
    start: WorkStatus, end: WorkStatus, reason: str | None, error: type[DomainError], message: str
) -> None:
    world = World()
    order = world.stored()
    item = _in_status(world, order.id, start)

    with pytest.raises(error, match=message):
        _move(world, order.id, item.id, end, reason)

    assert world.orders.work == {item.id: item}
    assert _nothing_happened(world)


@pytest.mark.parametrize("status", [OrderStatus.DELIVERED, OrderStatus.CANCELLED])
def test_the_work_of_a_closed_order_cannot_be_added_changed_nor_moved(status: OrderStatus) -> None:
    world = World()
    order = world.stored()
    item = _stored_item(world, order.id)
    world.with_status(order, status)

    changes: list[Callable[[], WorkLine]] = [
        lambda: _add(world, order.id),
        lambda: _update(world, order.id, item.id, quantity=2),
        lambda: _move(world, order.id, item.id, DONE),
        # The state of the order is told before whether the item exists.
        lambda: _move(world, order.id, uuid4(), DONE),
        lambda: _update(world, order.id, uuid4(), quantity=2),
    ]
    for change in changes:
        with pytest.raises(OrderClosedError, match="A cancelled or delivered order cannot be edited"):
            change()

    assert world.orders.work == {item.id: item}
    assert _nothing_happened(world)


def test_the_work_of_an_unknown_order_cannot_be_added_changed_nor_moved() -> None:
    world = World()
    item = _stored_item(world, world.stored().id)

    changes: list[Callable[[], WorkLine]] = [
        lambda: _add(world, uuid4()),
        lambda: _update(world, uuid4(), item.id, quantity=2),
        lambda: _move(world, uuid4(), item.id, DONE),
    ]
    for change in changes:
        with pytest.raises(OrderNotFoundError, match="Order not found"):
            change()

    assert world.orders.work == {item.id: item}
    assert _nothing_happened(world)


def test_an_unknown_item_or_an_item_of_another_order_is_not_found() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    item = _stored_item(world, order.id)

    for order_id, item_id in ((order.id, uuid4()), (other.id, item.id)):
        with pytest.raises(WorkItemNotFoundError, match="Work item not found"):
            _update(world, order_id, item_id, quantity=2)
        with pytest.raises(WorkItemNotFoundError, match="Work item not found"):
            _move(world, order_id, item_id, DONE)

    assert world.orders.work == {item.id: item}
    assert _nothing_happened(world)


def test_an_order_is_read_with_its_work_by_position_and_its_totals() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    worker = world.new_worker()
    labor = _add(world, order.id, unit_price_cents=45_000, worker_id=worker.id)
    _add(world, other.id, unit_price_cents=1)
    parts = _add(world, order.id, kind=WorkKind.PART, quantity=2, unit_price_cents=35_000)
    outside = _add(world, order.id, kind=WorkKind.OUTSOURCED, unit_price_cents=80_000)
    dropped = _add(world, order.id, kind=WorkKind.PART, unit_price_cents=99_999)
    cancelled = _move(world, order.id, dropped.item.id, CANCELLED, "No longer wanted")

    detail = GetOrder(world.orders, world.details)(order.id)

    assert detail.work_items == [labor, parts, outside, cancelled]
    assert [line.worker_name for line in detail.work_items] == ["Worker 1", None, None, None]
    assert detail.totals == WorkTotals(parts_cents=70_000, labor_cents=45_000, outsourced_cents=80_000)
    assert detail.totals.total_cents == 195_000


def test_an_order_without_work_is_read_as_it_was_before_work_items_existed() -> None:
    world = World()
    order = world.stored(tower="3")

    detail = GetOrder(world.orders, world.details)(order.id)

    assert detail.work_items == []
    assert detail.totals == WorkTotals(parts_cents=0, labor_cents=0, outsourced_cents=0)
    assert (detail.order, detail.customer, detail.vehicle, detail.advisor_name) == (
        order,
        CustomerRecord.of(world.customer),
        VehicleRecord.of(world.vehicle),
        "Staff 1",
    )
    assert (detail.inventory, detail.damage_marks) == ([], [])
    assert [step.change.to_status for step in detail.history] == [OrderStatus.RECEIVED]
