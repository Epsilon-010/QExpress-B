from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.orders.application.use_cases import (
    AddPayment,
    AddPaymentCommand,
    CancelNotification,
    CancelPayment,
    ChangeOrderStatus,
    GetOrder,
    NotificationLine,
    OrderDetail,
    PaymentLine,
    RecordNotification,
    RecordNotificationCommand,
)
from app.modules.orders.domain.errors import (
    CancelReasonRequiredError,
    InvalidCancelReasonError,
    InvalidPaymentAmountError,
    InvalidStatusNoteError,
    NoticeBeforeFinishedError,
    NoticeOutsideStayError,
    NotificationAlreadyCancelledError,
    NotificationNotFoundError,
    OrderCancelledError,
    OrderNotFoundError,
    OrderStatusChangeNotAllowedError,
    PaymentAboveDebtError,
    PaymentAlreadyCancelledError,
    PaymentInFutureError,
    PaymentNotFoundError,
    PaymentRequestReusedError,
    TooManyNotificationsError,
    TooManyPaymentsError,
)
from app.modules.orders.domain.notification import (
    MAX_NOTIFICATIONS,
    NotificationChannel,
    OrderNotification,
    StorageCharge,
)
from app.modules.orders.domain.order import OrderStatus, ServiceOrder, StatusChange
from app.modules.orders.domain.parties import OrderParties
from app.modules.orders.domain.payment import MAX_PAYMENTS, Balance, Payment, PaymentMethod
from app.modules.orders.domain.work import WorkItem, WorkKind, WorkStatus
from app.shared.domain.errors import DomainError
from app.shared.domain.phone import InvalidPhoneError
from tests.unit.modules.fakes import audit_trail
from tests.unit.modules.orders.test_order_use_cases import World

RECEIVED, DIAGNOSING, AWAITING, IN_PROGRESS, FINISHED, NOTIFIED, DELIVERED, CANCELLED = OrderStatus
DAY = timedelta(days=1)
WHY = "The customer took the car"


def _move(world: World, order_id: UUID, status: OrderStatus, note: str | None = None) -> OrderDetail:
    return ChangeOrderStatus(world.uow, world.orders, world.details, audit_trail(world.log, world.clock), world.clock)(
        world.advisor.id, order_id, status, note
    )


def _notify(world: World, order_id: UUID, actor_id: UUID | None = None, **fields: object) -> OrderDetail:
    values: dict[str, object] = {"channel": NotificationChannel.CALL} | fields
    command = RecordNotificationCommand(**values)  # type: ignore[arg-type]  # test helper forwards known fields
    return RecordNotification(
        world.uow,
        world.orders,
        CustomerLookup(world.customers),
        world.details,
        audit_trail(world.log, world.clock),
        world.clock,
    )(actor_id or world.advisor.id, order_id, command)


def _work(world: World, order_id: UUID, cents: int, kind: WorkKind = WorkKind.LABOR, *, dropped: bool = False) -> None:
    """A work item that is over: done, or cancelled when it was dropped."""
    item = WorkItem(
        id=uuid4(),
        order_id=order_id,
        kind=kind,
        description="Brakes",
        quantity=1,
        unit_price_cents=cents,
        status=WorkStatus.CANCELLED if dropped else WorkStatus.DONE,
        worker_id=None,
        position=world.orders.count_work_items(order_id) + 1,
        cancel_reason="No longer wanted" if dropped else None,
        created_at=world.clock.now,
    )
    world.orders.add_work_item(item)


def _pay(world: World, order_id: UUID, amount_cents: int = 50_000, **fields: object) -> OrderDetail:
    values: dict[str, object] = {"method": PaymentMethod.CASH, "amount_cents": amount_cents} | fields
    command = AddPaymentCommand(**values)  # type: ignore[arg-type]  # test helper forwards known fields
    return AddPayment(world.uow, world.orders, world.details, audit_trail(world.log, world.clock), world.clock)(
        world.advisor.id, order_id, command
    )


def _cancel(world: World, order_id: UUID, payment_id: UUID, reason: str = "Typed twice") -> OrderDetail:
    return CancelPayment(world.uow, world.orders, world.details, audit_trail(world.log, world.clock), world.clock)(
        world.advisor.id, order_id, payment_id, reason
    )


def _clean(world: World) -> None:
    world.log.entries.clear()
    world.orders.locked.clear()
    world.uow.commits = 0


def _in_status(world: World, status: OrderStatus, **overrides: object) -> ServiceOrder:
    """An order that got to that status the way the system takes it there, with a clean audit log."""
    order = world.stored(**overrides)
    if status is NOTIFIED:
        _move(world, order.id, FINISHED)
        _notify(world, order.id)
    elif status is DELIVERED:
        _move(world, order.id, FINISHED)
        _move(world, order.id, DELIVERED)
    elif status is not RECEIVED:
        _move(world, order.id, status, WHY if status is CANCELLED else None)
    _clean(world)
    return world.orders.rows[order.id]


def _nothing_happened(world: World) -> bool:
    return (world.log.entries, world.uow.commits) == ([], 0)


def _summary(world: World) -> list[tuple[UUID, AuditAction, str, UUID, UUID | None]]:
    return [
        (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) for entry in world.log.entries
    ]


def test_moving_an_order_stores_the_status_a_step_of_the_timeline_and_its_audit_entry_in_one_commit() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    first_step = world.orders.history[0]
    world.clock.advance(timedelta(hours=2))

    detail = _move(world, order.id, DIAGNOSING, "  Waiting for the lift ")

    moved = replace(order, status=DIAGNOSING)
    assert detail.order == moved
    assert world.orders.rows == {order.id: moved, other.id: other}
    [step] = world.orders.history[2:]
    assert step == StatusChange(
        id=step.id,
        order_id=order.id,
        from_status=RECEIVED,
        to_status=DIAGNOSING,
        changed_by=world.advisor.id,
        changed_at=world.clock.now,
        note="Waiting for the lift",
    )
    assert step.id.version == 4
    assert [(line.change, line.changed_by_name) for line in detail.history] == [
        (first_step, "Staff 1"),
        (step, "Staff 1"),
    ]
    assert world.orders.locked == [order.id]
    assert world.uow.commits == 1
    assert _summary(world) == [(world.advisor.id, AuditAction.STATUS_CHANGE, "service_order", order.id, order.id)]
    assert world.log.entries[0].changes == {
        "status": {"before": "received", "after": "diagnosing"},
        "note": {"before": None, "after": "Waiting for the lift"},
    }


def test_an_order_goes_back_and_forth_in_the_workshop_and_a_move_without_note_audits_only_the_status() -> None:
    world = World()
    order = world.stored()

    for status in (FINISHED, RECEIVED, IN_PROGRESS, AWAITING):
        _move(world, order.id, status)

    assert world.orders.rows[order.id] == replace(order, status=AWAITING)
    assert [(step.from_status, step.to_status, step.note) for step in world.orders.history[1:]] == [
        (RECEIVED, FINISHED, None),
        (FINISHED, RECEIVED, None),
        (RECEIVED, IN_PROGRESS, None),
        (IN_PROGRESS, AWAITING, None),
    ]
    assert [entry.changes for entry in world.log.entries] == [
        {"status": {"before": "received", "after": "finished"}},
        {"status": {"before": "finished", "after": "received"}},
        {"status": {"before": "received", "after": "in_progress"}},
        {"status": {"before": "in_progress", "after": "awaiting_approval"}},
    ]
    assert {entry.action for entry in world.log.entries} == {AuditAction.STATUS_CHANGE}


@pytest.mark.parametrize("start", [FINISHED, NOTIFIED])
def test_delivering_dates_the_delivery_with_the_clock(start: OrderStatus) -> None:
    world = World()
    order = _in_status(world, start)
    world.clock.advance(timedelta(hours=5))

    detail = _move(world, order.id, DELIVERED)

    kept = OrderParties.of(world.customer, world.vehicle)
    assert detail.order == replace(order, status=DELIVERED, delivered_at=world.clock.now, closed_with=kept)
    assert world.orders.rows[order.id] == detail.order
    assert world.orders.history[-1].changed_at == world.clock.now
    assert _summary(world) == [(world.advisor.id, AuditAction.STATUS_CHANGE, "service_order", order.id, order.id)]
    assert world.log.entries[0].changes == {
        "status": {"before": start.value, "after": "delivered"},
        "delivered_at": {"before": None, "after": world.clock.now.isoformat()},
    }


@pytest.mark.parametrize("start", [RECEIVED, DIAGNOSING, AWAITING, IN_PROGRESS, FINISHED, NOTIFIED])
def test_cancelling_keeps_the_reason_in_the_timeline_and_is_audited_as_a_cancellation(start: OrderStatus) -> None:
    world = World()
    order = _in_status(world, start)

    detail = _move(world, order.id, CANCELLED, f"  {WHY} ")

    kept = OrderParties.of(world.customer, world.vehicle)
    assert detail.order == replace(order, status=CANCELLED, closed_with=kept)
    assert detail.order.delivered_at is None
    last = world.orders.history[-1]
    assert (last.from_status, last.to_status, last.note) == (start, CANCELLED, WHY)
    assert _summary(world) == [(world.advisor.id, AuditAction.CANCEL, "service_order", order.id, order.id)]
    assert world.log.entries[0].changes == {
        "status": {"before": start.value, "after": "cancelled"},
        "note": {"before": None, "after": WHY},
    }


REFUSED: list[tuple[OrderStatus, OrderStatus, str | None, type[DomainError]]] = [
    (RECEIVED, RECEIVED, None, OrderStatusChangeNotAllowedError),
    (FINISHED, NOTIFIED, None, OrderStatusChangeNotAllowedError),
    (IN_PROGRESS, DELIVERED, None, OrderStatusChangeNotAllowedError),
    (NOTIFIED, IN_PROGRESS, None, OrderStatusChangeNotAllowedError),
    # A closed order answers like any other move that is not allowed, not like an edit.
    (DELIVERED, IN_PROGRESS, None, OrderStatusChangeNotAllowedError),
    (DELIVERED, CANCELLED, WHY, OrderStatusChangeNotAllowedError),
    (CANCELLED, RECEIVED, None, OrderStatusChangeNotAllowedError),
    (CANCELLED, CANCELLED, WHY, OrderStatusChangeNotAllowedError),
    # Whether the move is allowed is told before anything about the note.
    (DELIVERED, CANCELLED, None, OrderStatusChangeNotAllowedError),
    (DELIVERED, CANCELLED, "   ", OrderStatusChangeNotAllowedError),
    (IN_PROGRESS, CANCELLED, None, CancelReasonRequiredError),
    (IN_PROGRESS, CANCELLED, "   ", InvalidStatusNoteError),
    (IN_PROGRESS, FINISHED, "n" * 301, InvalidStatusNoteError),
]


@pytest.mark.parametrize(("start", "end", "note", "error"), REFUSED)
def test_a_refused_move_leaves_the_order_and_its_timeline_as_they_were(
    start: OrderStatus, end: OrderStatus, note: str | None, error: type[DomainError]
) -> None:
    world = World()
    order = _in_status(world, start)
    steps = len(world.orders.history)

    with pytest.raises(error):
        _move(world, order.id, end, note)

    assert world.orders.rows[order.id] == order
    assert len(world.orders.history) == steps
    assert world.orders.locked == [order.id]
    assert _nothing_happened(world)


def test_an_unknown_order_has_no_status_notices_or_payments() -> None:
    world = World()
    order = world.stored()
    payment = _pay(world, order.id).payments[0].payment
    _clean(world)

    calls: list[Callable[[], OrderDetail]] = [
        lambda: _move(world, uuid4(), DIAGNOSING),
        lambda: _notify(world, uuid4()),
        lambda: _pay(world, uuid4()),
        lambda: _cancel(world, uuid4(), payment.id),
    ]
    for call in calls:
        with pytest.raises(OrderNotFoundError, match="Order not found"):
            call()

    assert _nothing_happened(world)
    assert (len(world.orders.history), world.orders.notices, list(world.orders.paid)) == (1, {}, [payment.id])


def test_notifying_a_finished_order_stores_the_notice_and_moves_the_order_to_notified() -> None:
    world = World()
    caller = world.user("Staff 2")
    order = _in_status(world, FINISHED, notify_phone="555 000 1111")
    world.clock.advance(timedelta(hours=1))
    steps = len(world.orders.history)

    detail = _notify(world, order.id, caller.id, channel=NotificationChannel.MESSAGE)

    [line] = detail.notifications
    assert line == NotificationLine(
        notification=OrderNotification(
            id=line.notification.id,
            order_id=order.id,
            channel=NotificationChannel.MESSAGE,
            phone="555 000 1111",
            notified_at=world.clock.now,
            notified_by=caller.id,
            created_at=world.clock.now,
        ),
        notified_by_name="Staff 2",
    )
    assert line.notification.id.version == 4
    assert world.orders.notices == {line.notification.id: line.notification}
    assert detail.order == replace(order, status=NOTIFIED)
    assert world.orders.rows[order.id] == detail.order
    [step] = world.orders.history[steps:]
    assert (step.order_id, step.from_status, step.to_status) == (order.id, FINISHED, NOTIFIED)
    assert (step.changed_by, step.changed_at, step.note) == (caller.id, world.clock.now, None)
    assert detail.history[-1].changed_by_name == "Staff 2"
    assert world.orders.locked == [order.id]
    assert world.uow.commits == 1
    assert _summary(world) == [
        (caller.id, AuditAction.CREATE, "order_notification", line.notification.id, order.id),
        (caller.id, AuditAction.STATUS_CHANGE, "service_order", order.id, order.id),
    ]
    assert [entry.changes for entry in world.log.entries] == [
        {
            "channel": {"before": None, "after": "message"},
            "phone": {"before": None, "after": "555 000 1111"},
            "notified_at": {"before": None, "after": world.clock.now.isoformat()},
            "notified_by": {"before": None, "after": str(caller.id)},
        },
        {"status": {"before": "finished", "after": "notified"}},
    ]


def test_a_notified_order_takes_more_notices_without_another_step_of_the_timeline() -> None:
    world = World()
    order = _in_status(world, NOTIFIED)
    steps = len(world.orders.history)
    first, between = world.clock.now, world.clock.now + timedelta(minutes=30)
    world.clock.advance(DAY)

    _notify(world, order.id, channel=NotificationChannel.MESSAGE)
    detail = _notify(world, order.id, notified_at=between, phone=" 555 222 3333 ")

    # Oldest first by the date of the notice, whenever it was written down.
    assert [(line.notification.notified_at, line.notification.phone) for line in detail.notifications] == [
        (first, "5551234567"),
        (between, "555 222 3333"),
        (world.clock.now, "5551234567"),
    ]
    assert detail.order == order
    assert len(world.orders.history) == steps
    assert [entry.entity_type for entry in world.log.entries] == ["order_notification", "order_notification"]
    assert world.uow.commits == 2


def test_a_notice_goes_to_the_phone_given_then_to_the_one_of_the_order_then_to_the_customer() -> None:
    world = World()
    with_phone = _in_status(world, FINISHED, notify_phone="555 000 1111")
    without_phone = _in_status(world, FINISHED)

    given = _notify(world, with_phone.id, phone="555 999 8888").notifications[-1].notification
    of_the_order = _notify(world, with_phone.id).notifications[-1].notification
    of_the_customer = _notify(world, without_phone.id).notifications[-1].notification

    assert (given.phone, of_the_order.phone, of_the_customer.phone) == ("555 999 8888", "555 000 1111", "5551234567")
    with pytest.raises(InvalidPhoneError, match="Invalid phone"):
        _notify(world, with_phone.id, phone="12")
    assert len(world.orders.notices) == 3


@pytest.mark.parametrize("status", [RECEIVED, DIAGNOSING, AWAITING, IN_PROGRESS, DELIVERED, CANCELLED])
def test_an_order_that_is_not_finished_or_notified_takes_no_notice(status: OrderStatus) -> None:
    world = World()
    order = _in_status(world, status)
    steps = len(world.orders.history)

    with pytest.raises(NoticeBeforeFinishedError, match="The customer is notified once the work is finished"):
        _notify(world, order.id)

    assert world.orders.notices == {}
    assert (world.orders.rows[order.id], len(world.orders.history)) == (order, steps)
    assert world.orders.locked == [order.id]
    assert _nothing_happened(world)


def test_a_notice_dated_outside_the_stay_of_the_vehicle_is_not_stored() -> None:
    world = World()
    order = _in_status(world, FINISHED)
    world.clock.advance(DAY)

    for outside in (order.received_at - timedelta(seconds=1), world.clock.now + timedelta(seconds=1)):
        with pytest.raises(NoticeOutsideStayError, match="The notice date is outside the stay of the vehicle"):
            _notify(world, order.id, notified_at=outside)
    assert world.orders.notices == {}
    assert world.orders.rows[order.id].status is FINISHED
    assert _nothing_happened(world)

    edges = [_notify(world, order.id, notified_at=moment) for moment in (order.received_at, world.clock.now)]
    assert len(edges[-1].notifications) == 2


def test_an_order_holds_at_most_the_allowed_notices_and_those_of_other_orders_do_not_count() -> None:
    world = World()
    full, other = _in_status(world, FINISHED), _in_status(world, FINISHED)
    for _ in range(MAX_NOTIFICATIONS):
        _notify(world, full.id)
    _clean(world)

    with pytest.raises(TooManyNotificationsError, match="This order already has the most notices allowed"):
        _notify(world, full.id)
    elsewhere = _notify(world, other.id)

    assert world.orders.count_notifications(full.id) == MAX_NOTIFICATIONS
    assert len(elsewhere.notifications) == 1
    assert world.orders.locked == [full.id, other.id]
    assert world.uow.commits == 1


def _withdraw(world: World, order_id: UUID, notice_id: UUID, reason: str = "Wrong customer") -> OrderDetail:
    audit = audit_trail(world.log, world.clock)
    return CancelNotification(world.uow, world.orders, world.details, audit, world.clock)(
        world.advisor.id, order_id, notice_id, reason
    )


def test_cancelling_the_last_notice_that_stands_takes_a_notified_order_back_to_finished() -> None:
    world = World()
    order = _in_status(world, NOTIFIED)
    [first] = world.orders.notices.values()
    world.clock.advance(DAY)
    second = _notify(world, order.id).notifications[-1].notification
    _clean(world)

    one_left = _withdraw(world, order.id, first.id)
    none_left = _withdraw(world, order.id, second.id, "  Wrong phone ")

    assert one_left.order == order
    assert one_left.storage.free_until == second.notified_at + 3 * DAY
    assert none_left.order == replace(order, status=FINISHED)
    assert none_left.storage == StorageCharge(free_until=None, days_charged=0, fee_cents=0)
    assert world.orders.notices[second.id] == replace(second, cancelled_at=world.clock.now, cancel_reason="Wrong phone")
    assert (world.orders.history[-1].from_status, world.orders.history[-1].to_status) == (NOTIFIED, FINISHED)
    assert world.orders.locked == [order.id, order.id]
    assert world.uow.commits == 2
    assert [(entry.action, entry.entity_id) for entry in world.log.entries] == [
        (AuditAction.CANCEL, first.id),
        (AuditAction.CANCEL, second.id),
        (AuditAction.STATUS_CHANGE, order.id),
    ]
    _clean(world)
    with pytest.raises(NotificationAlreadyCancelledError, match="That notice is already cancelled"):
        _withdraw(world, order.id, second.id)
    with pytest.raises(NotificationNotFoundError, match="Notice not found"):
        _withdraw(world, order.id, uuid4())
    assert _nothing_happened(world)


def test_storage_is_charged_from_the_first_notice_and_stops_at_the_delivery() -> None:
    world = World()
    order = _in_status(world, FINISHED)
    before = GetOrder(world.orders, world.details)(order.id)
    first_notice = world.clock.now
    _notify(world, order.id)
    world.clock.advance(2 * DAY)
    # A later notice does not start the free days again.
    _notify(world, order.id)
    world.clock.advance(DAY)
    on_time = GetOrder(world.orders, world.details)(order.id)
    world.clock.advance(timedelta(hours=1))
    late = GetOrder(world.orders, world.details)(order.id)
    world.clock.advance(2 * DAY)
    delivered = _move(world, order.id, DELIVERED)
    world.clock.advance(30 * DAY)
    long_after = GetOrder(world.orders, world.details)(order.id)

    free_until = first_notice + 3 * DAY
    assert before.storage == StorageCharge(free_until=None, days_charged=0, fee_cents=0)
    assert on_time.storage == StorageCharge(free_until=free_until, days_charged=0, fee_cents=0)
    assert late.storage == StorageCharge(free_until=free_until, days_charged=1, fee_cents=15_000)
    assert delivered.storage == StorageCharge(free_until=free_until, days_charged=3, fee_cents=45_000)
    assert long_after.storage == delivered.storage
    assert long_after.balance == Balance(work_cents=0, storage_cents=45_000, paid_cents=0)


def test_the_storage_of_a_cancelled_order_stops_at_its_cancellation() -> None:
    world = World()
    order = _in_status(world, NOTIFIED)
    notice = world.clock.now
    world.clock.advance(5 * DAY)
    _move(world, order.id, CANCELLED, WHY)
    world.clock.advance(30 * DAY)

    detail = GetOrder(world.orders, world.details)(order.id)

    assert detail.storage == StorageCharge(free_until=notice + 3 * DAY, days_charged=2, fee_cents=30_000)


def test_a_payment_is_stored_with_who_received_it_and_its_audit_entry_in_one_commit() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    world.clock.advance(timedelta(hours=2))
    yesterday = world.clock.now - DAY

    first = _pay(world, order.id, 45_050, method=PaymentMethod.TRANSFER)
    detail = _pay(world, order.id, 10_000, paid_at=yesterday)
    _pay(world, other.id, 1)

    earlier, later = detail.payments
    assert later == first.payments[0]
    assert later == PaymentLine(
        payment=Payment(
            id=later.payment.id,
            order_id=order.id,
            method=PaymentMethod.TRANSFER,
            amount_cents=45_050,
            paid_at=world.clock.now,
            received_by=world.advisor.id,
            cancelled_at=None,
            cancel_reason=None,
            created_at=world.clock.now,
        ),
        received_by_name="Staff 1",
    )
    assert later.payment.id.version == 4
    # Oldest first by the date of the payment, whenever it was written down.
    assert (earlier.payment.paid_at, earlier.payment.amount_cents) == (yesterday, 10_000)
    assert detail.order == order
    assert detail.balance == Balance(work_cents=0, storage_cents=0, paid_cents=55_050)
    assert world.orders.locked == [order.id, order.id, other.id]
    assert world.uow.commits == 3
    assert _summary(world)[0] == (world.advisor.id, AuditAction.CREATE, "payment", later.payment.id, order.id)
    assert world.log.entries[0].changes == {
        "method": {"before": None, "after": "transfer"},
        "amount_cents": {"before": None, "after": 45_050},
        "paid_at": {"before": None, "after": world.clock.now.isoformat()},
        "received_by": {"before": None, "after": str(world.advisor.id)},
    }


@pytest.mark.parametrize("status", [RECEIVED, IN_PROGRESS, FINISHED, NOTIFIED, DELIVERED])
def test_payments_are_taken_in_any_status_but_cancelled(status: OrderStatus) -> None:
    world = World()
    order = _in_status(world, status)
    _work(world, order.id, 50_000)
    cancelled = _in_status(world, CANCELLED)

    detail = _pay(world, order.id)
    with pytest.raises(OrderCancelledError, match="A cancelled order takes no payments"):
        _pay(world, cancelled.id)

    assert [line.payment.order_id for line in detail.payments] == [order.id]
    assert list(world.orders.paid) == [detail.payments[0].payment.id]
    assert world.orders.rows[order.id] == order
    assert world.uow.commits == 1


def test_a_payment_with_an_invalid_amount_or_dated_in_the_future_is_not_stored() -> None:
    world = World()
    order = world.stored()

    for amount in (0, -1, 10_000_000_000, 10.5):
        with pytest.raises(InvalidPaymentAmountError, match="Invalid payment amount"):
            _pay(world, order.id, amount)  # type: ignore[arg-type]  # the case under test
    with pytest.raises(PaymentInFutureError, match="The payment date cannot be in the future"):
        _pay(world, order.id, paid_at=world.clock.now + timedelta(seconds=1))

    assert world.orders.paid == {}
    assert _nothing_happened(world)


def test_an_order_holds_at_most_the_allowed_payments_cancelled_ones_included() -> None:
    world = World()
    full, other = world.stored(), world.stored()
    for _ in range(MAX_PAYMENTS):
        last = _pay(world, full.id, 100).payments[-1].payment
    # Cancelling makes no room: the payment is still part of the order.
    _cancel(world, full.id, last.id)
    _clean(world)

    with pytest.raises(TooManyPaymentsError, match="This order already has the most payments allowed"):
        _pay(world, full.id)
    elsewhere = _pay(world, other.id)

    assert world.orders.count_payments(full.id) == MAX_PAYMENTS
    assert len(elsewhere.payments) == 1
    assert world.uow.commits == 1


@pytest.mark.parametrize("status", [RECEIVED, FINISHED, DELIVERED, CANCELLED])
def test_a_payment_is_cancelled_with_a_reason_in_any_status_and_nothing_is_deleted(status: OrderStatus) -> None:
    world = World()
    order = world.stored()
    kept = _pay(world, order.id, 20_000).payments[0].payment
    world.clock.advance(timedelta(minutes=1))
    mistaken = _pay(world, order.id, 70_000).payments[1].payment
    if status is DELIVERED:
        _move(world, order.id, FINISHED)
        _move(world, order.id, DELIVERED)
    elif status is not RECEIVED:
        _move(world, order.id, status, WHY if status is CANCELLED else None)
    _clean(world)
    world.clock.advance(timedelta(hours=1))

    detail = _cancel(world, order.id, mistaken.id, "  Typed twice ")

    cancelled = replace(mistaken, cancelled_at=world.clock.now, cancel_reason="Typed twice")
    assert [line.payment for line in detail.payments] == [kept, cancelled]
    assert world.orders.paid == {kept.id: kept, mistaken.id: cancelled}
    assert detail.balance.paid_cents == 20_000
    assert detail.order.status is status
    assert world.orders.locked == [order.id]
    assert world.uow.commits == 1
    assert _summary(world) == [(world.advisor.id, AuditAction.CANCEL, "payment", mistaken.id, order.id)]
    assert world.log.entries[0].changes == {
        "cancelled_at": {"before": None, "after": world.clock.now.isoformat()},
        "cancel_reason": {"before": None, "after": "Typed twice"},
    }


def test_a_payment_is_cancelled_once_and_only_in_its_own_order() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    payment = _pay(world, order.id).payments[0].payment
    gone = _pay(world, order.id).payments[1].payment
    _cancel(world, order.id, gone.id)
    stored = dict(world.orders.paid)
    _clean(world)

    for payment_id, order_id in ((uuid4(), order.id), (payment.id, other.id)):
        with pytest.raises(PaymentNotFoundError, match="Payment not found"):
            _cancel(world, order_id, payment_id)
    with pytest.raises(PaymentAlreadyCancelledError, match="That payment is already cancelled"):
        _cancel(world, order.id, gone.id, "Again")
    with pytest.raises(InvalidCancelReasonError, match="Invalid cancel reason"):
        _cancel(world, order.id, payment.id, "   ")

    assert world.orders.paid == stored
    assert _nothing_happened(world)


def test_the_balance_adds_work_and_storage_and_takes_off_the_payments_that_stand() -> None:
    world = World()
    order = _in_status(world, FINISHED)
    _work(world, order.id, 45_000)
    _work(world, order.id, 70_000, WorkKind.PART, dropped=True)
    _notify(world, order.id)
    world.clock.advance(4 * DAY + timedelta(hours=1))
    _pay(world, order.id, 30_000)
    mistaken = _pay(world, order.id, 45_000).payments[-1].payment

    detail = _cancel(world, order.id, mistaken.id)
    with pytest.raises(PaymentAboveDebtError, match="The payment is more than what is owed"):
        _pay(world, order.id, 45_001)
    settled = _pay(world, order.id, 45_000)
    cancelled = _move(world, order.id, CANCELLED, WHY)

    assert detail.balance == Balance(work_cents=45_000, storage_cents=30_000, paid_cents=30_000)
    assert (detail.balance.charged_cents, detail.balance.due_cents) == (75_000, 45_000)
    assert settled.balance.due_cents == 0
    # A cancelled order charges nothing: what was paid is owed back.
    assert cancelled.balance == Balance(work_cents=0, storage_cents=0, paid_cents=75_000)


def test_a_repeated_payment_request_is_taken_once_and_refused_with_other_data() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    request_id = uuid4()
    first = _pay(world, order.id, request_id=request_id)
    _clean(world)
    world.clock.advance(timedelta(minutes=1))

    again = _pay(world, order.id, request_id=request_id)
    moment = first.payments[0].payment.paid_at
    dated = _pay(world, order.id, request_id=request_id, paid_at=moment)

    assert again == dated == first
    assert first.payments[0].payment.request_id == request_id
    for order_id, fields in (
        (other.id, {}),
        (order.id, {"amount_cents": 1}),
        (order.id, {"method": PaymentMethod.CARD}),
        (order.id, {"paid_at": moment - DAY}),
    ):
        with pytest.raises(PaymentRequestReusedError, match="That payment request was already used with other data"):
            _pay(world, order_id, request_id=request_id, **fields)
    assert world.orders.paid == {first.payments[0].payment.id: first.payments[0].payment}
    assert _nothing_happened(world)


def test_an_order_without_notices_or_payments_reads_with_empty_lists_and_a_balance_of_its_work() -> None:
    world = World()

    detail = world.create()

    assert (detail.notifications, detail.payments) == ([], [])
    assert detail.storage == StorageCharge(free_until=None, days_charged=0, fee_cents=0)
    assert detail.balance == Balance(work_cents=0, storage_cents=0, paid_cents=0)
    assert detail.order.payment_method is None


def test_the_payment_method_of_the_form_is_stored_changed_and_cleared_like_the_fuel_level() -> None:
    world = World()

    order = world.create(payment_method=" card ").order
    blank = world.create(payment_method="").order
    world.log.entries.clear()
    changed = world.update(order.id, payment_method="transfer").order
    same = world.update(order.id, tower="3").order
    cleared = world.update(order.id, payment_method=" ").order

    assert (order.payment_method, blank.payment_method) == (PaymentMethod.CARD, None)
    assert (changed.payment_method, same.payment_method, cleared.payment_method) == (
        PaymentMethod.TRANSFER,
        PaymentMethod.TRANSFER,
        None,
    )
    assert [entry.changes for entry in world.log.entries] == [
        {"payment_method": {"before": "card", "after": "transfer"}},
        {"tower": {"before": None, "after": "3"}},
        {"payment_method": {"before": "transfer", "after": None}},
    ]
    with pytest.raises(DomainError, match="Invalid payment method"):
        world.update(order.id, payment_method="check")
