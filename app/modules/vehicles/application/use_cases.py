"""Use cases of the vehicles catalog. Admin and staff reach all of them."""

from collections.abc import Collection
from dataclasses import dataclass, field, replace
from uuid import UUID, uuid4

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditAction
from app.modules.vehicles.domain.errors import OwnerOfReceivedVehicleError, VehicleNotFoundError
from app.modules.vehicles.domain.ports import CustomerDirectory, OpenOrders, VehicleRepository
from app.modules.vehicles.domain.vehicle import (
    AUDIT_ENTITY,
    Vehicle,
    VehicleSearch,
    normalize_brand,
    normalize_color,
    normalize_engine_number,
    normalize_model,
    normalize_plates,
    normalize_type,
    normalize_vin,
)
from app.shared.application.fields import changed, given
from app.shared.application.unit_of_work import UnitOfWork
from app.shared.domain.clock import Clock, utc_now
from app.shared.domain.pagination import Page


@dataclass(frozen=True)
class NewVehicle:
    """A vehicle to register, whoever its owner is."""

    brand: str
    model: str
    type: str | None = None
    color: str | None = None
    plates: str | None = None
    vin: str | None = None
    engine_number: str | None = None


@dataclass(frozen=True)
class CreateVehicleCommand(NewVehicle):
    customer_id: UUID = field(kw_only=True)


@dataclass(frozen=True)
class UpdateVehicleCommand:
    """`None` leaves a field as it is; blank text clears any field but the brand and the model."""

    customer_id: UUID | None = None
    brand: str | None = None
    model: str | None = None
    type: str | None = None
    color: str | None = None
    plates: str | None = None
    vin: str | None = None
    engine_number: str | None = None


class VehicleRegistrar:
    """Registers a vehicle inside the transaction of whoever asks, who commits it with the rest of its work."""

    def __init__(
        self,
        vehicles: VehicleRepository,
        customers: CustomerDirectory,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._vehicles = vehicles
        self._customers = customers
        self._audit = audit
        self._clock = clock

    def register(self, actor_id: UUID, customer_id: UUID, command: NewVehicle) -> Vehicle:
        vehicle = Vehicle(
            id=uuid4(),
            customer_id=customer_id,
            brand=normalize_brand(command.brand),
            model=normalize_model(command.model),
            type=given(command.type, normalize_type),
            color=given(command.color, normalize_color),
            plates=given(command.plates, normalize_plates),
            vin=given(command.vin, normalize_vin),
            engine_number=given(command.engine_number, normalize_engine_number),
            created_at=self._clock(),
        )
        self._customers.ensure_exists(customer_id)
        self._vehicles.add(vehicle)
        self._audit.record(
            actor_id=actor_id,
            action=AuditAction.CREATE,
            entity_type=AUDIT_ENTITY,
            entity_id=vehicle.id,
            after=vehicle.audit_snapshot(),
        )
        return vehicle


class CreateVehicle:
    def __init__(
        self,
        uow: UnitOfWork,
        vehicles: VehicleRepository,
        customers: CustomerDirectory,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._registrar = VehicleRegistrar(vehicles, customers, audit, clock)

    def __call__(self, actor_id: UUID, command: CreateVehicleCommand) -> Vehicle:
        with self._uow:
            vehicle = self._registrar.register(actor_id, command.customer_id, command)
            self._uow.commit()
        return vehicle


class ListVehicles:
    def __init__(self, vehicles: VehicleRepository) -> None:
        self._vehicles = vehicles

    def __call__(self, *, customer_id: UUID | None, q: str | None, limit: int, after: UUID | None) -> Page[Vehicle]:
        return self._vehicles.search(customer_id, VehicleSearch.parse(q), limit, after)


class GetVehicle:
    def __init__(self, vehicles: VehicleRepository) -> None:
        self._vehicles = vehicles

    def __call__(self, vehicle_id: UUID) -> Vehicle:
        vehicle = self._vehicles.get(vehicle_id)
        if vehicle is None:
            raise VehicleNotFoundError
        return vehicle


class UpdateVehicle:
    """Corrects a vehicle or gives it another owner, who cannot change while the vehicle has an open order."""

    def __init__(
        self,
        uow: UnitOfWork,
        vehicles: VehicleRepository,
        customers: CustomerDirectory,
        orders: OpenOrders,
        audit: AuditTrail,
    ) -> None:
        self._uow = uow
        self._vehicles = vehicles
        self._customers = customers
        self._orders = orders
        self._audit = audit

    def __call__(self, actor_id: UUID, vehicle_id: UUID, command: UpdateVehicleCommand) -> Vehicle:
        with self._uow:
            current = self._vehicles.get_for_update(vehicle_id)
            if current is None:
                raise VehicleNotFoundError
            updated = replace(
                current,
                customer_id=current.customer_id if command.customer_id is None else command.customer_id,
                brand=changed(command.brand, current.brand, normalize_brand),
                model=changed(command.model, current.model, normalize_model),
                type=changed(command.type, current.type, normalize_type),
                color=changed(command.color, current.color, normalize_color),
                plates=changed(command.plates, current.plates, normalize_plates),
                vin=changed(command.vin, current.vin, normalize_vin),
                engine_number=changed(command.engine_number, current.engine_number, normalize_engine_number),
            )
            if updated.customer_id != current.customer_id:
                self._customers.ensure_exists(updated.customer_id)
                # Asked once the vehicle is locked: an order being created has locked it too.
                if self._orders.has_open_order(vehicle_id):
                    raise OwnerOfReceivedVehicleError
            if updated != current:
                self._vehicles.update(updated)
                self._audit.record(
                    actor_id=actor_id,
                    action=AuditAction.UPDATE,
                    entity_type=AUDIT_ENTITY,
                    entity_id=vehicle_id,
                    before=current.audit_snapshot(),
                    after=updated.audit_snapshot(),
                )
                self._uow.commit()
        return updated


class VehicleLookup:
    """Read access other modules use to refer to a vehicle (the orders module, for the vehicle received)."""

    def __init__(self, vehicles: VehicleRepository) -> None:
        self._vehicles = vehicles

    def find_for_update(self, vehicle_id: UUID) -> Vehicle | None:
        """The vehicle, locked until the transaction ends, so that its owner cannot change meanwhile."""
        return self._vehicles.get_for_update(vehicle_id)

    def find_many(self, vehicle_ids: Collection[UUID]) -> list[Vehicle]:
        return self._vehicles.get_many(vehicle_ids)

    def ids_with_plates(self, text: str) -> list[UUID]:
        """The vehicles whose plates contain the text, typed with or without spaces and dashes."""
        search = VehicleSearch.parse(text)
        return self._vehicles.ids_with_plates(search.code) if search and search.code else []
