from collections.abc import Callable, Collection, Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from app.modules.audit.domain.references import CUSTOMER, INVENTORY_CONCEPT, USER, VEHICLE, WORKER
from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.orders.application.use_cases import OrderLookup
from app.modules.orders.infrastructure.repository import SqlAlchemyInventoryCatalog, SqlAlchemyOrderRepository
from app.modules.users.application.use_cases import UserLookup
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.modules.vehicles.application.use_cases import VehicleLookup
from app.modules.vehicles.domain.vehicle import Vehicle
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from app.modules.workers.application.use_cases import WorkerLookup
from app.modules.workers.infrastructure.repository import SqlAlchemyWorkerRepository


def _vehicle_name(vehicle: Vehicle) -> str:
    name = f"{vehicle.brand} {vehicle.model}"
    return f"{name} ({vehicle.plates})" if vehicle.plates else name


class ModuleDirectory:
    """Names records through the application layer of the module that owns them, never by reading their tables."""

    def __init__(self, session: Session) -> None:
        self._orders = OrderLookup(SqlAlchemyOrderRepository(session), SqlAlchemyInventoryCatalog(session))
        users = UserLookup(SqlAlchemyUserRepository(session))
        customers = CustomerLookup(SqlAlchemyCustomerRepository(session))
        vehicles = VehicleLookup(SqlAlchemyVehicleRepository(session))
        workers = WorkerLookup(SqlAlchemyWorkerRepository(session))
        self._names: dict[str, Callable[[Collection[UUID]], Mapping[UUID, str]]] = {
            USER: lambda ids: {user.id: user.name for user in users.find_many(ids)},
            CUSTOMER: lambda ids: {customer.id: customer.name for customer in customers.find_many(ids)},
            VEHICLE: lambda ids: {vehicle.id: _vehicle_name(vehicle) for vehicle in vehicles.find_many(ids)},
            WORKER: lambda ids: {worker.id: worker.name for worker in workers.find_many(ids)},
            INVENTORY_CONCEPT: self._orders.concept_names,
        }

    def names(self, kind: str, ids: Collection[UUID]) -> Mapping[UUID, str]:
        return self._names[kind](ids)

    def folio_numbers(self, order_ids: Collection[UUID]) -> Mapping[UUID, int]:
        return self._orders.folio_numbers(order_ids)
