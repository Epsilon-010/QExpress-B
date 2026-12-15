from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import product
from uuid import uuid4

import pytest

from app.modules.orders.domain.errors import (
    CancelReasonRequiredError,
    InvalidPaymentMethodError,
    InvalidStatusNoteError,
    NoticeBeforeFinishedError,
    OrderCancelledError,
    OrderStatusChangeNotAllowedError,
)
from app.modules.orders.domain.order import (
    MAX_STATUS_NOTE_LENGTH,
    OrderStatus,
    ServiceOrder,
    status_note,
)
from app.modules.orders.domain.payment import PaymentMethod, normalize_payment_method

RECEIVED, DIAGNOSING, AWAITING, IN_PROGRESS, FINISHED, NOTIFIED, DELIVERED, CANCELLED = OrderStatus
WORKSHOP = [RECEIVED, DIAGNOSING, AWAITING, IN_PROGRESS, FINISHED]
ARRIVAL = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
NOW = ARRIVAL + timedelta(days=2)

# Every move the rules allow; any other pair of statuses is refused.
ALLOWED: set[tuple[OrderStatus, OrderStatus]] = (
    {(start, end) for start, end in product(WORKSHOP, WORKSHOP) if start is not end}
    | {(FINISHED, DELIVERED), (NOTIFIED, DELIVERED)}
    | {(start, CANCELLED) for start in [*WORKSHOP, NOTIFIED]}
)
EVERY_MOVE = list(product(OrderStatus, OrderStatus))


def _order(status: OrderStatus = RECEIVED, **overrides: object) -> ServiceOrder:
    values: dict[str, object] = {
        "id": uuid4(),
        "folio_number": 7,
        "customer_id": uuid4(),
        "vehicle_id": uuid4(),
        "advisor_id": uuid4(),
        "status": status,
        "received_at": ARRIVAL,
        "promised_at": None,
        "delivered_at": None,
        "odometer_km": None,
        "fuel_level": None,
        "tower": None,
        "color_tag": None,
        "notify_phone": None,
        "notes": None,
        "payment_method": None,
        "created_at": ARRIVAL,
    } | overrides
    return ServiceOrder(**values)  # type: ignore[arg-type]  # test helper forwards known fields


def test_the_allowed_moves_are_the_ones_the_workshop_agreed() -> None:
    assert len(ALLOWED) == 20 + 2 + 6
    assert len(EVERY_MOVE) == 64


@pytest.mark.parametrize(("start", "end"), sorted(ALLOWED), ids=str)
def test_an_allowed_move_changes_the_status_and_only_a_delivery_dates_the_order(
    start: OrderStatus, end: OrderStatus
) -> None:
    order = _order(start)

    moved = order.moved_to(end, NOW)

    assert moved == replace(order, status=end, delivered_at=NOW if end is DELIVERED else None)


@pytest.mark.parametrize(("start", "end"), [move for move in EVERY_MOVE if move not in ALLOWED], ids=str)
def test_any_other_move_is_refused(start: OrderStatus, end: OrderStatus) -> None:
    order = _order(start, delivered_at=ARRIVAL if start is DELIVERED else None)

    with pytest.raises(OrderStatusChangeNotAllowedError, match="That status change is not allowed"):
        order.moved_to(end, NOW)


def test_a_cancellation_needs_a_reason_and_any_other_move_may_carry_a_note() -> None:
    with pytest.raises(CancelReasonRequiredError, match="A reason is needed to cancel"):
        status_note(CANCELLED, None)

    assert status_note(CANCELLED, "  The customer took the car ") == "The customer took the car"
    assert status_note(DIAGNOSING, None) is None
    assert status_note(DIAGNOSING, " Waiting for the lift ") == "Waiting for the lift"
    assert status_note(FINISHED, "n" * MAX_STATUS_NOTE_LENGTH) == "n" * MAX_STATUS_NOTE_LENGTH
    assert MAX_STATUS_NOTE_LENGTH == 300


@pytest.mark.parametrize("raw", ["", "   ", "n" * 301, "line\nbreak"])
def test_a_note_that_is_blank_too_long_or_with_control_characters_is_rejected(raw: str) -> None:
    for status in (CANCELLED, FINISHED):
        with pytest.raises(InvalidStatusNoteError, match="Invalid status note"):
            status_note(status, raw)


@pytest.mark.parametrize("status", list(OrderStatus), ids=str)
def test_only_a_finished_or_notified_order_is_notified_and_it_ends_notified(status: OrderStatus) -> None:
    order = _order(status)

    if status in {FINISHED, NOTIFIED}:
        assert order.notified() == replace(order, status=NOTIFIED)
    else:
        with pytest.raises(NoticeBeforeFinishedError, match="The customer is notified once the work is finished"):
            order.notified()


@pytest.mark.parametrize("status", list(OrderStatus), ids=str)
def test_every_order_takes_payments_except_a_cancelled_one(status: OrderStatus) -> None:
    order = _order(status)

    if status is CANCELLED:
        with pytest.raises(OrderCancelledError, match="A cancelled order takes no payments"):
            order.ensure_takes_payments()
    else:
        order.ensure_takes_payments()


def test_the_payment_method_is_one_of_four_or_nothing_and_is_part_of_the_audit_snapshot() -> None:
    assert [method.value for method in PaymentMethod] == ["cash", "card", "transfer", "other"]
    assert normalize_payment_method(" card ") is PaymentMethod.CARD
    assert (normalize_payment_method(""), normalize_payment_method("  ")) == (None, None)
    for raw in ("check", "CASH", "0"):
        with pytest.raises(InvalidPaymentMethodError, match="Invalid payment method"):
            normalize_payment_method(raw)
    assert _order().audit_snapshot()["payment_method"] is None
    assert _order(payment_method=PaymentMethod.TRANSFER).audit_snapshot()["payment_method"] == "transfer"
