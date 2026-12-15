"""An order as the holder of its private link sees it.

Only what is listed here reaches the public page. Money, notes, reasons, phones, ids and the names of
the customer, the staff and the workers have no field on purpose: adding one publishes it.
"""

from dataclasses import dataclass
from datetime import datetime

from app.modules.orders.domain.damage import DamageType, DamageView
from app.modules.orders.domain.order import OrderStatus
from app.modules.orders.domain.work import WorkStatus


@dataclass(frozen=True)
class TrackedVehicle:
    brand: str
    model: str
    color: str | None
    plates: str | None


@dataclass(frozen=True)
class TrackedWork:
    description: str
    status: WorkStatus


@dataclass(frozen=True)
class TrackedDamage:
    view: DamageView
    x: float
    y: float
    damage_type: DamageType


@dataclass(frozen=True)
class TrackedStep:
    status: OrderStatus
    changed_at: datetime


@dataclass(frozen=True)
class TrackedOrder:
    """`work` goes by position; `damage` and `timeline` go oldest first."""

    folio_number: int
    status: OrderStatus
    received_at: datetime
    promised_at: datetime | None
    delivered_at: datetime | None
    vehicle: TrackedVehicle
    work: list[TrackedWork]
    damage: list[TrackedDamage]
    timeline: list[TrackedStep]
