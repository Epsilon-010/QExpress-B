from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.main import create_app
from app.modules.customers.domain.customer import Customer
from app.modules.orders.infrastructure.dependencies import get_clock
from app.modules.vehicles.domain.vehicle import Vehicle
from app.shared.infrastructure.config import Settings
from app.shared.infrastructure.database import get_session
from tests.integration.modules.support import store_customer, store_vehicle
from tests.unit.modules.fakes import FixedClock


@pytest.fixture
def customer(session: Session) -> Customer:
    return store_customer(session)


@pytest.fixture
def vehicle(session: Session, customer: Customer) -> Vehicle:
    return store_vehicle(session, customer.id, color="red", plates="ABC7890")


@pytest.fixture
def spare_vehicle(session: Session, customer: Customer) -> Vehicle:
    """Another vehicle of the same customer, for a test that needs two open orders."""
    return store_vehicle(session, customer.id, color="blue", plates="DEF4560")


@pytest.fixture
def concurrent_app(settings: Settings, engine: Engine, clean_database: None) -> FastAPI:
    """The app with one database session per request, as in production, so requests really overlap."""

    def per_request_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app = create_app(settings)
    app.dependency_overrides[get_session] = per_request_session
    return app


@pytest.fixture
def clock(app: FastAPI) -> FixedClock:
    """The orders routes of `app` read this clock: 2026-12-14 09:00 UTC until the test moves it."""
    clock = FixedClock()
    app.dependency_overrides[get_clock] = lambda: clock
    return clock
