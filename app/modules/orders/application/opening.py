"""The creation of an order, shared by the use cases that receive a vehicle."""

from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditAction
from app.modules.orders.domain.errors import VehicleAlreadyReceivedError, VehicleOfAnotherCustomerError
from app.modules.orders.domain.order import (
    AUDIT_ENTITY,
    OrderRequest,
    OrderStatus,
    ServiceOrder,
    StatusChange,
    normalize_color_tag,
    normalize_fuel_level,
    normalize_notes,
    normalize_odometer,
    normalize_promised_at,
    normalize_received_at,
    normalize_tower,
)
from app.modules.orders.domain.payment import normalize_payment_method
from app.modules.orders.domain.ports import CustomerDirectory, OrderRepository, VehicleDirectory
from app.modules.vehicles.domain.errors import VehicleNotFoundError
from app.shared.application.fields import given
from app.shared.domain.clock import Clock, utc_now
from app.shared.domain.phone import normalize_optional_phone


@dataclass(frozen=True)
class Reception:
    """How the vehicle arrives. The reception date is now when it is not given."""

    received_at: datetime | None = None
    promised_at: datetime | None = None
    odometer_km: int | None = None
    fuel_level: str | None = None
    tower: str | None = None
    color_tag: str | None = None
    notify_phone: str | None = None
    notes: str | None = None
    payment_method: str | None = None


class OrderOpening:
    """Creates an order inside the transaction of whoever asks, who commits it with the rest of its work."""

    def __init__(
        self,
        orders: OrderRepository,
        customers: CustomerDirectory,
        vehicles: VehicleDirectory,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._orders = orders
        self._customers = customers
        self._vehicles = vehicles
        self._audit = audit
        self._clock = clock

    def _ensure_can_be_received(self, customer_id: UUID, vehicle_id: UUID) -> None:
        """The vehicle is the customer's and is not in the workshop already.

        Its row stays locked until the order is stored, so a change of owner and another order for it
        wait and then see this one. The vehicle is always locked before the folio, and nobody who
        holds the folio or a customer asks for a vehicle: no two requests can wait for each other.
        """
        self._customers.ensure_exists(customer_id)
        vehicle = self._vehicles.find_for_update(vehicle_id)
        if vehicle is None:
            raise VehicleNotFoundError
        if vehicle.customer_id != customer_id:
            raise VehicleOfAnotherCustomerError
        if self._orders.has_open_order(vehicle_id):
            raise VehicleAlreadyReceivedError

    def open(
        self,
        actor_id: UUID,
        customer_id: UUID,
        vehicle_id: UUID,
        reception: Reception,
        request: OrderRequest | None = None,
    ) -> ServiceOrder:
        """The new order: whoever asks is the advisor and it starts as received."""
        now = self._clock()
        received_at = now if reception.received_at is None else normalize_received_at(reception.received_at, now)
        draft = ServiceOrder(
            id=uuid4(),
            folio_number=0,
            customer_id=customer_id,
            vehicle_id=vehicle_id,
            advisor_id=actor_id,
            status=OrderStatus.RECEIVED,
            received_at=received_at,
            promised_at=given(reception.promised_at, lambda moment: normalize_promised_at(moment, received_at)),
            delivered_at=None,
            odometer_km=given(reception.odometer_km, normalize_odometer),
            fuel_level=given(reception.fuel_level, normalize_fuel_level),
            tower=given(reception.tower, normalize_tower),
            color_tag=given(reception.color_tag, normalize_color_tag),
            notify_phone=given(reception.notify_phone, normalize_optional_phone),
            notes=given(reception.notes, normalize_notes),
            payment_method=given(reception.payment_method, normalize_payment_method),
            created_at=now,
            request=request,
        )
        self._ensure_can_be_received(customer_id, vehicle_id)
        # Asked last: from here to the commit no other order can be created.
        order = replace(draft, folio_number=self._orders.next_folio_number())
        self._orders.add(order)
        self._orders.add_status_change(
            StatusChange(
                id=uuid4(),
                order_id=order.id,
                from_status=None,
                to_status=order.status,
                changed_by=actor_id,
                changed_at=order.received_at,
                note=None,
            )
        )
        self._audit.record(
            actor_id=actor_id,
            action=AuditAction.CREATE,
            entity_type=AUDIT_ENTITY,
            entity_id=order.id,
            after=order.audit_snapshot(),
            order_id=order.id,
        )
        return order
