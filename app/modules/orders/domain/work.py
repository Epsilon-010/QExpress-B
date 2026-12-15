"""The requested work of an order: labor, parts and work done in other workshops, with their totals."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from app.modules.orders.domain.errors import (
    CancelReasonNotExpectedError,
    CancelReasonRequiredError,
    InvalidCancelReasonError,
    InvalidQuantityError,
    InvalidUnitPriceError,
    InvalidWorkDescriptionError,
    TooManyWorkItemsError,
    UnfinishedWorkError,
    WorkItemClosedError,
    WorkStatusChangeNotAllowedError,
)
from app.shared.domain.errors import InvalidValueError
from app.shared.domain.text import required_text

# Far more than a repair needs; a bound keeps an order from growing without end.
MAX_WORK_ITEMS = 200
MAX_WORK_DESCRIPTION_LENGTH = 300
MAX_CANCEL_REASON_LENGTH = 300
MAX_QUANTITY = 9999
# Money is whole cents. The limit is 999,999.99 and fits the database's integer.
MAX_UNIT_PRICE_CENTS = 99_999_999

WORK_ITEM_AUDIT_ENTITY = "order_work_item"


class WorkKind(StrEnum):
    """The three totals of the paper form: labor (M.O.), parts (Ref.) and other workshops (T.O.T.)."""

    LABOR = "labor"
    PART = "part"
    OUTSOURCED = "outsourced"


class WorkStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    CANCELLED = "cancelled"


# Work moves forward, except that finished work can be taken up again. What is cancelled stays that way.
_NEXT_STATUSES: dict[WorkStatus, frozenset[WorkStatus]] = {
    WorkStatus.PENDING: frozenset({WorkStatus.IN_PROGRESS, WorkStatus.DONE, WorkStatus.CANCELLED}),
    WorkStatus.IN_PROGRESS: frozenset({WorkStatus.DONE, WorkStatus.CANCELLED}),
    WorkStatus.DONE: frozenset({WorkStatus.IN_PROGRESS, WorkStatus.CANCELLED}),
    WorkStatus.CANCELLED: frozenset(),
}
# What was agreed on finished work does not change under it: it is reopened first.
_EDITABLE_STATUSES = frozenset({WorkStatus.PENDING, WorkStatus.IN_PROGRESS})


def normalize_work_description(raw: str) -> str:
    return required_text(raw, MAX_WORK_DESCRIPTION_LENGTH, InvalidWorkDescriptionError)


def normalize_cancel_reason(raw: str) -> str:
    return required_text(raw, MAX_CANCEL_REASON_LENGTH, InvalidCancelReasonError)


def whole_number(value: int, lowest: int, highest: int, error: type[InvalidValueError]) -> int:
    # `True` is an `int` in Python and `10.0 == 10`: only a real whole number is taken.
    if type(value) is not int or not lowest <= value <= highest:
        raise error
    return value


def normalize_quantity(value: int) -> int:
    return whole_number(value, 1, MAX_QUANTITY, InvalidQuantityError)


def normalize_unit_price(cents: int) -> int:
    return whole_number(cents, 0, MAX_UNIT_PRICE_CENTS, InvalidUnitPriceError)


def ensure_room_for_another_work_item(held: int) -> None:
    """`held` is how many work items the order has now, cancelled ones included."""
    if held >= MAX_WORK_ITEMS:
        raise TooManyWorkItemsError


@dataclass(frozen=True)
class WorkItem:
    """One line of the requested work. `position` is its place in the order: 1, 2, 3..."""

    id: UUID
    order_id: UUID
    kind: WorkKind
    description: str
    quantity: int
    unit_price_cents: int
    status: WorkStatus
    worker_id: UUID | None
    position: int
    cancel_reason: str | None
    created_at: datetime

    @property
    def total_cents(self) -> int:
        return self.quantity * self.unit_price_cents

    def ensure_editable(self) -> None:
        if self.status not in _EDITABLE_STATUSES:
            raise WorkItemClosedError

    def moved_to(self, status: WorkStatus, reason: str | None) -> Self:
        """The item in its new status. Whether the move is allowed is told before anything about the reason."""
        if status not in _NEXT_STATUSES[self.status]:
            raise WorkStatusChangeNotAllowedError
        if status is WorkStatus.CANCELLED:
            if reason is None:
                raise CancelReasonRequiredError
            return replace(self, status=status, cancel_reason=normalize_cancel_reason(reason))
        if reason is not None:
            raise CancelReasonNotExpectedError
        return replace(self, status=status)

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares."""
        return {
            "kind": self.kind.value,
            "description": self.description,
            "quantity": self.quantity,
            "unit_price_cents": self.unit_price_cents,
            "status": self.status.value,
            "worker_id": None if self.worker_id is None else str(self.worker_id),
            "position": self.position,
            "cancel_reason": self.cancel_reason,
        }


def ensure_work_is_over(items: Iterable[WorkItem]) -> None:
    """A vehicle leaves with every item of its work either done or cancelled."""
    if any(item.status in {WorkStatus.PENDING, WorkStatus.IN_PROGRESS} for item in items):
        raise UnfinishedWorkError


@dataclass(frozen=True)
class WorkTotals:
    """The three totals of the paper form, in cents. They are computed from the items, never stored."""

    parts_cents: int
    labor_cents: int
    outsourced_cents: int

    @property
    def total_cents(self) -> int:
        return self.parts_cents + self.labor_cents + self.outsourced_cents

    @classmethod
    def of(cls, items: Iterable[WorkItem]) -> Self:
        """Cancelled items do not count."""
        by_kind = dict.fromkeys(WorkKind, 0)
        for item in items:
            if item.status is not WorkStatus.CANCELLED:
                by_kind[item.kind] += item.total_cents
        return cls(
            parts_cents=by_kind[WorkKind.PART],
            labor_cents=by_kind[WorkKind.LABOR],
            outsourced_cents=by_kind[WorkKind.OUTSOURCED],
        )
