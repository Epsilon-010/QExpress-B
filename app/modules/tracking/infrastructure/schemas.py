"""What the public page receives. It shares no shape with the internal order on purpose."""

from datetime import datetime
from typing import Self

from pydantic import BaseModel

from app.modules.orders.domain.damage import DamageType, DamageView
from app.modules.orders.domain.order import OrderStatus
from app.modules.orders.domain.tracked_order import TrackedOrder
from app.modules.orders.domain.work import WorkStatus


class TrackedVehicleOut(BaseModel):
    brand: str
    model: str
    color: str | None
    plates: str | None


class TrackedWorkOut(BaseModel):
    description: str
    status: WorkStatus


class TrackedDamageOut(BaseModel):
    """A damage the vehicle already had. `x` and `y` are its position on the view, from 0 to 1."""

    view: DamageView
    x: float
    y: float
    damage_type: DamageType


class TrackedStepOut(BaseModel):
    status: OrderStatus
    changed_at: datetime


class TrackedOrderOut(BaseModel):
    """The state of one order for its customer: no prices, payments, notes, ids or names of people."""

    folio_number: int
    status: OrderStatus
    received_at: datetime
    promised_at: datetime | None
    delivered_at: datetime | None
    vehicle: TrackedVehicleOut
    work: list[TrackedWorkOut]
    damage: list[TrackedDamageOut]
    timeline: list[TrackedStepOut]

    @classmethod
    def from_domain(cls, order: TrackedOrder) -> Self:
        vehicle = order.vehicle
        return cls(
            folio_number=order.folio_number,
            status=order.status,
            received_at=order.received_at,
            promised_at=order.promised_at,
            delivered_at=order.delivered_at,
            vehicle=TrackedVehicleOut(
                brand=vehicle.brand, model=vehicle.model, color=vehicle.color, plates=vehicle.plates
            ),
            work=[TrackedWorkOut(description=work.description, status=work.status) for work in order.work],
            damage=[
                TrackedDamageOut(view=mark.view, x=mark.x, y=mark.y, damage_type=mark.damage_type)
                for mark in order.damage
            ],
            timeline=[TrackedStepOut(status=step.status, changed_at=step.changed_at) for step in order.timeline],
        )
