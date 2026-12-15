"""The payments of an order and what is still owed. Money is whole cents."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from app.modules.orders.domain.errors import (
    InvalidPaymentAmountError,
    InvalidPaymentDateError,
    InvalidPaymentMethodError,
    PaymentAlreadyCancelledError,
    PaymentInFutureError,
    TooManyPaymentsError,
)
from app.modules.orders.domain.moments import in_utc, iso
from app.modules.orders.domain.work import normalize_cancel_reason, whole_number

# Far more than an order is paid in; a bound keeps an order from growing without end.
MAX_PAYMENTS = 100
# 99,999,999.99: more than any order adds up to with its storage, and it needs a 64-bit column.
MAX_PAYMENT_CENTS = 9_999_999_999

PAYMENT_AUDIT_ENTITY = "payment"


class PaymentMethod(StrEnum):
    CASH = "cash"
    CARD = "card"
    TRANSFER = "transfer"
    OTHER = "other"


def normalize_payment_method(raw: str) -> PaymentMethod | None:
    """Blank means the form of payment was not written down."""
    method = raw.strip()
    if not method:
        return None
    try:
        return PaymentMethod(method)
    except ValueError:
        raise InvalidPaymentMethodError from None


def normalize_amount(cents: int) -> int:
    return whole_number(cents, 1, MAX_PAYMENT_CENTS, InvalidPaymentAmountError)


def normalize_paid_at(moment: datetime, now: datetime) -> datetime:
    paid_at = in_utc(moment, InvalidPaymentDateError)
    if paid_at > now:
        raise PaymentInFutureError
    return paid_at


def ensure_room_for_another_payment(held: int) -> None:
    """`held` is how many payments the order has now, cancelled ones included."""
    if held >= MAX_PAYMENTS:
        raise TooManyPaymentsError


@dataclass(frozen=True)
class Payment:
    """Money received for an order. It is never deleted: a mistake is cancelled with a reason."""

    id: UUID
    order_id: UUID
    method: PaymentMethod
    amount_cents: int
    paid_at: datetime
    received_by: UUID
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None

    def cancelled(self, reason: str, now: datetime) -> Self:
        """The payment, cancelled. What it is comes before anything about the reason."""
        if self.is_cancelled:
            raise PaymentAlreadyCancelledError
        return replace(self, cancelled_at=now, cancel_reason=normalize_cancel_reason(reason))

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares."""
        return {
            "method": self.method.value,
            "amount_cents": self.amount_cents,
            "paid_at": iso(self.paid_at),
            "received_by": str(self.received_by),
            "cancelled_at": iso(self.cancelled_at),
            "cancel_reason": self.cancel_reason,
        }


@dataclass(frozen=True)
class Balance:
    """What an order costs and what was paid, in cents. Computed on every read, never stored."""

    work_cents: int
    storage_cents: int
    paid_cents: int

    @property
    def charged_cents(self) -> int:
        return self.work_cents + self.storage_cents

    @property
    def due_cents(self) -> int:
        """Negative when the customer paid more than the order costs."""
        return self.charged_cents - self.paid_cents

    @classmethod
    def of(cls, work_cents: int, storage_cents: int, payments: Iterable[Payment]) -> Self:
        """Cancelled payments do not count."""
        paid = sum(payment.amount_cents for payment in payments if not payment.is_cancelled)
        return cls(work_cents=work_cents, storage_cents=storage_cents, paid_cents=paid)
