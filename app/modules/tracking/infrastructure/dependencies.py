"""Builds the tracking use case on the request session."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.orders.application.tracking import TrackedOrderLookup
from app.modules.orders.infrastructure.repository import SqlAlchemyOrderRepository
from app.modules.tracking.application.view_order import ViewTrackedOrder
from app.modules.tracking.infrastructure.repository import SqlAlchemyFailedLookupRepository
from app.modules.vehicles.application.use_cases import VehicleLookup
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from app.shared.domain.clock import utc_now
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork


def get_view_tracked_order(session: Annotated[Session, Depends(get_session)]) -> ViewTrackedOrder:
    customers = CustomerLookup(SqlAlchemyCustomerRepository(session))
    vehicles = VehicleLookup(SqlAlchemyVehicleRepository(session))
    return ViewTrackedOrder(
        SqlAlchemyUnitOfWork(session),
        TrackedOrderLookup(SqlAlchemyOrderRepository(session), customers, vehicles),
        SqlAlchemyFailedLookupRepository(session),
        utc_now,
    )
