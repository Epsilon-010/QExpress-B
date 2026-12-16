"""The service order: the reception of a vehicle, as the paper form records it."""

import re
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from app.modules.orders.domain.errors import (
    CancelReasonRequiredError,
    InvalidColorTagError,
    InvalidFuelLevelError,
    InvalidNotesError,
    InvalidOdometerError,
    InvalidPromisedDateError,
    InvalidReceptionDateError,
    InvalidStatusNoteError,
    InvalidTowerError,
    NoticeBeforeFinishedError,
    OrderCancelledError,
    OrderClosedError,
    OrderStatusChangeNotAllowedError,
    PromisedBeforeReceptionError,
    ReceptionInFutureError,
    ReceptionRequestReusedError,
)
from app.modules.orders.domain.moments import in_utc, iso
from app.modules.orders.domain.parties import OrderParties
from app.modules.orders.domain.payment import PaymentMethod
from app.modules.orders.domain.tracking import TrackingLink
from app.shared.domain.text import optional_text, required_text

# Seven digits cover any real odometer and fit the database's integer.
MAX_ODOMETER_KM = 9_999_999
MAX_TOWER_LENGTH = 20
MAX_COLOR_TAG_LENGTH = 20
MAX_NOTES_LENGTH = 2000
MAX_STATUS_NOTE_LENGTH = 300
# The folio is a 32-bit integer in the database.
MAX_FOLIO_NUMBER = 2**31 - 1
# The letter printed before the folio: the order people call G-8 is the folio number 8.
FOLIO_SERIES = "G"
_FOLIO = re.compile(rf"(?:{FOLIO_SERIES}-?)?([0-9]+)", re.IGNORECASE)

AUDIT_ENTITY = "service_order"


class OrderStatus(StrEnum):
    RECEIVED = "received"
    DIAGNOSING = "diagnosing"
    AWAITING_APPROVAL = "awaiting_approval"
    IN_PROGRESS = "in_progress"
    FINISHED = "finished"
    NOTIFIED = "notified"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


CLOSED_STATUSES = frozenset({OrderStatus.DELIVERED, OrderStatus.CANCELLED})
# While the vehicle is being worked on the order goes forward or back between these as the staff says.
_WORKSHOP_STATUSES = frozenset(
    {
        OrderStatus.RECEIVED,
        OrderStatus.DIAGNOSING,
        OrderStatus.AWAITING_APPROVAL,
        OrderStatus.IN_PROGRESS,
        OrderStatus.FINISHED,
    }
)
# The work is over: the customer can be told and the vehicle handed back.
_READY_STATUSES = frozenset({OrderStatus.FINISHED, OrderStatus.NOTIFIED})


def _can_move(current: OrderStatus, target: OrderStatus) -> bool:
    """`notified` is never asked for: an order gets there when a notice is recorded."""
    if current in CLOSED_STATUSES or target is current:
        return False
    if target is OrderStatus.CANCELLED:
        return True
    if target is OrderStatus.DELIVERED:
        return current in _READY_STATUSES
    return current in _WORKSHOP_STATUSES and target in _WORKSHOP_STATUSES


class FuelLevel(StrEnum):
    """The four marks of the fuel gauge on the paper form, stored as they are printed."""

    QUARTER = "1/4"
    HALF = "1/2"
    THREE_QUARTERS = "3/4"
    FULL = "1/1"


def normalize_received_at(moment: datetime, now: datetime) -> datetime:
    received_at = in_utc(moment, InvalidReceptionDateError)
    if received_at > now:
        raise ReceptionInFutureError
    return received_at


def normalize_promised_at(moment: datetime, received_at: datetime) -> datetime:
    promised = in_utc(moment, InvalidPromisedDateError)
    if promised < received_at:
        raise PromisedBeforeReceptionError
    return promised


def normalize_odometer(km: int) -> int:
    if not 0 <= km <= MAX_ODOMETER_KM:
        raise InvalidOdometerError
    return km


def normalize_fuel_level(raw: str) -> FuelLevel | None:
    """Blank means the gauge was not written down."""
    level = raw.strip()
    if not level:
        return None
    try:
        return FuelLevel(level)
    except ValueError:
        raise InvalidFuelLevelError from None


def normalize_tower(raw: str) -> str | None:
    return optional_text(raw, MAX_TOWER_LENGTH, InvalidTowerError)


def normalize_color_tag(raw: str) -> str | None:
    return optional_text(raw, MAX_COLOR_TAG_LENGTH, InvalidColorTagError)


def normalize_notes(raw: str) -> str | None:
    return optional_text(raw, MAX_NOTES_LENGTH, InvalidNotesError)


def status_note(status: OrderStatus, note: str | None) -> str | None:
    """The note of a step of the timeline. Any move may carry one; a cancellation needs it: it is the reason."""
    if note is None:
        if status is OrderStatus.CANCELLED:
            raise CancelReasonRequiredError
        return None
    return required_text(note, MAX_STATUS_NOTE_LENGTH, InvalidStatusNoteError)


@dataclass(frozen=True)
class OrderRequest:
    """How the caller names the request that creates an order, so that sending it twice creates one.

    `fingerprint` tells what was asked: the order changes later, so it cannot tell by itself.
    """

    id: UUID
    fingerprint: str

    def ensure_same(self, stored: Self | None) -> None:
        """Refuse this request when the one already stored with its id asked for something else."""
        if stored != self:
            raise ReceptionRequestReusedError


@dataclass(frozen=True)
class ServiceOrder:
    """`tracking` is the private link of the customer, once the staff has generated one.

    `closed_with` is the customer and the vehicle as they were when the order was delivered or cancelled.
    `request` is what created the order, when its caller named it.
    """

    id: UUID
    folio_number: int
    customer_id: UUID
    vehicle_id: UUID
    advisor_id: UUID
    status: OrderStatus
    received_at: datetime
    promised_at: datetime | None
    delivered_at: datetime | None
    odometer_km: int | None
    fuel_level: FuelLevel | None
    tower: str | None
    color_tag: str | None
    notify_phone: str | None
    notes: str | None
    payment_method: PaymentMethod | None
    created_at: datetime
    tracking: TrackingLink | None = None
    closed_with: OrderParties | None = None
    request: OrderRequest | None = None

    @property
    def is_closed(self) -> bool:
        return self.status in CLOSED_STATUSES

    def ensure_editable(self) -> None:
        if self.is_closed:
            raise OrderClosedError

    def ensure_takes_payments(self) -> None:
        """A delivered order still takes what is owed; a cancelled one takes nothing."""
        if self.status is OrderStatus.CANCELLED:
            raise OrderCancelledError

    @property
    def is_charged(self) -> bool:
        """A cancelled order charges neither its work nor its storage: whatever was paid is owed back."""
        return self.status is not OrderStatus.CANCELLED

    @property
    def has_final_price(self) -> bool:
        """From the end of the work on, what is owed is known; before that a payment is an advance."""
        return self.status in _READY_STATUSES or self.status is OrderStatus.DELIVERED

    def moved_to(self, status: OrderStatus, now: datetime) -> Self:
        """The order in its new status. Delivering it dates the delivery."""
        if not _can_move(self.status, status):
            raise OrderStatusChangeNotAllowedError
        return replace(self, status=status, delivered_at=now if status is OrderStatus.DELIVERED else self.delivered_at)

    def notified(self) -> Self:
        """The order once the customer was told: a finished one becomes notified, a notified one stays."""
        if self.status not in _READY_STATUSES:
            raise NoticeBeforeFinishedError
        return replace(self, status=OrderStatus.NOTIFIED)

    def without_notices(self) -> Self:
        """The order once no notice stands: a notified one is only finished again, any other stays."""
        return replace(self, status=OrderStatus.FINISHED) if self.status is OrderStatus.NOTIFIED else self

    def tracking_snapshot(self) -> dict[str, object]:
        """What the audit trail tells of the link: when it was generated. The token opens the order, so it stays out."""
        return {"tracking_token_created_at": None if self.tracking is None else iso(self.tracking.created_at)}

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares."""
        return {
            "folio_number": self.folio_number,
            "customer_id": str(self.customer_id),
            "vehicle_id": str(self.vehicle_id),
            "advisor_id": str(self.advisor_id),
            "status": self.status.value,
            "received_at": iso(self.received_at),
            "promised_at": iso(self.promised_at),
            "delivered_at": iso(self.delivered_at),
            "odometer_km": self.odometer_km,
            "fuel_level": None if self.fuel_level is None else self.fuel_level.value,
            "tower": self.tower,
            "color_tag": self.color_tag,
            "notify_phone": self.notify_phone,
            "notes": self.notes,
            "payment_method": None if self.payment_method is None else self.payment_method.value,
        }


@dataclass(frozen=True)
class StatusChange:
    """One step of the timeline of an order. The first one has no previous status."""

    id: UUID
    order_id: UUID
    from_status: OrderStatus | None
    to_status: OrderStatus
    changed_by: UUID
    changed_at: datetime
    note: str | None


@dataclass(frozen=True)
class OrderSearch:
    """What the search box of the listing holds: free text that may also be a folio, as "8" or as "G-8"."""

    text: str
    folio_number: int | None

    @classmethod
    def parse(cls, raw: str | None) -> Self | None:
        """Blank text is no search at all."""
        text = (raw or "").strip()
        if not text:
            return None
        written = _FOLIO.fullmatch(text)
        number = int(written[1]) if written else 0
        return cls(text=text, folio_number=number if 0 < number <= MAX_FOLIO_NUMBER else None)


@dataclass(frozen=True)
class OrderMatch:
    """A search already resolved: the order has that folio, or one of those customers or vehicles.

    A closed order is looked for by the customer and the vehicle it kept, which are the ones it shows:
    `name` is part of the name of that customer, ignoring case, and `plates` part of those plates.
    """

    folio_number: int | None
    customer_ids: frozenset[UUID]
    vehicle_ids: frozenset[UUID]
    name: str | None = None
    plates: str | None = None

    def matches(self, order: ServiceOrder) -> bool:
        if self.folio_number is not None and order.folio_number == self.folio_number:
            return True
        if order.closed_with is None:
            return order.customer_id in self.customer_ids or order.vehicle_id in self.vehicle_ids
        kept = order.closed_with
        return (self.name is not None and self.name.lower() in kept.customer.name.lower()) or (
            self.plates is not None and self.plates in (kept.vehicle.plates or "")
        )


@dataclass(frozen=True)
class OrderQuery:
    """Filters of a listing; an order has to pass every one that is set."""

    status: OrderStatus | None = None
    customer_id: UUID | None = None
    vehicle_id: UUID | None = None
    match: OrderMatch | None = None

    def accepts(self, order: ServiceOrder) -> bool:
        return (
            (self.status is None or order.status is self.status)
            and (self.customer_id is None or order.customer_id == self.customer_id)
            and (self.vehicle_id is None or order.vehicle_id == self.vehicle_id)
            and (self.match is None or self.match.matches(order))
        )
