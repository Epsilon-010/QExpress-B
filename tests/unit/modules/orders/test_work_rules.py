from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.orders.domain.errors import (
    CancelReasonNotExpectedError,
    CancelReasonRequiredError,
    InvalidCancelReasonError,
    InvalidQuantityError,
    InvalidUnitPriceError,
    InvalidWorkDescriptionError,
    TooManyWorkItemsError,
    WorkItemClosedError,
    WorkStatusChangeNotAllowedError,
)
from app.modules.orders.domain.work import (
    MAX_CANCEL_REASON_LENGTH,
    MAX_QUANTITY,
    MAX_UNIT_PRICE_CENTS,
    MAX_WORK_DESCRIPTION_LENGTH,
    MAX_WORK_ITEMS,
    WorkItem,
    WorkKind,
    WorkStatus,
    WorkTotals,
    ensure_room_for_another_work_item,
    normalize_cancel_reason,
    normalize_quantity,
    normalize_unit_price,
    normalize_work_description,
)

PENDING, IN_PROGRESS, DONE, CANCELLED = WorkStatus


def _item(**fields: object) -> WorkItem:
    values: dict[str, object] = {
        "kind": WorkKind.LABOR,
        "description": "Change the brake pads",
        "quantity": 1,
        "unit_price_cents": 45_000,
        "status": PENDING,
        "worker_id": None,
        "position": 1,
        "cancel_reason": None,
        "created_at": datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
    } | fields
    return WorkItem(id=uuid4(), order_id=uuid4(), **values)  # type: ignore[arg-type]  # known fields


def _in_status(status: WorkStatus) -> WorkItem:
    return _item(status=status, cancel_reason="No longer wanted" if status is CANCELLED else None)


def test_work_has_the_three_kinds_of_the_paper_form_and_four_statuses() -> None:
    assert [kind.value for kind in WorkKind] == ["labor", "part", "outsourced"]
    assert [status.value for status in WorkStatus] == ["pending", "in_progress", "done", "cancelled"]
    assert (MAX_WORK_ITEMS, MAX_WORK_DESCRIPTION_LENGTH, MAX_CANCEL_REASON_LENGTH) == (200, 300, 300)
    assert (MAX_QUANTITY, MAX_UNIT_PRICE_CENTS) == (9999, 99_999_999)


def test_a_description_is_trimmed_and_bounded() -> None:
    assert normalize_work_description("  Change the brake pads ") == "Change the brake pads"
    assert normalize_work_description("d" * 300) == "d" * 300

    for raw in ("", "   ", "d" * 301, "line\nbreak", "tab\there"):
        with pytest.raises(InvalidWorkDescriptionError, match="Invalid work description"):
            normalize_work_description(raw)


def test_a_cancel_reason_is_trimmed_and_bounded() -> None:
    assert normalize_cancel_reason("  No longer wanted ") == "No longer wanted"
    assert normalize_cancel_reason("r" * 300) == "r" * 300

    for raw in ("", "   ", "r" * 301, "line\nbreak"):
        with pytest.raises(InvalidCancelReasonError, match="Invalid cancel reason"):
            normalize_cancel_reason(raw)


def test_a_quantity_is_a_whole_number_from_one_to_the_limit() -> None:
    assert [normalize_quantity(value) for value in (1, 2, 9999)] == [1, 2, 9999]

    for value in (0, -1, 10_000, 1.5, True):
        with pytest.raises(InvalidQuantityError, match="Invalid quantity"):
            normalize_quantity(value)  # type: ignore[arg-type]  # what a careless caller could send


def test_a_unit_price_is_a_whole_number_of_cents_from_zero_to_the_limit() -> None:
    assert [normalize_unit_price(value) for value in (0, 1, 99_999_999)] == [0, 1, 99_999_999]

    for value in (-1, 100_000_000, 10.5, 10.0, False):
        with pytest.raises(InvalidUnitPriceError, match="Invalid unit price"):
            normalize_unit_price(value)  # type: ignore[arg-type]  # what a careless caller could send


def test_an_order_has_room_until_it_holds_the_most_work_items_allowed() -> None:
    ensure_room_for_another_work_item(0)
    ensure_room_for_another_work_item(MAX_WORK_ITEMS - 1)

    for held in (MAX_WORK_ITEMS, MAX_WORK_ITEMS + 1):
        with pytest.raises(TooManyWorkItemsError, match="This order already has the most work items allowed"):
            ensure_room_for_another_work_item(held)


def test_the_total_of_an_item_is_its_quantity_times_its_unit_price() -> None:
    assert _item(quantity=3, unit_price_cents=12_550).total_cents == 37_650
    assert _item(quantity=9999, unit_price_cents=99_999_999).total_cents == 999_899_990_001
    assert _item(quantity=5, unit_price_cents=0).total_cents == 0


@pytest.mark.parametrize(
    ("start", "end"),
    [(PENDING, IN_PROGRESS), (PENDING, DONE), (IN_PROGRESS, DONE), (DONE, IN_PROGRESS)],
)
def test_an_item_moves_forward_or_is_reopened_and_keeps_everything_else(start: WorkStatus, end: WorkStatus) -> None:
    item = _in_status(start)

    assert item.moved_to(end, None) == replace(item, status=end)


@pytest.mark.parametrize("start", [PENDING, IN_PROGRESS, DONE])
def test_an_item_that_is_not_cancelled_is_cancelled_with_a_reason(start: WorkStatus) -> None:
    item = _in_status(start)

    cancelled = item.moved_to(CANCELLED, "  No longer wanted ")

    assert cancelled == replace(item, status=CANCELLED, cancel_reason="No longer wanted")


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (PENDING, PENDING),
        (IN_PROGRESS, IN_PROGRESS),
        (IN_PROGRESS, PENDING),
        (DONE, PENDING),
        (DONE, DONE),
        (CANCELLED, PENDING),
        (CANCELLED, IN_PROGRESS),
        (CANCELLED, DONE),
        (CANCELLED, CANCELLED),
    ],
)
def test_any_other_move_is_refused_with_or_without_a_reason(start: WorkStatus, end: WorkStatus) -> None:
    item = _in_status(start)

    for reason in (None, "No longer wanted"):
        with pytest.raises(WorkStatusChangeNotAllowedError, match="That status change is not allowed"):
            item.moved_to(end, reason)


def test_the_moves_tested_are_every_pair_of_statuses() -> None:
    allowed = {(PENDING, IN_PROGRESS), (PENDING, DONE), (IN_PROGRESS, DONE), (PENDING, CANCELLED)}
    allowed |= {(IN_PROGRESS, CANCELLED), (DONE, IN_PROGRESS), (DONE, CANCELLED)}

    for start in WorkStatus:
        for end in WorkStatus:
            item = _in_status(start)
            reason = "No longer wanted" if end is CANCELLED else None
            if (start, end) in allowed:
                assert item.moved_to(end, reason).status is end
            else:
                with pytest.raises(WorkStatusChangeNotAllowedError):
                    item.moved_to(end, reason)


def test_cancelling_needs_a_reason_and_only_cancelling_takes_one() -> None:
    item = _item()

    with pytest.raises(CancelReasonRequiredError, match="A reason is needed to cancel"):
        item.moved_to(CANCELLED, None)
    with pytest.raises(InvalidCancelReasonError, match="Invalid cancel reason"):
        item.moved_to(CANCELLED, "   ")
    for end in (IN_PROGRESS, DONE):
        with pytest.raises(CancelReasonNotExpectedError, match="A reason is only for cancelling"):
            item.moved_to(end, "No longer wanted")


def test_only_a_pending_or_in_progress_item_can_be_edited() -> None:
    _in_status(PENDING).ensure_editable()
    _in_status(IN_PROGRESS).ensure_editable()

    for status in (DONE, CANCELLED):
        with pytest.raises(WorkItemClosedError, match="A finished or cancelled work item cannot be edited"):
            _in_status(status).ensure_editable()


def test_the_audit_snapshot_holds_the_fields_that_can_change() -> None:
    worker_id = uuid4()
    item = _item(kind=WorkKind.PART, quantity=2, worker_id=worker_id, position=3)

    assert item.audit_snapshot() == {
        "kind": "part",
        "description": "Change the brake pads",
        "quantity": 2,
        "unit_price_cents": 45_000,
        "status": "pending",
        "worker_id": str(worker_id),
        "position": 3,
        "cancel_reason": None,
    }
    assert _item().audit_snapshot()["worker_id"] is None


def test_the_totals_add_the_items_by_kind_and_leave_the_cancelled_ones_out() -> None:
    items = [
        _item(kind=WorkKind.PART, quantity=2, unit_price_cents=35_000),
        _item(kind=WorkKind.PART, quantity=1, unit_price_cents=1),
        _item(kind=WorkKind.LABOR, quantity=1, unit_price_cents=45_000, status=DONE),
        _item(kind=WorkKind.OUTSOURCED, quantity=3, unit_price_cents=10_000, status=IN_PROGRESS),
        _item(kind=WorkKind.LABOR, quantity=1, unit_price_cents=99_000, status=CANCELLED, cancel_reason="No"),
    ]

    totals = WorkTotals.of(items)

    assert totals == WorkTotals(parts_cents=70_001, labor_cents=45_000, outsourced_cents=30_000)
    assert totals.total_cents == 145_001
    assert WorkTotals.of([]) == WorkTotals(parts_cents=0, labor_cents=0, outsourced_cents=0)
    assert WorkTotals.of([]).total_cents == 0


_items = st.lists(
    st.builds(
        _item,
        kind=st.sampled_from(WorkKind),
        quantity=st.integers(1, MAX_QUANTITY),
        unit_price_cents=st.integers(0, MAX_UNIT_PRICE_CENTS),
        status=st.sampled_from([PENDING, IN_PROGRESS, DONE]),
    )
    | st.builds(
        _item,
        kind=st.sampled_from(WorkKind),
        quantity=st.integers(1, MAX_QUANTITY),
        unit_price_cents=st.integers(0, MAX_UNIT_PRICE_CENTS),
        status=st.just(CANCELLED),
        cancel_reason=st.just("No longer wanted"),
    ),
    max_size=30,
)


@given(_items)
def test_the_totals_are_whole_cents_that_add_up_to_the_items_that_count(items: list[WorkItem]) -> None:
    totals = WorkTotals.of(items)
    counted = [item for item in items if item.status is not CANCELLED]

    parts = (totals.parts_cents, totals.labor_cents, totals.outsourced_cents, totals.total_cents)
    assert all(type(amount) is int and amount >= 0 for amount in parts)
    assert totals.total_cents == totals.parts_cents + totals.labor_cents + totals.outsourced_cents
    assert totals.total_cents == sum(item.quantity * item.unit_price_cents for item in counted)
    assert totals.parts_cents == sum(item.total_cents for item in counted if item.kind is WorkKind.PART)
    assert totals.labor_cents == sum(item.total_cents for item in counted if item.kind is WorkKind.LABOR)
    assert totals.outsourced_cents == sum(item.total_cents for item in counted if item.kind is WorkKind.OUTSOURCED)


@given(_items, _items)
def test_the_totals_do_not_depend_on_the_order_of_the_items_and_add_across_lists(
    first: list[WorkItem], second: list[WorkItem]
) -> None:
    together, apart = WorkTotals.of(first + second), (WorkTotals.of(first), WorkTotals.of(second))

    assert together == WorkTotals.of(second + first)
    assert together.total_cents == apart[0].total_cents + apart[1].total_cents
    assert together.parts_cents == apart[0].parts_cents + apart[1].parts_cents


@given(_items, st.integers(0, 29))
def test_cancelling_an_item_takes_exactly_its_total_off_the_totals(items: list[WorkItem], index: int) -> None:
    open_items = [item for item in items if item.status in {PENDING, IN_PROGRESS}]
    if not open_items:
        return
    target = open_items[index % len(open_items)]
    after = [item.moved_to(CANCELLED, "No longer wanted") if item is target else item for item in items]

    assert WorkTotals.of(after).total_cents == WorkTotals.of(items).total_cents - target.total_cents
