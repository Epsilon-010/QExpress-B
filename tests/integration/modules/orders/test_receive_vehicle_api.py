"""`POST /receptions`: the customer, the vehicle and the order are stored together or not at all."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.modules.customers.infrastructure.models import CustomerModel
from app.modules.orders.infrastructure.models import OrderStatusHistoryModel, ServiceOrderModel
from app.modules.users.domain.user import User
from app.modules.vehicles.infrastructure.models import VehicleModel
from tests.conftest import BASE_URL
from tests.integration.modules.support import (
    STAFF_EMAIL,
    audit_rows,
    audit_summary,
    count,
    login,
    problem,
    store_customer,
    store_user,
    store_vehicle,
    stored_row,
)

RECEPTION = "/api/v1/receptions"
CONCEPTS = "/api/v1/inventory-concepts"
NEW_CUSTOMER = {"name": " Guest 1 ", "phone": "555 000 1122", "postal_code": "64000"}
NEW_VEHICLE = {"brand": "Nissan", "model": "Versa", "plates": "abc-12 34", "vin": "1hgcm82633a004352"}
REUSED = problem(409, "Conflict", "That reception was already stored with other data")


def _body(**changes: object) -> dict[str, Any]:
    return {"request_id": str(uuid4()), "customer": NEW_CUSTOMER, "vehicle": NEW_VEHICLE} | changes


def _stored(session: Session) -> tuple[int, int, int, int, int]:
    """How many customers, vehicles, orders, timeline steps and audit entries there are."""
    models = (CustomerModel, VehicleModel, ServiceOrderModel, OrderStatusHistoryModel)
    customers, vehicles, orders, steps = (count(session, model) for model in models)
    return customers, vehicles, orders, steps, len(audit_rows(session))


def test_a_reception_stores_the_new_customer_its_vehicle_and_the_order(
    staff_client: TestClient, staff: User, session: Session
) -> None:
    response = staff_client.post(RECEPTION, json=_body(odometer_km=45200, notes=" Check brakes "))

    order = response.json()
    assert response.status_code == 201, order
    assert (order["folio_number"], order["status"], order["advisor_id"]) == (1, "received", str(staff.id))
    assert (order["odometer_km"], order["notes"]) == (45200, "Check brakes")
    assert (order["customer"]["name"], order["customer"]["postal_code"]) == ("Guest 1", "64000")
    assert (order["vehicle"]["plates"], order["vehicle"]["vin"]) == ("ABC1234", "1HGCM82633A004352")
    vehicle = stored_row(session, VehicleModel, order["vehicle"]["id"])
    assert vehicle is not None
    assert vehicle.customer_id == UUID(order["customer"]["id"])
    assert _stored(session) == (1, 1, 1, 1, 3)
    assert {audit_summary(entry) for entry in audit_rows(session)} == {
        (staff.id, "create", "customer", UUID(order["customer"]["id"]), None),
        (staff.id, "create", "vehicle", UUID(order["vehicle"]["id"]), None),
        (staff.id, "create", "service_order", UUID(order["id"]), UUID(order["id"])),
    }


def test_a_reception_takes_a_registered_customer_with_a_new_or_a_registered_vehicle(
    staff_client: TestClient, session: Session
) -> None:
    customer = store_customer(session)
    vehicle = store_vehicle(session, customer.id)

    first = staff_client.post(RECEPTION, json=_body(customer=str(customer.id), vehicle=str(vehicle.id)))
    second = staff_client.post(RECEPTION, json=_body(customer=str(customer.id)))

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["vehicle"]["id"] == str(vehicle.id)
    assert second.json()["customer"]["id"] == str(customer.id)
    assert _stored(session)[:3] == (1, 2, 2)


def test_nothing_is_stored_when_any_part_is_refused(staff_client: TestClient, session: Session) -> None:
    owner = store_customer(session)
    taken = store_vehicle(session, owner.id, vin="1HGCM82633A004352")
    before = _stored(session)

    refused = [
        # The serial number belongs to another vehicle.
        _body(),
        # The vehicle belongs to another customer.
        _body(vehicle=str(taken.id)),
        # The last thing written is the order.
        _body(
            vehicle={"brand": "Nissan", "model": "Versa"},
            received_at="2026-12-10T10:00:00Z",
            promised_at="2026-12-01T10:00:00Z",
        ),
        _body(customer=str(uuid4()), vehicle={"brand": "Nissan", "model": "Versa"}),
        _body(vehicle=str(uuid4())),
    ]
    codes = [staff_client.post(RECEPTION, json=body).status_code for body in refused]

    assert codes == [409, 409, 409, 404, 404]
    assert _stored(session) == before


def test_the_same_reception_sent_again_answers_the_same_order_and_stores_nothing(
    staff_client: TestClient, session: Session
) -> None:
    body = _body(received_at="2026-12-10T10:00:00Z")

    first = staff_client.post(RECEPTION, json=body)
    stored = _stored(session)
    staff_client.patch(f"/api/v1/orders/{first.json()['id']}", json={"tower": "3"})
    again = staff_client.post(RECEPTION, json=body)

    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["tower"] == "3"
    assert _stored(session)[:4] == stored[:4]


def test_a_reception_already_stored_is_not_repeated_with_other_data(
    staff_client: TestClient, admin_client: TestClient, session: Session
) -> None:
    body = _body()
    assert staff_client.post(RECEPTION, json=body).status_code == 201
    stored = _stored(session)

    changed = staff_client.post(RECEPTION, json=body | {"customer": NEW_CUSTOMER | {"phone": "555 000 1133"}})
    by_another = admin_client.post(RECEPTION, json=body)

    assert (changed.status_code, changed.json()) == (409, REUSED)
    assert (by_another.status_code, by_another.json()) == (409, REUSED)
    assert _stored(session) == stored


def test_a_refused_reception_can_be_corrected_and_sent_with_the_same_id(
    staff_client: TestClient, session: Session
) -> None:
    store_vehicle(session, store_customer(session).id, vin="1HGCM82633A004352")
    body = _body()

    assert staff_client.post(RECEPTION, json=body).status_code == 409
    corrected = staff_client.post(RECEPTION, json=body | {"vehicle": NEW_VEHICLE | {"vin": "2HGCM82633A004352"}})

    assert corrected.status_code == 201


def test_the_same_reception_sent_many_times_at_once_is_stored_once(concurrent_app: FastAPI, engine: Engine) -> None:
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
    attempts = 8
    barrier = Barrier(attempts)
    body = _body()

    def receive(_: int) -> tuple[int, str]:
        with TestClient(concurrent_app, base_url=BASE_URL) as client:
            assert login(client, staff.email).status_code == 200
            barrier.wait(timeout=60)
            response = client.post(RECEPTION, json=body)
            return response.status_code, response.json().get("id", "")

    with ThreadPoolExecutor(attempts) as pool:
        results = list(pool.map(receive, range(attempts)))

    assert [code for code, _ in results] == [201] * attempts, results
    assert len({order_id for _, order_id in results}) == 1
    with Session(engine) as session:
        assert _stored(session) == (1, 1, 1, 1, 3)


def test_a_customer_is_received_with_only_a_name(staff_client: TestClient, session: Session) -> None:
    response = staff_client.post(RECEPTION, json=_body(customer={"name": "Guest 1"}))

    assert response.status_code == 201
    customer = response.json()["customer"]
    assert (customer["name"], customer["phone"], customer["rfc"]) == ("Guest 1", None, None)
    assert _stored(session) == (1, 1, 1, 1, 3)


def test_one_id_sent_at_once_with_different_data_stores_only_one_of_them(
    concurrent_app: FastAPI, engine: Engine
) -> None:
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
    attempts = 8
    barrier = Barrier(attempts)
    body = _body()
    bodies = [body, body | {"notes": "Other notes"}]

    def receive(index: int) -> int:
        with TestClient(concurrent_app, base_url=BASE_URL) as client:
            assert login(client, staff.email).status_code == 200
            barrier.wait(timeout=60)
            response = client.post(RECEPTION, json=bodies[index % 2])
            return int(response.status_code)

    with ThreadPoolExecutor(attempts) as pool:
        codes = sorted(pool.map(receive, range(attempts)))

    assert codes == [201] * (attempts // 2) + [409] * (attempts // 2)
    with Session(engine) as session:
        assert _stored(session) == (1, 1, 1, 1, 3)


@pytest.mark.parametrize(
    "changes",
    [
        {"request_id": None},
        {"customer": None},
        {"vehicle": None},
        {"customer": {"phone": "5551234567"}},
        {"customer": NEW_CUSTOMER | {"id": "1"}},
        {"vehicle": {"brand": "Nissan"}},
        {"vehicle": NEW_VEHICLE | {"customer_id": str(uuid4())}},
        {"folio_number": 5},
    ],
)
def test_an_invalid_reception_is_a_422_and_stores_nothing(
    staff_client: TestClient, session: Session, changes: dict[str, object]
) -> None:
    assert staff_client.post(RECEPTION, json=_body(**changes)).status_code == 422
    assert _stored(session) == (0, 0, 0, 0, 0)


def test_a_reception_needs_a_session(client: TestClient, session: Session) -> None:
    assert client.post(RECEPTION, json=_body()).status_code == 401
    assert _stored(session) == (0, 0, 0, 0, 0)


def test_a_reception_stores_its_inventory_with_the_order(
    staff_client: TestClient, staff: User, session: Session
) -> None:
    concepts = {concept["name"]: concept["id"] for concept in staff_client.get(CONCEPTS).json()["items"]}
    inventory = [
        {"concept_id": concepts["Batería (MCA)"], "present": True, "note": "LTH"},
        {"concept_id": concepts["Antena"], "present": False},
        {"concept_id": concepts["Otras"], "note": "Silla de bebé"},
    ]

    response = staff_client.post(RECEPTION, json=_body(inventory=inventory))

    order = response.json()
    assert response.status_code == 201, order
    read = staff_client.get(f"/api/v1/orders/{order['id']}").json()
    assert {(item["concept_id"], item["present"], item["note"]) for item in read["inventory"]} == {
        (concepts["Batería (MCA)"], True, "LTH"),
        (concepts["Antena"], False, None),
        (concepts["Otras"], None, "Silla de bebé"),
    }
    assert (staff.id, "create", "order_inventory", UUID(order["id"]), UUID(order["id"])) in {
        audit_summary(entry) for entry in audit_rows(session)
    }


def test_a_reception_with_a_wrong_inventory_stores_nothing(staff_client: TestClient, session: Session) -> None:
    antenna = next(
        concept["id"] for concept in staff_client.get(CONCEPTS).json()["items"] if concept["name"] == "Antena"
    )
    before = _stored(session)

    codes = [
        staff_client.post(RECEPTION, json=_body(inventory=items)).status_code
        for items in (
            [{"concept_id": str(uuid4()), "present": True}],
            [{"concept_id": antenna, "present": True}, {"concept_id": antenna, "present": False}],
            [{"concept_id": antenna}],
        )
    ]

    assert codes == [422, 422, 422]
    assert _stored(session) == before
