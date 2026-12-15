from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.orders.domain.errors import (
    InvalidCancelReasonError,
    InvalidPaymentAmountError,
    InvalidPaymentDateError,
    PaymentAlreadyCancelledError,
    PaymentInFutureError,
    PaymentLongBeforeReceptionError,
    TooManyPaymentsError,
)
from app.modules.orders.domain.payment import (
    MAX_PAYMENT_CENTS,
    MAX_PAYMENTS,
    Balance,
    Payment,
    PaymentMethod,
    ensure_room_for_another_payment,
    normalize_amount,
    normalize_paid_at,
)

PAID = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
LATER = PAID + timedelta(hours=3)


def _payment(amount_cents: int = 50_000, **fields: object) -> Payment:
    values: dict[str, object] = {
        "method": PaymentMethod.CASH,
        "paid_at": PAID,
        "received_by": uuid4(),
        "cancelled_at": None,
        "cancel_reason": None,
        "created_at": PAID,
    } | fields
    return Payment(id=uuid4(), order_id=uuid4(), amount_cents=amount_cents, **values)  # type: ignore[arg-type]


def _cancelled(amount_cents: int = 50_000) -> Payment:
    return _payment(amount_cents, cancelled_at=LATER, cancel_reason="Typed twice")


def test_a_payment_is_a_whole_number_of_cents_from_one_to_the_limit() -> None:
    assert MAX_PAYMENT_CENTS == 9_999_999_999
    assert [normalize_amount(cents) for cents in (1, 45_050, MAX_PAYMENT_CENTS)] == [1, 45_050, MAX_PAYMENT_CENTS]
    for cents in (0, -1, MAX_PAYMENT_CENTS + 1, 10.5, 10.0, True, "100"):
        with pytest.raises(InvalidPaymentAmountError, match="Invalid payment amount"):
            normalize_amount(cents)  # type: ignore[arg-type]  # the case under test


def test_a_payment_is_dated_in_utc_and_never_in_the_future() -> None:
    local = (PAID - timedelta(days=20)).astimezone(timezone(timedelta(hours=-6)))

    assert normalize_paid_at(local, PAID, PAID) == PAID - timedelta(days=20)
    assert normalize_paid_at(local, PAID, PAID).tzinfo is UTC
    assert normalize_paid_at(PAID, PAID, PAID) == PAID
    with pytest.raises(PaymentInFutureError, match="The payment date cannot be in the future"):
        normalize_paid_at(PAID + timedelta(microseconds=1), PAID, PAID)
    with pytest.raises(InvalidPaymentDateError, match="Invalid payment date"):
        normalize_paid_at(datetime(2026, 12, 15, 9, 0), PAID, PAID)  # noqa: DTZ001 - the case under test


def test_a_payment_comes_at_most_thirty_days_before_the_vehicle() -> None:
    limit = PAID - timedelta(days=30)

    assert normalize_paid_at(limit, PAID, PAID) == limit
    with pytest.raises(PaymentLongBeforeReceptionError, match="cannot be more than 30 days before the reception"):
        normalize_paid_at(limit - timedelta(microseconds=1), PAID, PAID)


def test_an_order_holds_a_limited_number_of_payments() -> None:
    assert MAX_PAYMENTS == 100
    ensure_room_for_another_payment(0)
    ensure_room_for_another_payment(MAX_PAYMENTS - 1)
    for held in (MAX_PAYMENTS, MAX_PAYMENTS + 1):
        with pytest.raises(TooManyPaymentsError, match="This order already has the most payments allowed"):
            ensure_room_for_another_payment(held)


def test_a_payment_is_cancelled_once_with_a_reason_and_keeps_everything_else() -> None:
    payment = _payment()

    cancelled = payment.cancelled("  Typed twice ", LATER)

    assert cancelled == replace(payment, cancelled_at=LATER, cancel_reason="Typed twice")
    assert (payment.is_cancelled, cancelled.is_cancelled) == (False, True)
    with pytest.raises(PaymentAlreadyCancelledError, match="That payment is already cancelled"):
        cancelled.cancelled("Again", LATER)
    # What the payment is comes before whether the reason is well written.
    with pytest.raises(PaymentAlreadyCancelledError):
        cancelled.cancelled("   ", LATER)
    for reason in ("", "   ", "r" * 301, "line\nbreak"):
        with pytest.raises(InvalidCancelReasonError, match="Invalid cancel reason"):
            payment.cancelled(reason, LATER)


def test_the_audit_snapshot_of_a_payment_holds_what_can_be_compared() -> None:
    payment = _payment(45_050, method=PaymentMethod.TRANSFER)

    assert payment.audit_snapshot() == {
        "method": "transfer",
        "amount_cents": 45_050,
        "paid_at": "2026-12-15T10:00:00+00:00",
        "received_by": str(payment.received_by),
        "cancelled_at": None,
        "cancel_reason": None,
    }
    assert payment.cancelled("Typed twice", LATER).audit_snapshot() == payment.audit_snapshot() | {
        "cancelled_at": "2026-12-15T13:00:00+00:00",
        "cancel_reason": "Typed twice",
    }


def test_the_balance_charges_work_and_storage_and_counts_the_payments_that_stand() -> None:
    balance = Balance.of(195_000, 30_000, [_payment(100_000), _cancelled(70_000), _payment(25_000)])

    assert balance == Balance(work_cents=195_000, storage_cents=30_000, paid_cents=125_000)
    assert (balance.charged_cents, balance.due_cents) == (225_000, 100_000)
    assert Balance.of(0, 0, []) == Balance(work_cents=0, storage_cents=0, paid_cents=0)
    assert Balance.of(10_000, 0, [_payment(15_000)]).due_cents == -5_000


_amounts = st.integers(1, MAX_PAYMENT_CENTS)
_payments = st.lists(st.builds(_payment, _amounts) | st.builds(_cancelled, _amounts), max_size=30)
_charges = st.integers(0, 10**13)


@given(_charges, _charges, _payments)
def test_the_balance_is_whole_cents_that_add_up(work: int, storage: int, payments: list[Payment]) -> None:
    balance = Balance.of(work, storage, payments)
    standing = [payment.amount_cents for payment in payments if not payment.is_cancelled]

    amounts = (balance.work_cents, balance.storage_cents, balance.charged_cents, balance.paid_cents, balance.due_cents)
    assert all(type(amount) is int for amount in amounts)
    assert (balance.work_cents, balance.storage_cents) == (work, storage)
    assert balance.charged_cents == work + storage
    assert balance.paid_cents == sum(standing)
    assert balance.due_cents + balance.paid_cents == balance.charged_cents
    assert (balance.due_cents < 0) == (sum(standing) > work + storage)


@given(_charges, _charges, _payments, _payments)
def test_the_balance_does_not_depend_on_the_order_of_the_payments_and_cancelling_one_gives_its_amount_back(
    work: int, storage: int, first: list[Payment], second: list[Payment]
) -> None:
    together = Balance.of(work, storage, first + second)

    assert together == Balance.of(work, storage, second + first)
    assert together.paid_cents == Balance.of(0, 0, first).paid_cents + Balance.of(0, 0, second).paid_cents
    for index, payment in enumerate(first):
        if not payment.is_cancelled:
            after = [*first[:index], payment.cancelled("Typed twice", LATER), *first[index + 1 :], *second]
            assert Balance.of(work, storage, after).due_cents == together.due_cents + payment.amount_cents
