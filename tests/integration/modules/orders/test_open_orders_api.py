"""A vehicle in the workshop: one open order at a time, and the owner that brought it."""

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as StillWaiting
from threading import Barrier
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, update
from sqlalchemy.orm import Session

from app.modules.orders.infrastructure.models import ServiceOrderModel
from app.modules.vehicles.domain.vehicle import Vehicle
from app.modules.vehicles.infrastructure.models import VehicleModel
from tests.conftest import BASE_URL
from tests.integration.modules.orders.test_status_payments_api import (
    ORDERS,
    WORKSHOP,
    _ok,
    _order,
    _parallel,
    _reach,
    _refused,
)
from tests.integration.modules.support import (
    STAFF_EMAIL,
    audit_rows,
    count,
    login,
    store_customer,
    store_user,
    store_vehicle,
    stored_row,
)

VEHICLES = "/api/v1/vehicles"
OWNER_STAYS = "The owner of a vehicle with an open order cannot change"
ALREADY_HERE = "That vehicle already has an open order"


def _new(vehicle: Vehicle) -> dict[str, object]:
    return {"customer_id": str(vehicle.customer_id), "vehicle_id": str(vehicle.id)}


@pytest.mark.parametrize("status", [*WORKSHOP, "notified"])
def test_a_vehicle_with_an_open_order_keeps_its_owner_and_takes_no_other_order(
    admin_client: TestClient, vehicle: Vehicle, session: Session, status: str
) -> None:
    _reach(admin_client, _order(admin_client, vehicle)["id"], status)
    other = store_customer(session, "Customer 2")
    entries = len(audit_rows(session))

    moved = admin_client.patch(f"{VEHICLES}/{vehicle.id}", json={"customer_id": str(other.id), "color": "green"})
    second = admin_client.post(ORDERS, json=_new(vehicle))

    assert _refused(moved, OWNER_STAYS)
    assert _refused(second, ALREADY_HERE)
    row = stored_row(session, VehicleModel, vehicle.id)
    assert row is not None
    assert (row.customer_id, row.color) == (vehicle.customer_id, "red")
    assert count(session, ServiceOrderModel) == 1
    assert len(audit_rows(session)) == entries
    # Everything else of the vehicle can still be corrected, also when the form sends the owner it has.
    same_owner = {"customer_id": str(vehicle.customer_id), "color": "green"}
    assert _ok(admin_client.patch(f"{VEHICLES}/{vehicle.id}", json=same_owner))["color"] == "green"


@pytest.mark.parametrize("status", ["delivered", "cancelled"])
def test_once_its_order_is_closed_a_vehicle_changes_owner_and_comes_back(
    admin_client: TestClient, vehicle: Vehicle, session: Session, status: str
) -> None:
    _reach(admin_client, _order(admin_client, vehicle)["id"], status)
    other = store_customer(session, "Customer 2")

    _ok(admin_client.patch(f"{VEHICLES}/{vehicle.id}", json={"customer_id": str(other.id)}))
    again = _ok(admin_client.post(ORDERS, json=_new(vehicle) | {"customer_id": str(other.id)}), 201)

    assert again["customer"]["name"] == "Customer 2"


def test_a_vehicle_received_many_times_at_once_gets_one_order(concurrent_app: FastAPI, engine: Engine) -> None:
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
        vehicle = store_vehicle(session, store_customer(session).id)

    results = _parallel(concurrent_app, staff.email, 8, ORDERS, _new(vehicle))

    assert sorted(code for code, _ in results) == [201] + [409] * 7, results
    assert {detail for code, detail in results if code == 409} == {ALREADY_HERE}
    with Session(engine) as session:
        assert count(session, ServiceOrderModel) == 1


def test_an_order_waits_for_a_change_of_owner_and_then_sees_it(concurrent_app: FastAPI, engine: Engine) -> None:
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
        vehicle = store_vehicle(session, store_customer(session).id)
        other = store_customer(session, "Customer 2")

    with (
        TestClient(concurrent_app, base_url=BASE_URL) as client,
        Session(engine) as change,
        ThreadPoolExecutor(1) as pool,
    ):
        assert login(client, staff.email).status_code == 200
        change.execute(update(VehicleModel).where(VehicleModel.id == vehicle.id).values(customer_id=other.id))
        order = pool.submit(client.post, ORDERS, json=_new(vehicle))
        with pytest.raises(StillWaiting):
            order.result(timeout=1)
        change.commit()
        response = order.result(timeout=30)

    assert _refused(response, "The vehicle does not belong to that customer")


def test_an_order_and_a_change_of_owner_at_once_never_leave_the_vehicle_with_two_owners(
    concurrent_app: FastAPI, engine: Engine
) -> None:
    rounds = 6
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
        first, other = store_customer(session), store_customer(session, "Customer 2")
        vehicles = [store_vehicle(session, first.id) for _ in range(rounds)]
    barrier = Barrier(2)

    def receive() -> list[int]:
        with TestClient(concurrent_app, base_url=BASE_URL, raise_server_exceptions=False) as client:
            assert login(client, staff.email).status_code == 200
            codes = []
            for vehicle in vehicles:
                barrier.wait(timeout=60)
                codes.append(client.post(ORDERS, json=_new(vehicle)).status_code)
            return codes

    def sell() -> list[int]:
        with TestClient(concurrent_app, base_url=BASE_URL, raise_server_exceptions=False) as client:
            assert login(client, staff.email).status_code == 200
            codes = []
            for vehicle in vehicles:
                barrier.wait(timeout=60)
                body = {"customer_id": str(other.id)}
                codes.append(client.patch(f"{VEHICLES}/{vehicle.id}", json=body).status_code)
            return codes

    with ThreadPoolExecutor(2) as pool:
        received, sold = pool.submit(receive), pool.submit(sell)
        outcomes = list(zip(received.result(), sold.result(), strict=True))

    # Whoever comes second is refused.
    assert set(outcomes) <= {(201, 409), (409, 200)}, outcomes
    with Session(engine) as session:
        for vehicle, (created, _) in zip(vehicles, outcomes, strict=True):
            row = stored_row(session, VehicleModel, UUID(str(vehicle.id)))
            assert row is not None
            assert row.customer_id == (first.id if created == 201 else other.id)
