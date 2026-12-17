"""The reception of a vehicle that may not be registered yet, nor its owner."""

import hashlib
import json
from dataclasses import asdict, dataclass
from uuid import UUID

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditAction
from app.modules.customers.application.use_cases import CreateCustomerCommand, CustomerRegistrar
from app.modules.orders.application.opening import OrderOpening, Reception
from app.modules.orders.application.use_cases import OrderDetail, OrderDetails
from app.modules.orders.domain.inventory import (
    INVENTORY_AUDIT_ENTITY,
    InventoryAnswer,
    build_inventory,
    inventory_snapshot,
)
from app.modules.orders.domain.order import OrderRequest, ServiceOrder
from app.modules.orders.domain.ports import InventoryCatalog, OrderRepository
from app.modules.vehicles.application.use_cases import NewVehicle, VehicleRegistrar
from app.shared.application.unit_of_work import UnitOfWork


@dataclass(frozen=True)
class ReceiveVehicleCommand:
    """The customer and the vehicle are the id of a registered one or the data of a new one.

    `request_id` makes it safe to send the same reception again. `inventory` is the yes/no inventory
    of the vehicle as it arrives, with the rules of replacing the inventory of an order.
    """

    request_id: UUID
    customer: UUID | CreateCustomerCommand
    vehicle: UUID | NewVehicle
    reception: Reception
    inventory: tuple[InventoryAnswer, ...] = ()

    def request_of(self, actor_id: UUID) -> OrderRequest:
        asked_for = asdict(self) | {"actor_id": actor_id}
        # Left out when empty, so a reception stored before the inventory came here keeps its fingerprint.
        if not self.inventory:
            del asked_for["inventory"]
        asked = json.dumps(asked_for, default=str, sort_keys=True)
        return OrderRequest(id=self.request_id, fingerprint=hashlib.sha256(asked.encode()).hexdigest())


class ReceiveVehicle:
    """Registers what is new and opens the order in one transaction: all of it is stored or none is."""

    def __init__(  # noqa: PLR0913, PLR0917 - one collaborator per thing a reception touches
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        opening: OrderOpening,
        customers: CustomerRegistrar,
        vehicles: VehicleRegistrar,
        details: OrderDetails,
        catalog: InventoryCatalog,
        audit: AuditTrail,
    ) -> None:
        self._uow = uow
        self._catalog = catalog
        self._audit = audit
        self._orders = orders
        self._opening = opening
        self._customers = customers
        self._vehicles = vehicles
        self._details = details

    def __call__(self, actor_id: UUID, command: ReceiveVehicleCommand) -> OrderDetail:
        request = command.request_of(actor_id)
        with self._uow:
            # Before anything else: a repeated request succeeds even if its vehicle is in the workshop by now.
            taken = self._orders.find_by_request(request.id)
            if taken is not None:
                request.ensure_same(taken.request)
                return self._details(taken)
            customer_id = self._customer_id(actor_id, command.customer)
            vehicle_id = self._vehicle_id(actor_id, customer_id, command.vehicle)
            order = self._opening.open(actor_id, customer_id, vehicle_id, command.reception, request)
            self._store_inventory(actor_id, order, command.inventory)
            self._uow.commit()
        return self._details(order)

    def _store_inventory(self, actor_id: UUID, order: ServiceOrder, answers: tuple[InventoryAnswer, ...]) -> None:
        if not answers:
            return
        items = build_inventory(order.id, answers, self._catalog.list_active())
        self._orders.replace_inventory(order.id, items)
        self._audit.record(
            actor_id=actor_id,
            action=AuditAction.CREATE,
            entity_type=INVENTORY_AUDIT_ENTITY,
            entity_id=order.id,
            after=inventory_snapshot(items),
            order_id=order.id,
        )

    def _customer_id(self, actor_id: UUID, customer: UUID | CreateCustomerCommand) -> UUID:
        return customer if isinstance(customer, UUID) else self._customers.register(actor_id, customer).id

    def _vehicle_id(self, actor_id: UUID, customer_id: UUID, vehicle: UUID | NewVehicle) -> UUID:
        if isinstance(vehicle, UUID):
            return vehicle
        return self._vehicles.register(actor_id, customer_id, vehicle).id
