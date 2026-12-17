"""Builds the orders use cases on the request session."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.customers.application.use_cases import CustomerLookup, CustomerRegistrar
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.orders.application.opening import OrderOpening
from app.modules.orders.application.receive_vehicle import ReceiveVehicle
from app.modules.orders.application.use_cases import (
    AddDamageMark,
    AddPayment,
    AddWorkItem,
    CancelNotification,
    CancelPayment,
    ChangeOrderStatus,
    ChangeWorkItemStatus,
    CreateOrder,
    GenerateTrackingLink,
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
from app.modules.vehicles.application.use_cases import VehicleLookup, VehicleRegistrar
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from app.modules.workers.application.use_cases import WorkerLookup
from app.modules.workers.infrastructure.repository import SqlAlchemyWorkerRepository
from app.shared.domain.clock import Clock, utc_now
from app.shared.infrastructure.config import Settings, get_settings
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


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


def get_details(session: SessionDep, clock: ClockDep, settings: SettingsDep) -> OrderDetails:
    return OrderDetails(
        SqlAlchemyOrderRepository(session),
        _customers(session),
        _vehicles(session),
        UserLookup(SqlAlchemyUserRepository(session)),
        _workers(session),
        clock,
        public_url=settings.public_app_url,
    )


DetailsDep = Annotated[OrderDetails, Depends(get_details)]


def get_list_inventory_concepts(session: SessionDep) -> ListInventoryConcepts:
    return ListInventoryConcepts(SqlAlchemyInventoryCatalog(session))


def get_list_orders(session: SessionDep) -> ListOrders:
    return ListOrders(SqlAlchemyOrderRepository(session), _customers(session), _vehicles(session))


def get_get_order(session: SessionDep, details: DetailsDep) -> GetOrder:
    return GetOrder(SqlAlchemyOrderRepository(session), details)


def _opening(session: Session, clock: Clock) -> OrderOpening:
    return OrderOpening(
        SqlAlchemyOrderRepository(session), _customers(session), _vehicles(session), build_audit_trail(session), clock
    )


def get_create_order(session: SessionDep, details: DetailsDep, clock: ClockDep) -> CreateOrder:
    return CreateOrder(SqlAlchemyUnitOfWork(session), _opening(session, clock), details)


def get_receive_vehicle(session: SessionDep, details: DetailsDep, clock: ClockDep) -> ReceiveVehicle:
    audit = build_audit_trail(session)
    return ReceiveVehicle(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _opening(session, clock),
        CustomerRegistrar(SqlAlchemyCustomerRepository(session), audit, clock),
        VehicleRegistrar(SqlAlchemyVehicleRepository(session), _customers(session), audit, clock),
        details,
        SqlAlchemyInventoryCatalog(session),
        audit,
    )


def get_update_order(session: SessionDep, details: DetailsDep, clock: ClockDep) -> UpdateOrder:
    return UpdateOrder(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        details,
        build_audit_trail(session),
        clock,
    )


def get_replace_inventory(session: SessionDep, details: DetailsDep) -> ReplaceInventory:
    return ReplaceInventory(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        SqlAlchemyInventoryCatalog(session),
        details,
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


def get_change_order_status(session: SessionDep, details: DetailsDep, clock: ClockDep) -> ChangeOrderStatus:
    return ChangeOrderStatus(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        details,
        build_audit_trail(session),
        clock,
    )


def get_record_notification(session: SessionDep, details: DetailsDep, clock: ClockDep) -> RecordNotification:
    return RecordNotification(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        _customers(session),
        details,
        build_audit_trail(session),
        clock,
    )


def get_cancel_notification(session: SessionDep, details: DetailsDep, clock: ClockDep) -> CancelNotification:
    return CancelNotification(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        details,
        build_audit_trail(session),
        clock,
    )


def get_add_payment(session: SessionDep, details: DetailsDep, clock: ClockDep) -> AddPayment:
    return AddPayment(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        details,
        build_audit_trail(session),
        clock,
    )


def get_cancel_payment(session: SessionDep, details: DetailsDep, clock: ClockDep) -> CancelPayment:
    return CancelPayment(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        details,
        build_audit_trail(session),
        clock,
    )


def get_generate_tracking_link(session: SessionDep, details: DetailsDep, clock: ClockDep) -> GenerateTrackingLink:
    return GenerateTrackingLink(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyOrderRepository(session),
        details,
        build_audit_trail(session),
        clock,
    )
