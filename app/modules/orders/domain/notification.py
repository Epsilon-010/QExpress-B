"""Telling the customer the vehicle is ready, and the storage charged when it is not picked up."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Self
from uuid import UUID

from app.modules.orders.domain.errors import (
    InvalidNoticeDateError,
    NoticeOutsideStayError,
    NotificationAlreadyCancelledError,
    TooManyNotificationsError,
)
from app.modules.orders.domain.moments import in_utc, iso
from app.modules.orders.domain.order import OrderStatus, ServiceOrder, StatusChange
from app.modules.orders.domain.work import normalize_cancel_reason

# Far more calls than a vehicle needs; a bound keeps an order from growing without end.
MAX_NOTIFICATIONS = 50
# The rule printed on the paper form: three days to pick the vehicle up after the notice, then a
# fee for each day. Changing it is a change of code with its test.
STORAGE_FREE_DAYS = 3
STORAGE_FEE_PER_DAY_CENTS = 15_000

NOTIFICATION_AUDIT_ENTITY = "order_notification"

_DAY = timedelta(days=1)


class NotificationChannel(StrEnum):
    CALL = "call"
    MESSAGE = "message"


def normalize_notified_at(moment: datetime, received_at: datetime, now: datetime) -> datetime:
    """A notice is given while the vehicle is in the workshop: not before it arrived nor in the future."""
    notified_at = in_utc(moment, InvalidNoticeDateError)
    if not received_at <= notified_at <= now:
        raise NoticeOutsideStayError
    return notified_at


def ensure_room_for_another_notice(held: int) -> None:
    """`held` is how many notices the order has now, cancelled ones included."""
    if held >= MAX_NOTIFICATIONS:
        raise TooManyNotificationsError


@dataclass(frozen=True)
class OrderNotification:
    """One notice to the customer: how, to which phone, when and by whom.

    It is never deleted: a mistake is cancelled with a reason.
    """

    id: UUID
    order_id: UUID
    channel: NotificationChannel
    phone: str
    notified_at: datetime
    notified_by: UUID
    created_at: datetime
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None

    def cancelled(self, reason: str, now: datetime) -> Self:
        """The notice, cancelled. What it is comes before anything about the reason."""
        if self.is_cancelled:
            raise NotificationAlreadyCancelledError
        return replace(self, cancelled_at=now, cancel_reason=normalize_cancel_reason(reason))

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares."""
        return {
            "channel": self.channel.value,
            "phone": self.phone,
            "notified_at": iso(self.notified_at),
            "notified_by": str(self.notified_by),
            "cancelled_at": iso(self.cancelled_at),
            "cancel_reason": self.cancel_reason,
        }


def first_notice_date(notices: Iterable[OrderNotification]) -> datetime | None:
    """When the customer was first told, whenever the later notices were given. Cancelled notices do not count."""
    return min((notice.notified_at for notice in notices if not notice.is_cancelled), default=None)


@dataclass(frozen=True)
class StorageCharge:
    """The storage of a vehicle that was not picked up. Computed on every read, never stored."""

    free_until: datetime | None
    days_charged: int
    fee_cents: int


def storage_charge(first_notice: datetime | None, until: datetime) -> StorageCharge:
    """What storing the vehicle costs from its first notice up to `until`.

    The free days follow the first notice; after them every day that starts is charged whole.
    """
    if first_notice is None:
        return StorageCharge(free_until=None, days_charged=0, fee_cents=0)
    free_until = first_notice + timedelta(days=STORAGE_FREE_DAYS)
    # Whole days rounded up, with integers only: a day that starts is a day charged.
    days = max(0, -((free_until - until) // _DAY))
    return StorageCharge(free_until=free_until, days_charged=days, fee_cents=days * STORAGE_FEE_PER_DAY_CENTS)


def storage_end(order: ServiceOrder, history: Iterable[StatusChange], now: datetime) -> datetime:
    """Until when the storage counts: the delivery, the cancellation or, for a vehicle still there, now."""
    if order.status is OrderStatus.DELIVERED and order.delivered_at is not None:
        return order.delivered_at
    if order.status is OrderStatus.CANCELLED:
        cancellations = [change.changed_at for change in history if change.to_status is OrderStatus.CANCELLED]
        if cancellations:
            return max(cancellations)
    return now
