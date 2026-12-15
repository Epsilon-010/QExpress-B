"""Builds the orders use cases on the request session."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.orders.application.use_cases import (
    AddDamageMark,
    AddPayment,
    AddWorkItem,
    CancelPayment,
    ChangeOrderStatus,
    ChangeWorkItemStatus,
    CreateOrder,
    GetOrder,
    ListInventoryConcepts,
    ListOrders,
    OrderDetails,
    RecordNotification,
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
from app.shared.domain.clock import Clock, utc_now
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

SessionDep = Annotated[Session, Depends(get_session)]


def get_clock() -> Clock:
    """The clock of the orders use cases: what dates a delivery, a notice or a payment, and what the
    storage of a vehicle still in the workshop counts up to.
    """
    return utc_now


ClockDep = Annotated[Clock, Depends(get_clock)]


# Customers, vehicles, users and workers are reached through their own modules, never by reading their tables
# from here.
def _customers(session: Session) -> CustomerLookup:
    return CustomerLookup(SqlAlchemyCustomerRepository(session))


def _vehicles(session: Session) -> VehicleLookup:
    return VehicleLookup(SqlAlchemyVehicleRepository(session))


def _workers(session: Session) -> WorkerLookup:
    return WorkerLookup(SqlAlchemyWorkerRepository(session))


def _details(session: Session, clock: Clock) -> OrderDetails:
    return OrderDetails(
        SqlAlchemyOrderRepository(session),
        _customers(session),
        _vehicles(session),
        UserLookup(SqlAlchemyUserRepository(session)),
        _workers(session),
        clock,
    )


def get_list_inventory_concepts(session: SessionDep) -> ListInventoryConcepts:
    return ListInventoryConcepts(SqlAlchemyInventoryCatalog(session))


def get_list_orders(session: SessionDep) -> ListOrders:
    return ListOrders(SqlAlchemyOrderRepository(session), _customers(session), _vehicles(session))


def get_get_order(session: SessionDep, clock: ClockDep) -> GetOrder:
    return GetOrder(SqlAlchemyOrderRepository(session), _details(session, clock))


def get_create_order(session: SessionDep, clock: ClockDep) -> CreateOrder:
    return CreateOrder(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _customers(session),
        _vehicles(session),
        _details(session, clock),
        build_audit_trail(session),
        clock,
    )


def get_update_order(session: SessionDep, clock: ClockDep) -> UpdateOrder:
    return UpdateOrder(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _details(session, clock),
        build_audit_trail(session),
    )


def get_replace_inventory(session: SessionDep, clock: ClockDep) -> ReplaceInventory:
    return ReplaceInventory(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        SqlAlchemyInventoryCatalog(session),
        _details(session, clock),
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


def get_change_order_status(session: SessionDep, clock: ClockDep) -> ChangeOrderStatus:
    return ChangeOrderStatus(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _details(session, clock),
        build_audit_trail(session),
        clock,
    )


def get_record_notification(session: SessionDep, clock: ClockDep) -> RecordNotification:
    return RecordNotification(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _customers(session),
        _details(session, clock),
        build_audit_trail(session),
        clock,
    )


def get_add_payment(session: SessionDep, clock: ClockDep) -> AddPayment:
    return AddPayment(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _details(session, clock),
        build_audit_trail(session),
        clock,
    )


def get_cancel_payment(session: SessionDep, clock: ClockDep) -> CancelPayment:
    return CancelPayment(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _details(session, clock),
        build_audit_trail(session),
        clock,
    )
