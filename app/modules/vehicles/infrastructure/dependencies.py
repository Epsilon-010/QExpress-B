"""Builds the vehicles use cases on the request session."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.orders.application.open_orders import OpenOrderLookup
from app.modules.orders.infrastructure.repository import SqlAlchemyOrderRepository
from app.modules.vehicles.application.use_cases import CreateVehicle, GetVehicle, ListVehicles, UpdateVehicle
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

SessionDep = Annotated[Session, Depends(get_session)]


def _customers(session: Session) -> CustomerLookup:
    # The owner is checked through the customers module, never by reading its table from here.
    return CustomerLookup(SqlAlchemyCustomerRepository(session))


def get_list_vehicles(session: SessionDep) -> ListVehicles:
    return ListVehicles(SqlAlchemyVehicleRepository(session))


def get_get_vehicle(session: SessionDep) -> GetVehicle:
    return GetVehicle(SqlAlchemyVehicleRepository(session))


def get_create_vehicle(session: SessionDep) -> CreateVehicle:
    return CreateVehicle(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyVehicleRepository(session),
        _customers(session),
        build_audit_trail(session),
    )


def get_update_vehicle(session: SessionDep) -> UpdateVehicle:
    return UpdateVehicle(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyVehicleRepository(session),
        _customers(session),
        OpenOrderLookup(SqlAlchemyOrderRepository(session)),
        build_audit_trail(session),
    )
