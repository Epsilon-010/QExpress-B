"""Builds the orders use cases on the request session."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.orders.application.use_cases import (
    AddDamageMark,
    AddWorkItem,
    ChangeWorkItemStatus,
    CreateOrder,
    GetOrder,
    ListInventoryConcepts,
    ListOrders,
    OrderDetails,
    RemoveDamageMark,
    ReplaceInventory,
    UpdateDamageMark,
    UpdateOrder,
    UpdateWorkItem,
)
from app.modules.orders.infrastructure.repository import SqlAlchemyInventoryCatalog, SqlAlchemyOrderRepository
from app.modules.users.application.use_cases import UserLookup
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.modules.vehicles.application.use_cases import VehicleLookup
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from app.modules.workers.application.use_cases import WorkerLookup
from app.modules.workers.infrastructure.repository import SqlAlchemyWorkerRepository
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

SessionDep = Annotated[Session, Depends(get_session)]


# Customers, vehicles, users and workers are reached through their own modules, never by reading their tables
# from here.
def _customers(session: Session) -> CustomerLookup:
    return CustomerLookup(SqlAlchemyCustomerRepository(session))


def _vehicles(session: Session) -> VehicleLookup:
    return VehicleLookup(SqlAlchemyVehicleRepository(session))


def _workers(session: Session) -> WorkerLookup:
    return WorkerLookup(SqlAlchemyWorkerRepository(session))


def _details(session: Session) -> OrderDetails:
    return OrderDetails(
        SqlAlchemyOrderRepository(session),
        _customers(session),
        _vehicles(session),
        UserLookup(SqlAlchemyUserRepository(session)),
        _workers(session),
    )


def get_list_inventory_concepts(session: SessionDep) -> ListInventoryConcepts:
    return ListInventoryConcepts(SqlAlchemyInventoryCatalog(session))


def get_list_orders(session: SessionDep) -> ListOrders:
    return ListOrders(SqlAlchemyOrderRepository(session), _customers(session), _vehicles(session))


def get_get_order(session: SessionDep) -> GetOrder:
    return GetOrder(SqlAlchemyOrderRepository(session), _details(session))


def get_create_order(session: SessionDep) -> CreateOrder:
    return CreateOrder(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _customers(session),
        _vehicles(session),
        _details(session),
        build_audit_trail(session),
    )


def get_update_order(session: SessionDep) -> UpdateOrder:
    return UpdateOrder(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _details(session),
        build_audit_trail(session),
    )


def get_replace_inventory(session: SessionDep) -> ReplaceInventory:
    return ReplaceInventory(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        SqlAlchemyInventoryCatalog(session),
        _details(session),
        build_audit_trail(session),
    )


def get_add_damage_mark(session: SessionDep) -> AddDamageMark:
    return AddDamageMark(SqlAlchemyUnitOfWork(session), SqlAlchemyOrderRepository(session), build_audit_trail(session))


def get_update_damage_mark(session: SessionDep) -> UpdateDamageMark:
    return UpdateDamageMark(
        SqlAlchemyUnitOfWork(session), SqlAlchemyOrderRepository(session), build_audit_trail(session)
    )


def get_remove_damage_mark(session: SessionDep) -> RemoveDamageMark:
    return RemoveDamageMark(
        SqlAlchemyUnitOfWork(session), SqlAlchemyOrderRepository(session), build_audit_trail(session)
    )


def get_add_work_item(session: SessionDep) -> AddWorkItem:
    return AddWorkItem(
        SqlAlchemyUnitOfWork(session), SqlAlchemyOrderRepository(session), _workers(session), build_audit_trail(session)
    )


def get_update_work_item(session: SessionDep) -> UpdateWorkItem:
    return UpdateWorkItem(
        SqlAlchemyUnitOfWork(session), SqlAlchemyOrderRepository(session), _workers(session), build_audit_trail(session)
    )


def get_change_work_item_status(session: SessionDep) -> ChangeWorkItemStatus:
    return ChangeWorkItemStatus(
        SqlAlchemyUnitOfWork(session), SqlAlchemyOrderRepository(session), _workers(session), build_audit_trail(session)
    )
