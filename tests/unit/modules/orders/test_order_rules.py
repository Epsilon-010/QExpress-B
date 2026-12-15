from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.modules.orders.domain.errors import (
    InvalidColorTagError,
    InvalidFuelLevelError,
    InvalidNotesError,
    InvalidOdometerError,
    InvalidPromisedDateError,
    InvalidReceptionDateError,
    InvalidTowerError,
    OrderClosedError,
    PromisedBeforeReceptionError,
    ReceptionInFutureError,
)
from app.modules.orders.domain.order import (
    MAX_COLOR_TAG_LENGTH,
    MAX_NOTES_LENGTH,
    MAX_ODOMETER_KM,
    MAX_TOWER_LENGTH,
    FuelLevel,
    OrderMatch,
    OrderQuery,
    OrderSearch,
    OrderStatus,
    ServiceOrder,
    normalize_color_tag,
    normalize_fuel_level,
    normalize_notes,
    normalize_odometer,
    normalize_promised_at,
    normalize_received_at,
    normalize_tower,
)
from app.modules.orders.domain.parties import CustomerRecord, OrderParties, VehicleRecord

RECEIVED = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


def _order(**overrides: object) -> ServiceOrder:
    values: dict[str, object] = {
        "id": uuid4(),
        "folio_number": 7,
        "customer_id": uuid4(),
        "vehicle_id": uuid4(),
        "advisor_id": uuid4(),
        "status": OrderStatus.RECEIVED,
        "received_at": RECEIVED,
        "promised_at": None,
        "delivered_at": None,
        "odometer_km": None,
        "fuel_level": None,
        "tower": None,
        "color_tag": None,
        "notify_phone": None,
        "notes": None,
        "payment_method": None,
        "created_at": RECEIVED,
    } | overrides
    return ServiceOrder(**values)  # type: ignore[arg-type]  # test helper forwards known fields


def test_the_statuses_and_fuel_levels_are_the_ones_of_the_paper_order() -> None:
    assert [status.value for status in OrderStatus] == [
        "received",
        "diagnosing",
        "awaiting_approval",
        "in_progress",
        "finished",
        "notified",
        "delivered",
        "cancelled",
    ]
    assert [level.value for level in FuelLevel] == ["1/4", "1/2", "3/4", "1/1"]


@pytest.mark.parametrize("km", [0, 1, 85_000, MAX_ODOMETER_KM])
def test_an_odometer_is_a_non_negative_number_of_kilometers(km: int) -> None:
    assert normalize_odometer(km) == km


@pytest.mark.parametrize("km", [-1, MAX_ODOMETER_KM + 1])
def test_an_odometer_out_of_range_is_rejected(km: int) -> None:
    with pytest.raises(InvalidOdometerError, match="Invalid odometer"):
        normalize_odometer(km)


@pytest.mark.parametrize(
    ("raw", "level"), [("1/4", FuelLevel.QUARTER), (" 1/1 ", FuelLevel.FULL), ("", None), (" ", None)]
)
def test_a_fuel_level_is_one_of_the_four_marks_or_nothing(raw: str, level: FuelLevel | None) -> None:
    assert normalize_fuel_level(raw) is level


@pytest.mark.parametrize("raw", ["2/4", "full", "0", "1/3"])
def test_an_unknown_fuel_level_is_rejected(raw: str) -> None:
    with pytest.raises(InvalidFuelLevelError, match="Invalid fuel level"):
        normalize_fuel_level(raw)


def test_free_text_fields_are_trimmed_and_blank_means_no_value() -> None:
    assert (normalize_tower(" 3 "), normalize_color_tag(" blue "), normalize_notes(" noisy brakes ")) == (
        "3",
        "blue",
        "noisy brakes",
    )
    assert (normalize_tower(" "), normalize_color_tag(""), normalize_notes("  ")) == (None, None, None)


def test_free_text_fields_have_a_length_limit() -> None:
    assert normalize_tower("t" * MAX_TOWER_LENGTH) == "t" * MAX_TOWER_LENGTH
    with pytest.raises(InvalidTowerError, match="Invalid tower"):
        normalize_tower("t" * (MAX_TOWER_LENGTH + 1))
    with pytest.raises(InvalidColorTagError, match="Invalid color tag"):
        normalize_color_tag("c" * (MAX_COLOR_TAG_LENGTH + 1))
    with pytest.raises(InvalidNotesError, match="Invalid notes"):
        normalize_notes("n" * (MAX_NOTES_LENGTH + 1))


def test_the_reception_date_is_kept_in_utc() -> None:
    mexico = timezone(timedelta(hours=-6))

    received = normalize_received_at(datetime(2026, 12, 14, 3, 0, tzinfo=mexico), RECEIVED)

    assert received == RECEIVED
    assert received.tzinfo is UTC


@pytest.mark.parametrize(
    "moment",
    [datetime(2026, 12, 14, 9, 0), datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=14)))],  # noqa: DTZ001
    ids=["no time zone", "outside the calendar in UTC"],
)
def test_a_reception_date_that_is_not_a_moment_in_time_is_rejected(moment: datetime) -> None:
    with pytest.raises(InvalidReceptionDateError, match="Invalid reception date"):
        normalize_received_at(moment, RECEIVED)


def test_the_reception_date_is_not_in_the_future() -> None:
    with pytest.raises(ReceptionInFutureError, match="The reception date cannot be in the future"):
        normalize_received_at(RECEIVED + timedelta(microseconds=1), RECEIVED)


def test_the_promised_date_is_not_before_the_reception() -> None:
    assert normalize_promised_at(RECEIVED, RECEIVED) == RECEIVED
    later = normalize_promised_at(datetime(2026, 12, 15, 12, 0, tzinfo=timezone(timedelta(hours=-6))), RECEIVED)
    assert later == datetime(2026, 12, 15, 18, 0, tzinfo=UTC)
    assert later.tzinfo is UTC

    with pytest.raises(PromisedBeforeReceptionError, match="The promised date cannot be before the reception"):
        normalize_promised_at(RECEIVED - timedelta(seconds=1), RECEIVED)
    for not_a_moment in (datetime(2026, 12, 20, 9, 0), datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=14)))):  # noqa: DTZ001
        with pytest.raises(InvalidPromisedDateError, match="Invalid promised date"):
            normalize_promised_at(not_a_moment, RECEIVED)


@pytest.mark.parametrize("status", [OrderStatus.DELIVERED, OrderStatus.CANCELLED])
def test_a_delivered_or_cancelled_order_cannot_be_edited(status: OrderStatus) -> None:
    with pytest.raises(OrderClosedError, match="A cancelled or delivered order cannot be edited"):
        _order(status=status).ensure_editable()


@pytest.mark.parametrize("status", [s for s in OrderStatus if s not in (OrderStatus.DELIVERED, OrderStatus.CANCELLED)])
def test_an_open_order_can_be_edited(status: OrderStatus) -> None:
    _order(status=status).ensure_editable()


def test_the_audit_snapshot_lists_the_reception_fields_as_json_values() -> None:
    order = _order(
        promised_at=RECEIVED + timedelta(days=1),
        odometer_km=85_000,
        fuel_level=FuelLevel.HALF,
        tower="3",
        color_tag="blue",
        notify_phone="5551234567",
        notes="noisy brakes",
    )

    assert order.audit_snapshot() == {
        "folio_number": 7,
        "customer_id": str(order.customer_id),
        "vehicle_id": str(order.vehicle_id),
        "advisor_id": str(order.advisor_id),
        "status": "received",
        "received_at": "2026-12-14T09:00:00+00:00",
        "promised_at": "2026-12-15T09:00:00+00:00",
        "delivered_at": None,
        "odometer_km": 85_000,
        "fuel_level": "1/2",
        "tower": "3",
        "color_tag": "blue",
        "notify_phone": "5551234567",
        "notes": "noisy brakes",
        "payment_method": None,
    }
    assert _order().audit_snapshot()["promised_at"] is None


@pytest.mark.parametrize("text", ["8", "G8", "g8", "G-8", "g-8", " G-8 ", "G-0008"])
def test_a_search_reads_the_folio_as_it_is_shown(text: str) -> None:
    assert OrderSearch.parse(text) == OrderSearch(text=text.strip(), folio_number=8)


@pytest.mark.parametrize("text", ["G", "G-", "G--8", "G 8", "-8", "GG8", "H-8", "8G", "G-0", "G-2147483648", "G-٨"])
def test_anything_else_is_only_text(text: str) -> None:
    assert OrderSearch.parse(text) == OrderSearch(text=text, folio_number=None)


def test_a_search_reads_a_folio_number_only_from_digits() -> None:
    assert OrderSearch.parse(None) is None
    assert OrderSearch.parse("  ") is None
    assert OrderSearch.parse(" 12 ") == OrderSearch(text="12", folio_number=12)
    assert OrderSearch.parse("Customer 1") == OrderSearch(text="Customer 1", folio_number=None)
    # A number no folio can reach is only text: the database's integer would overflow.
    assert OrderSearch.parse("1") == OrderSearch(text="1", folio_number=1)
    assert OrderSearch.parse("2147483647") == OrderSearch(text="2147483647", folio_number=2147483647)
    assert OrderSearch.parse("2147483648") == OrderSearch(text="2147483648", folio_number=None)
    assert OrderSearch.parse("99999999999") == OrderSearch(text="99999999999", folio_number=None)
    assert OrderSearch.parse("0") == OrderSearch(text="0", folio_number=None)
    assert OrderSearch.parse("١٢") == OrderSearch(text="١٢", folio_number=None)


def test_a_query_keeps_the_orders_that_pass_every_filter() -> None:
    order = _order()

    assert OrderQuery().accepts(order)
    assert OrderQuery(status=OrderStatus.RECEIVED, customer_id=order.customer_id, vehicle_id=order.vehicle_id).accepts(
        order
    )
    assert not OrderQuery(status=OrderStatus.FINISHED).accepts(order)
    assert not OrderQuery(customer_id=uuid4()).accepts(order)
    assert not OrderQuery(vehicle_id=uuid4()).accepts(order)


def test_a_match_is_the_folio_or_one_of_the_customers_or_one_of_the_vehicles() -> None:
    order = _order()
    nothing = OrderMatch(folio_number=None, customer_ids=frozenset(), vehicle_ids=frozenset())

    assert not OrderQuery(match=nothing).accepts(order)
    assert OrderQuery(match=OrderMatch(7, frozenset(), frozenset())).accepts(order)
    assert not OrderQuery(match=OrderMatch(8, frozenset(), frozenset())).accepts(order)
    assert OrderQuery(match=OrderMatch(None, frozenset({order.customer_id}), frozenset())).accepts(order)
    assert OrderQuery(match=OrderMatch(None, frozenset(), frozenset({order.vehicle_id}))).accepts(order)
    assert not OrderQuery(status=OrderStatus.FINISHED, match=OrderMatch(7, frozenset(), frozenset())).accepts(order)


def test_a_closed_order_is_matched_by_what_it_kept_and_not_by_who_its_customer_is_now() -> None:
    order = _order()
    kept = OrderParties(
        CustomerRecord(order.customer_id, "Customer 1", "5551234567", None, None, None),
        VehicleRecord(order.vehicle_id, "Nissan", "Versa", None, None, "ABC7890", None, None),
    )
    closed = replace(order, status=OrderStatus.DELIVERED, closed_with=kept)
    ids = (frozenset({order.customer_id}), frozenset({order.vehicle_id}))

    assert not OrderMatch(None, *ids).matches(closed)
    assert not OrderMatch(None, *ids, name="renamed", plates="ZZZ").matches(closed)
    assert OrderMatch(None, *ids, name="CUSTOMER", plates=None).matches(closed)
    assert OrderMatch(None, *ids, name="c78", plates="C78").matches(closed)
    assert OrderMatch(7, frozenset(), frozenset()).matches(closed)
    # An open order has kept nothing: only the ids say who its customer is.
    assert not OrderMatch(None, frozenset(), frozenset(), name="Customer", plates="ABC").matches(order)
