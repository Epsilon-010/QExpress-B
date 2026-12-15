from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.orders.domain.errors import (
    InvalidNoticeDateError,
    NoticeOutsideStayError,
    TooManyNotificationsError,
)
from app.modules.orders.domain.notification import (
    MAX_NOTIFICATIONS,
    STORAGE_FEE_PER_DAY_CENTS,
    STORAGE_FREE_DAYS,
    NotificationChannel,
    OrderNotification,
    StorageCharge,
    ensure_room_for_another_notice,
    normalize_notified_at,
    storage_charge,
    storage_end,
)
from app.modules.orders.domain.order import OrderStatus, StatusChange
from tests.unit.modules.orders.test_status_rules import ARRIVAL, _order

NOTICE = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
FREE_UNTIL = NOTICE + timedelta(days=3)
DAY = timedelta(days=1)
INSTANT = timedelta(microseconds=1)


def test_the_storage_rule_is_the_one_printed_on_the_form() -> None:
    assert (STORAGE_FREE_DAYS, STORAGE_FEE_PER_DAY_CENTS, MAX_NOTIFICATIONS) == (3, 15_000, 50)
    assert [channel.value for channel in NotificationChannel] == ["call", "message"]


def test_without_a_notice_nothing_is_charged() -> None:
    assert storage_charge(None, NOTICE + 400 * DAY) == StorageCharge(free_until=None, days_charged=0, fee_cents=0)


@pytest.mark.parametrize(
    ("until", "days"),
    [
        (NOTICE - DAY, 0),
        (NOTICE, 0),
        (FREE_UNTIL - INSTANT, 0),
        (FREE_UNTIL, 0),
        (FREE_UNTIL + INSTANT, 1),
        (FREE_UNTIL + DAY - INSTANT, 1),
        (FREE_UNTIL + DAY, 1),
        (FREE_UNTIL + DAY + INSTANT, 2),
        (FREE_UNTIL + 10 * DAY, 10),
        (FREE_UNTIL + 10 * DAY + timedelta(hours=1), 11),
    ],
)
def test_each_day_started_after_the_three_free_ones_is_charged(until: datetime, days: int) -> None:
    assert storage_charge(NOTICE, until) == StorageCharge(
        free_until=FREE_UNTIL, days_charged=days, fee_cents=days * 15_000
    )


# Hypothesis takes the bounds without time zone and puts every moment in UTC.
_moments = st.datetimes(
    min_value=datetime(2000, 1, 1),  # noqa: DTZ001
    max_value=datetime(2100, 1, 1),  # noqa: DTZ001
    timezones=st.just(UTC),
)
_stays = st.timedeltas(min_value=timedelta(days=-30), max_value=timedelta(days=4000))


@given(_moments, _stays)
def test_the_fee_is_whole_days_at_the_fixed_rate_and_never_negative(notice: datetime, stay: timedelta) -> None:
    charge = storage_charge(notice, notice + stay)
    late = stay - timedelta(days=STORAGE_FREE_DAYS)

    assert charge.free_until == notice + timedelta(days=STORAGE_FREE_DAYS)
    assert type(charge.days_charged) is int
    assert type(charge.fee_cents) is int
    assert charge.days_charged >= 0
    assert charge.fee_cents == charge.days_charged * STORAGE_FEE_PER_DAY_CENTS
    # The days charged are the smallest whole number of days that covers the time past the free ones.
    assert (charge.days_charged - 1) * DAY < max(late, INSTANT) <= max(charge.days_charged, 1) * DAY
    assert (charge.days_charged == 0) == (late <= timedelta(0))


@given(_moments, _stays, st.timedeltas(min_value=timedelta(0), max_value=timedelta(days=400)))
def test_staying_longer_never_costs_less_and_a_full_day_more_costs_one_day_more(
    notice: datetime, stay: timedelta, longer: timedelta
) -> None:
    charge = storage_charge(notice, notice + stay)

    assert storage_charge(notice, notice + stay + longer).fee_cents >= charge.fee_cents
    if charge.days_charged:
        assert storage_charge(notice, notice + stay + DAY).days_charged == charge.days_charged + 1


def _step(to_status: OrderStatus, changed_at: datetime) -> StatusChange:
    return StatusChange(
        id=uuid4(),
        order_id=uuid4(),
        from_status=OrderStatus.RECEIVED,
        to_status=to_status,
        changed_by=uuid4(),
        changed_at=changed_at,
        note=None,
    )


def test_storage_counts_up_to_the_delivery_or_the_cancellation_and_otherwise_up_to_now() -> None:
    now = ARRIVAL + 30 * DAY
    delivered_at, cancelled_at = ARRIVAL + 5 * DAY, ARRIVAL + 6 * DAY
    history = [_step(OrderStatus.FINISHED, ARRIVAL + DAY), _step(OrderStatus.CANCELLED, cancelled_at)]

    assert storage_end(_order(OrderStatus.NOTIFIED), history[:1], now) == now
    assert storage_end(_order(OrderStatus.FINISHED), history[:1], now) == now
    assert storage_end(_order(OrderStatus.DELIVERED, delivered_at=delivered_at), history[:1], now) == delivered_at
    assert storage_end(_order(OrderStatus.CANCELLED), history, now) == cancelled_at
    # An order whose closing date was never written down keeps counting instead of failing.
    assert storage_end(_order(OrderStatus.DELIVERED), history[:1], now) == now
    assert storage_end(_order(OrderStatus.CANCELLED), history[:1], now) == now
    # A date of delivery left on an order that is not delivered does not stop the count.
    assert storage_end(_order(OrderStatus.NOTIFIED, delivered_at=delivered_at), history[:1], now) == now


def test_a_notice_is_dated_in_utc_inside_the_stay_of_the_vehicle() -> None:
    now = ARRIVAL + 2 * DAY
    local = (ARRIVAL + timedelta(hours=1)).astimezone(timezone(timedelta(hours=-6)))

    normalized = normalize_notified_at(local, ARRIVAL, now)

    assert normalized == ARRIVAL + timedelta(hours=1)
    assert normalized.tzinfo is UTC
    assert normalize_notified_at(ARRIVAL, ARRIVAL, now) == ARRIVAL
    assert normalize_notified_at(now, ARRIVAL, now) == now
    for outside in (ARRIVAL - INSTANT, now + INSTANT):
        with pytest.raises(NoticeOutsideStayError, match="The notice date is outside the stay of the vehicle"):
            normalize_notified_at(outside, ARRIVAL, now)
    with pytest.raises(InvalidNoticeDateError, match="Invalid notice date"):
        normalize_notified_at(datetime(2026, 12, 15, 9, 0), ARRIVAL, now)  # noqa: DTZ001 - the case under test


def test_an_order_holds_a_limited_number_of_notices() -> None:
    ensure_room_for_another_notice(0)
    ensure_room_for_another_notice(MAX_NOTIFICATIONS - 1)
    for held in (MAX_NOTIFICATIONS, MAX_NOTIFICATIONS + 1):
        with pytest.raises(TooManyNotificationsError, match="This order already has the most notices allowed"):
            ensure_room_for_another_notice(held)


def test_the_audit_snapshot_of_a_notice_holds_what_was_recorded() -> None:
    user_id = uuid4()
    notice = OrderNotification(
        id=uuid4(),
        order_id=uuid4(),
        channel=NotificationChannel.CALL,
        phone="555 000 1111",
        notified_at=NOTICE,
        notified_by=user_id,
        created_at=NOTICE,
    )

    assert notice.audit_snapshot() == {
        "channel": "call",
        "phone": "555 000 1111",
        "notified_at": "2026-12-15T10:00:00+00:00",
        "notified_by": str(user_id),
        "cancelled_at": None,
        "cancel_reason": None,
    }
    assert replace(notice, channel=NotificationChannel.MESSAGE).audit_snapshot()["channel"] == "message"
