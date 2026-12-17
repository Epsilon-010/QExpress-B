from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from app.modules.customers.domain.customer import Customer
from app.modules.orders.domain.inventory_catalog import INVENTORY_CATALOG
from app.modules.orders.infrastructure.models import (
    InventoryConceptModel,
    OrderDamageMarkModel,
    OrderInventoryItemModel,
    OrderNotificationModel,
    OrderStatusHistoryModel,
    OrderWorkItemModel,
    PaymentModel,
    ServiceOrderModel,
)
from app.modules.orders.infrastructure.repository import SqlAlchemyOrderRepository
from app.modules.users.domain.user import User
from app.modules.vehicles.domain.vehicle import Vehicle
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

ORDERS = "/api/v1/orders"
CONCEPTS = "/api/v1/inventory-concepts"
ORDER_FIELDS = {
    "tracking_link",
    "id",
    "folio_number",
    "status",
    "customer",
    "vehicle",
    "advisor_id",
    "advisor_name",
    "received_at",
    "promised_at",
    "delivered_at",
    "odometer_km",
    "fuel_level",
    "tower",
    "color_tag",
    "notify_phone",
    "notes",
    "inventory",
    "damage_marks",
    "work_items",
    "totals",
    "status_history",
    "notifications",
    "storage",
    "payments",
    "payment_method",
    "balance",
    "created_at",
}
LIST_FIELDS = {"id", "folio_number", "status", "received_at", "promised_at", "delivered_at", "customer", "vehicle"}
NO_CUSTOMER_DATA = {"address": None, "postal_code": None, "rfc": None}
ROUTES: list[tuple[str, str, dict[str, object] | None]] = [
    ("GET", CONCEPTS, None),
    ("GET", ORDERS, None),
    ("POST", ORDERS, {"customer_id": str(uuid4()), "vehicle_id": str(uuid4())}),
    ("GET", f"{ORDERS}/{uuid4()}", None),
    ("PATCH", f"{ORDERS}/{uuid4()}", {"tower": "3"}),
    ("PUT", f"{ORDERS}/{uuid4()}/inventory", {"items": []}),
    ("POST", f"{ORDERS}/{uuid4()}/damage-marks", {"view": "left", "x": 0.5, "y": 0.5, "damage_type": "dent"}),
    ("PATCH", f"{ORDERS}/{uuid4()}/damage-marks/{uuid4()}", {"note": "deep"}),
    ("DELETE", f"{ORDERS}/{uuid4()}/damage-marks/{uuid4()}", None),
    ("POST", f"{ORDERS}/{uuid4()}/work-items", {"kind": "labor", "description": "Brakes", "unit_price_cents": 100}),
    ("PATCH", f"{ORDERS}/{uuid4()}/work-items/{uuid4()}", {"quantity": 2}),
    ("POST", f"{ORDERS}/{uuid4()}/work-items/{uuid4()}/status", {"status": "done"}),
    ("POST", f"{ORDERS}/{uuid4()}/status", {"status": "diagnosing"}),
    ("POST", f"{ORDERS}/{uuid4()}/notifications", {"channel": "call"}),
    ("POST", f"{ORDERS}/{uuid4()}/payments", {"method": "cash", "amount_cents": 100}),
    ("POST", f"{ORDERS}/{uuid4()}/payments/{uuid4()}/cancel", {"reason": "Typed twice"}),
]
ROUTE_IDS = ["concepts", "list", "create", "get", "update", "inventory", "add-mark", "update-mark", "remove-mark"]
ROUTE_IDS += ["add-work", "update-work", "move-work", "move", "notify", "pay", "cancel-payment"]


@pytest.fixture
def retired_concept(session: Session) -> Iterator[UUID]:
    """A concept no longer in use. The catalog is not emptied between tests, so it is removed here."""
    concept = InventoryConceptModel(
        section="interior", subsection=None, name="Casetera", value_type="yes_no", position=99, is_active=False
    )
    session.add(concept)
    session.commit()
    yield concept.id
    session.rollback()
    session.execute(delete(OrderInventoryItemModel).where(OrderInventoryItemModel.concept_id == concept.id))
    session.execute(delete(InventoryConceptModel).where(InventoryConceptModel.id == concept.id))
    session.commit()


def _new_order(vehicle: Vehicle, **fields: object) -> dict[str, object]:
    """The reception of a vehicle by its own customer."""
    return {"customer_id": str(vehicle.customer_id), "vehicle_id": str(vehicle.id)} | fields


def _create(client: TestClient, vehicle: Vehicle, **fields: object) -> dict[str, object]:
    response = client.post(ORDERS, json=_new_order(vehicle, **fields))
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _concepts(client: TestClient) -> dict[str, str]:
    """Concept ids by name."""
    return {concept["name"]: concept["id"] for concept in client.get(CONCEPTS).json()["items"]}


def _set_status(session: Session, order_id: object, status: str) -> None:
    session.execute(update(ServiceOrderModel).where(ServiceOrderModel.id == UUID(str(order_id))).values(status=status))
    session.commit()


def _folios(response_body: dict[str, list[dict[str, int]]]) -> list[int]:
    return [order["folio_number"] for order in response_body["items"]]


def _nothing_was_stored(session: Session) -> bool:
    session.rollback()
    return (
        count(session, ServiceOrderModel),
        count(session, OrderStatusHistoryModel),
        count(session, OrderInventoryItemModel),
        count(session, OrderDamageMarkModel),
        count(session, OrderWorkItemModel),
        count(session, OrderNotificationModel),
        count(session, PaymentModel),
        audit_rows(session),
    ) == (0, 0, 0, 0, 0, 0, 0, [])


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=ROUTE_IDS)
def test_an_anonymous_caller_cannot_use_any_orders_route(
    client: TestClient, session: Session, method: str, path: str, body: dict[str, object] | None
) -> None:
    response = client.request(method, path, json=body)

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(401, "Unauthorized", "Not authenticated")
    assert _nothing_was_stored(session)


def test_staff_can_use_every_orders_route(
    staff_client: TestClient, staff: User, vehicle: Vehicle, session: Session
) -> None:
    concepts = staff_client.get(CONCEPTS)
    created = staff_client.post(ORDERS, json=_new_order(vehicle))
    order_id = created.json()["id"]
    listed = staff_client.get(ORDERS)
    read = staff_client.get(f"{ORDERS}/{order_id}")
    updated = staff_client.patch(f"{ORDERS}/{order_id}", json={"tower": "3"})
    antenna = _concepts(staff_client)["Antena"]
    inventory = staff_client.put(
        f"{ORDERS}/{order_id}/inventory", json={"items": [{"concept_id": antenna, "present": True}]}
    )

    codes = [response.status_code for response in (concepts, created, listed, read, updated, inventory)]
    assert codes == [200, 201, 200, 200, 200, 200]
    assert listed.json()["total"] == 1
    assert read.json() == created.json()
    assert updated.json() == created.json() | {"tower": "3"}
    assert inventory.json() == updated.json() | {"inventory": [{"concept_id": antenna, "present": True, "note": None}]}
    assert (created.json()["advisor_id"], created.json()["advisor_name"]) == (str(staff.id), "Staff 1")
    assert [audit_summary(entry) for entry in audit_rows(session)] == [
        (staff.id, "create", "service_order", UUID(order_id), UUID(order_id)),
        (staff.id, "update", "service_order", UUID(order_id), UUID(order_id)),
        (staff.id, "update", "order_inventory", UUID(order_id), UUID(order_id)),
    ]


def test_an_admin_receives_a_vehicle_and_the_order_its_timeline_and_its_audit_entry_are_stored(
    admin_client: TestClient, admin: User, customer: Customer, vehicle: Vehicle, session: Session
) -> None:
    response = admin_client.post(
        ORDERS,
        json=_new_order(
            vehicle,
            received_at="2026-12-14T03:00:00-06:00",
            promised_at="2026-12-16T12:30:00-06:00",
            odometer_km=85_000,
            fuel_level="1/2",
            tower=" 3 ",
            color_tag=" blue ",
            notify_phone=" 555 000 1111 ",
            notes=" noisy brakes ",
        ),
    )

    body = response.json()
    assert response.status_code == 201, response.text
    assert set(body) == ORDER_FIELDS
    order_id = UUID(body["id"])
    assert order_id.version == 4
    history_id = body["status_history"][0]["id"]
    assert UUID(history_id).version == 4
    assert body == {
        "id": str(order_id),
        "folio_number": 1,
        "status": "received",
        "customer": NO_CUSTOMER_DATA | {"id": str(customer.id), "name": "Customer 1", "phone": "5551234567"},
        "vehicle": {
            "id": str(vehicle.id),
            "brand": "Nissan",
            "model": "Versa",
            "type": None,
            "color": "red",
            "plates": "ABC7890",
            "vin": None,
            "engine_number": None,
        },
        "advisor_id": str(admin.id),
        "advisor_name": "Admin 1",
        "received_at": "2026-12-14T09:00:00Z",
        "promised_at": "2026-12-16T18:30:00Z",
        "delivered_at": None,
        "odometer_km": 85_000,
        "fuel_level": "1/2",
        "tower": "3",
        "color_tag": "blue",
        "notify_phone": "555 000 1111",
        "notes": "noisy brakes",
        "inventory": [],
        "damage_marks": [],
        "work_items": [],
        "totals": {"parts_cents": 0, "labor_cents": 0, "outsourced_cents": 0, "total_cents": 0},
        "status_history": [
            {
                "id": history_id,
                "from_status": None,
                "to_status": "received",
                "changed_by": str(admin.id),
                "changed_by_name": "Admin 1",
                "changed_at": "2026-12-14T09:00:00Z",
                "note": None,
            }
        ],
        # Nothing was notified nor paid yet: the new blocks of the order read empty.
        "notifications": [],
        "storage": {"free_until": None, "days_charged": 0, "fee_cents": 0},
        "payments": [],
        "payment_method": None,
        "balance": {"work_cents": 0, "storage_cents": 0, "charged_cents": 0, "paid_cents": 0, "due_cents": 0},
        "tracking_link": None,
        "created_at": body["created_at"],
    }

    row = stored_row(session, ServiceOrderModel, order_id)
    assert row is not None
    assert (row.folio_number, row.customer_id, row.vehicle_id, row.advisor_id, row.status) == (
        1,
        customer.id,
        vehicle.id,
        admin.id,
        "received",
    )
    assert (row.received_at, row.promised_at) == (
        datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
        datetime(2026, 12, 16, 18, 30, tzinfo=UTC),
    )
    assert (row.odometer_km, row.fuel_level, row.tower, row.color_tag, row.notify_phone, row.notes) == (
        85_000,
        "1/2",
        "3",
        "blue",
        "555 000 1111",
        "noisy brakes",
    )
    assert (row.delivered_at, row.payment_method, row.tracking_token, row.tracking_token_created_at) == (
        None,
        None,
        None,
        None,
    )
    assert row.created_at.utcoffset() is not None
    [step] = session.scalars(select(OrderStatusHistoryModel))
    assert (step.id, step.order_id, step.from_status, step.to_status, step.changed_by, step.changed_at, step.note) == (
        UUID(history_id),
        order_id,
        None,
        "received",
        admin.id,
        datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
        None,
    )
    [entry] = audit_rows(session)
    assert audit_summary(entry) == (admin.id, "create", "service_order", order_id, order_id)
    assert entry.changes == {
        "folio_number": {"before": None, "after": 1},
        "customer_id": {"before": None, "after": str(customer.id)},
        "vehicle_id": {"before": None, "after": str(vehicle.id)},
        "advisor_id": {"before": None, "after": str(admin.id)},
        "status": {"before": None, "after": "received"},
        "received_at": {"before": None, "after": "2026-12-14T09:00:00+00:00"},
        "promised_at": {"before": None, "after": "2026-12-16T18:30:00+00:00"},
        "odometer_km": {"before": None, "after": 85_000},
        "fuel_level": {"before": None, "after": "1/2"},
        "tower": {"before": None, "after": "3"},
        "color_tag": {"before": None, "after": "blue"},
        "notify_phone": {"before": None, "after": "555 000 1111"},
        "notes": {"before": None, "after": "noisy brakes"},
    }


def test_an_order_needs_only_customer_and_vehicle_and_is_received_now_with_the_next_folio(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    third = store_vehicle(session, vehicle.customer_id)
    before = datetime.now(UTC)
    minimal = _create(admin_client, vehicle)
    blank = _create(admin_client, spare_vehicle, fuel_level="", tower=" ", color_tag="", notify_phone="", notes=" ")
    nulls = _create(admin_client, third, received_at=None, promised_at=None, odometer_km=None)

    assert [order["folio_number"] for order in (minimal, blank, nulls)] == [1, 2, 3]
    for order in (minimal, blank, nulls):
        row = stored_row(session, ServiceOrderModel, str(order["id"]))
        assert row is not None
        assert before <= row.received_at <= datetime.now(UTC)
        assert (row.promised_at, row.odometer_km, row.fuel_level, row.tower) == (None, None, None, None)
        assert (row.color_tag, row.notify_phone, row.notes) == (None, None, None)
        assert {order[key] for key in ("promised_at", "odometer_km", "fuel_level", "tower", "notes")} == {None}
    assert count(session, OrderStatusHistoryModel) == 3


def test_an_order_for_an_unknown_customer_or_vehicle_is_a_404_and_stores_nothing(
    admin_client: TestClient, customer: Customer, vehicle: Vehicle, session: Session
) -> None:
    no_customer = admin_client.post(ORDERS, json={"customer_id": str(uuid4()), "vehicle_id": str(vehicle.id)})
    no_vehicle = admin_client.post(ORDERS, json={"customer_id": str(customer.id), "vehicle_id": str(uuid4())})

    assert (no_customer.status_code, no_vehicle.status_code) == (404, 404)
    assert no_customer.headers["content-type"] == "application/problem+json"
    assert no_customer.json() == problem(404, "Not Found", "Customer not found")
    assert no_vehicle.json() == problem(404, "Not Found", "Vehicle not found")
    assert _nothing_was_stored(session)


def test_an_order_for_a_vehicle_of_another_customer_is_a_409_and_stores_nothing(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    other = store_customer(session, "Customer 2")
    foreign = store_vehicle(session, other.id)

    response = admin_client.post(ORDERS, json={"customer_id": str(customer.id), "vehicle_id": str(foreign.id)})

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(409, "Conflict", "The vehicle does not belong to that customer")
    assert _nothing_was_stored(session)


EARLY = "The promised date cannot be before the reception"


@pytest.mark.parametrize(
    ("fields", "detail"),
    [
        ({"received_at": "2026-12-14T09:00:00"}, "Invalid fields: received_at"),
        ({"received_at": "0001-01-01T00:00:00+14:00"}, "Invalid reception date"),
        ({"promised_at": "9999-12-31T23:59:59-14:00"}, "Invalid promised date"),
        ({"promised_at": "tomorrow"}, "Invalid fields: promised_at"),
        ({"odometer_km": -1}, "Invalid fields: odometer_km"),
        ({"odometer_km": 10_000_000}, "Invalid fields: odometer_km"),
        ({"odometer_km": 85_000.5}, "Invalid fields: odometer_km"),
        ({"fuel_level": "2/4"}, "Invalid fields: fuel_level"),
        ({"tower": "t" * 21}, "Invalid fields: tower"),
        ({"color_tag": "c" * 21}, "Invalid fields: color_tag"),
        ({"notify_phone": "123"}, "Invalid fields: notify_phone"),
        ({"notes": "n" * 2001}, "Invalid fields: notes"),
        ({"notes": "tab\there"}, "Invalid fields: notes"),
        ({"status": "finished"}, "Invalid fields: status"),
        ({"folio_number": 99}, "Invalid fields: folio_number"),
        ({"advisor_id": str(uuid4())}, "Invalid fields: advisor_id"),
        ({"delivered_at": "2026-12-14T09:00:00Z"}, "Invalid fields: delivered_at"),
        ({"payment_method": "check"}, "Invalid fields: payment_method"),
        ({"tracking_token": "x"}, "Invalid fields: tracking_token"),
        ({"customer_id": "1"}, "Invalid fields: customer_id"),
        ({"vehicle_id": None}, "Invalid fields: vehicle_id"),
    ],
)
def test_an_order_with_an_invalid_field_is_a_422_and_stores_nothing(
    admin_client: TestClient,
    vehicle: Vehicle,
    session: Session,
    fields: dict[str, object],
    detail: str,
) -> None:
    response = admin_client.post(ORDERS, json=_new_order(vehicle, **fields))

    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == detail
    assert _nothing_was_stored(session)


def test_a_folio_taken_by_another_order_is_a_409_and_stores_nothing_more(
    admin_client: TestClient,
    vehicle: Vehicle,
    spare_vehicle: Vehicle,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _create(admin_client, vehicle)
    # As if the number had been handed out twice: the unique index is what refuses the second order.
    monkeypatch.setattr(SqlAlchemyOrderRepository, "next_folio_number", lambda _: 1)

    response = admin_client.post(ORDERS, json=_new_order(spare_vehicle))

    assert response.status_code == 409, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(409, "Conflict", "That folio number was just taken; try again")
    session.rollback()
    assert (count(session, ServiceOrderModel), count(session, OrderStatusHistoryModel)) == (1, 1)
    assert len(audit_rows(session)) == 1


def test_orders_created_at_the_same_time_get_distinct_consecutive_folios(
    concurrent_app: FastAPI, engine: Engine
) -> None:
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
        customer = store_customer(session)
        vehicles = [store_vehicle(session, customer.id) for _ in range(12)]
    attempts = len(vehicles)
    barrier = Barrier(attempts)

    def receive(vehicle: Vehicle) -> tuple[int, int]:
        with TestClient(concurrent_app, base_url=BASE_URL) as client:
            assert login(client, staff.email).status_code == 200
            barrier.wait(timeout=60)
            response = client.post(ORDERS, json=_new_order(vehicle))
            return response.status_code, response.json().get("folio_number", 0)

    with ThreadPoolExecutor(attempts) as pool:
        results = list(pool.map(receive, vehicles))

    assert [code for code, _ in results] == [201] * attempts, results
    assert sorted(folio for _, folio in results) == list(range(1, attempts + 1))
    with Session(engine) as session:
        stored = list(session.scalars(select(ServiceOrderModel.folio_number).order_by(ServiceOrderModel.folio_number)))
        assert stored == list(range(1, attempts + 1))
        assert count(session, OrderStatusHistoryModel) == attempts
        assert len(audit_rows(session)) == attempts


def test_an_unknown_order_is_a_404_on_every_route_that_names_one(admin_client: TestClient, session: Session) -> None:
    unknown = f"{ORDERS}/{uuid4()}"

    responses = [
        admin_client.get(unknown),
        admin_client.patch(unknown, json={"tower": "3"}),
        admin_client.put(f"{unknown}/inventory", json={"items": []}),
    ]

    for response in responses:
        assert response.status_code == 404
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(404, "Not Found", "Order not found")
    assert admin_client.get(f"{ORDERS}/not-a-uuid").status_code == 422
    assert _nothing_was_stored(session)


def test_updating_changes_only_the_fields_sent_and_writes_the_difference_to_the_audit_trail(
    admin_client: TestClient,
    staff_client: TestClient,
    staff: User,
    vehicle: Vehicle,
    session: Session,
) -> None:
    created = _create(
        admin_client,
        vehicle,
        received_at="2026-12-14T09:00:00Z",
        odometer_km=85_000,
        tower="3",
        notes="noisy",
    )

    response = staff_client.patch(
        f"{ORDERS}/{created['id']}",
        json={
            "promised_at": "2026-12-15T09:00:00Z",
            "odometer_km": 85_010,
            "fuel_level": "3/4",
            "color_tag": " blue ",
            "notify_phone": "555 000 1111",
            "tower": None,
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == created | {
        "promised_at": "2026-12-15T09:00:00Z",
        "odometer_km": 85_010,
        "fuel_level": "3/4",
        "color_tag": "blue",
        "notify_phone": "555 000 1111",
    }
    row = stored_row(session, ServiceOrderModel, str(created["id"]))
    assert row is not None
    assert (row.promised_at, row.odometer_km, row.fuel_level, row.color_tag, row.notify_phone) == (
        datetime(2026, 12, 15, 9, 0, tzinfo=UTC),
        85_010,
        "3/4",
        "blue",
        "555 000 1111",
    )
    assert (row.tower, row.notes, row.folio_number, row.status) == ("3", "noisy", 1, "received")
    # The advisor is still who received the vehicle, not who edited the order.
    assert str(row.advisor_id) == created["advisor_id"]
    assert count(session, OrderStatusHistoryModel) == 1
    [_, entry] = audit_rows(session)
    assert audit_summary(entry) == (staff.id, "update", "service_order", row.id, row.id)
    assert entry.changes == {
        "promised_at": {"before": None, "after": "2026-12-15T09:00:00+00:00"},
        "odometer_km": {"before": 85_000, "after": 85_010},
        "fuel_level": {"before": None, "after": "3/4"},
        "color_tag": {"before": None, "after": "blue"},
        "notify_phone": {"before": None, "after": "555 000 1111"},
    }
    assert admin_client.get(f"{ORDERS}/{created['id']}").json() == response.json()


def test_an_empty_string_clears_the_optional_fields_and_an_unchanged_order_writes_no_audit_entry(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    created = _create(
        admin_client,
        vehicle,
        fuel_level="1/4",
        tower="3",
        color_tag="blue",
        notify_phone="5550001111",
        notes="x",
    )
    path = f"{ORDERS}/{created['id']}"

    same = admin_client.patch(path, json={"tower": " 3 ", "fuel_level": "1/4"})
    empty = admin_client.patch(path, json={})
    cleared = admin_client.patch(
        path, json={"fuel_level": "", "tower": "", "color_tag": " ", "notify_phone": "", "notes": ""}
    )

    assert (same.status_code, empty.status_code, cleared.status_code) == (200, 200, 200)
    assert same.json() == empty.json() == created
    assert cleared.json() == created | {
        "fuel_level": None,
        "tower": None,
        "color_tag": None,
        "notify_phone": None,
        "notes": None,
    }
    row = stored_row(session, ServiceOrderModel, str(created["id"]))
    assert row is not None
    assert (row.fuel_level, row.tower, row.color_tag, row.notify_phone, row.notes) == (None, None, None, None, None)
    assert [entry.action for entry in audit_rows(session)] == ["create", "update"]
    assert audit_rows(session)[1].changes["fuel_level"] == {"before": "1/4", "after": None}


@pytest.mark.parametrize(
    ("changes", "detail"),
    [
        ({"status": "finished"}, "Invalid fields: status"),
        ({"customer_id": str(uuid4())}, "Invalid fields: customer_id"),
        ({"vehicle_id": str(uuid4())}, "Invalid fields: vehicle_id"),
        ({"folio_number": 9}, "Invalid fields: folio_number"),
        ({"received_at": "2026-12-01T09:00:00"}, "Invalid fields: received_at"),
        ({"advisor_id": str(uuid4())}, "Invalid fields: advisor_id"),
        ({"promised_at": "2026-12-15T09:00:00"}, "Invalid fields: promised_at"),
        ({"odometer_km": -5}, "Invalid fields: odometer_km"),
        ({"fuel_level": "empty"}, "Invalid fields: fuel_level"),
        ({"notify_phone": "abc"}, "Invalid fields: notify_phone"),
        ({"color_tag": "c" * 21}, "Invalid fields: color_tag"),
    ],
)
def test_an_invalid_update_is_a_422_and_leaves_the_order_unchanged(
    admin_client: TestClient,
    vehicle: Vehicle,
    session: Session,
    changes: dict[str, object],
    detail: str,
) -> None:
    created = _create(admin_client, vehicle, received_at="2026-12-14T09:00:00Z", tower="3")

    response = admin_client.patch(f"{ORDERS}/{created['id']}", json=changes | {"tower": "4"})

    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == detail
    assert admin_client.get(f"{ORDERS}/{created['id']}").json() == created
    assert len(audit_rows(session)) == 1


def test_a_promised_date_before_the_reception_is_a_409_and_stores_nothing(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    given = {"received_at": "2026-12-14T09:00:00Z", "promised_at": "2026-12-14T08:59:59Z"}
    before_given_reception = admin_client.post(ORDERS, json=_new_order(vehicle, **given))
    before_now = admin_client.post(ORDERS, json=_new_order(vehicle, promised_at="2020-01-01T00:00:00Z"))

    for response in (before_given_reception, before_now):
        assert response.status_code == 409, response.text
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(409, "Conflict", EARLY)
    assert _nothing_was_stored(session)

    created = _create(admin_client, vehicle, received_at="2026-12-14T09:00:00Z", tower="3")
    updated = admin_client.patch(
        f"{ORDERS}/{created['id']}", json={"promised_at": "2026-12-14T08:00:00Z", "tower": "4"}
    )
    same_moment = admin_client.patch(f"{ORDERS}/{created['id']}", json={"promised_at": "2026-12-14T03:00:00-06:00"})

    assert updated.status_code == 409, updated.text
    assert updated.json() == problem(409, "Conflict", EARLY)
    assert same_moment.status_code == 200, same_moment.text
    assert same_moment.json() == created | {"promised_at": "2026-12-14T09:00:00Z"}
    assert len(audit_rows(session)) == 2


@pytest.mark.parametrize("status", ["delivered", "cancelled"])
def test_a_delivered_or_cancelled_order_cannot_be_edited(
    admin_client: TestClient, vehicle: Vehicle, session: Session, status: str
) -> None:
    created = _create(admin_client, vehicle, tower="3")
    antenna = _concepts(admin_client)["Antena"]
    _set_status(session, created["id"], status)

    updated = admin_client.patch(f"{ORDERS}/{created['id']}", json={"tower": "4"})
    inventory = admin_client.put(
        f"{ORDERS}/{created['id']}/inventory", json={"items": [{"concept_id": antenna, "present": True}]}
    )

    for response in (updated, inventory):
        assert response.status_code == 409, response.text
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(409, "Conflict", "A cancelled or delivered order cannot be edited")
    assert admin_client.get(f"{ORDERS}/{created['id']}").json() == created | {"status": status}
    assert count(session, OrderInventoryItemModel) == 0
    assert len(audit_rows(session)) == 1


def test_no_orders_route_deletes(admin_client: TestClient, vehicle: Vehicle, session: Session) -> None:
    created = _create(admin_client, vehicle)

    responses = [
        admin_client.delete(f"{ORDERS}/{created['id']}"),
        admin_client.delete(f"{ORDERS}/{created['id']}/inventory"),
        admin_client.delete(ORDERS),
    ]

    assert [response.status_code for response in responses] == [405, 405, 405]
    assert count(session, ServiceOrderModel) == 1


def test_the_catalog_lists_the_seeded_concepts_in_the_order_of_the_paper_form(admin_client: TestClient) -> None:
    response = admin_client.get(CONCEPTS)

    body = response.json()
    assert response.status_code == 200
    assert body["total"] == len(INVENTORY_CATALOG) == len(body["items"])
    fields = {"id", "section", "subsection", "name", "value_type", "position"}
    assert all(set(concept) == fields for concept in body["items"])
    assert all(UUID(concept["id"]).version == 4 for concept in body["items"])
    listed = [(c["position"], c["section"], c["subsection"], c["name"], c["value_type"]) for c in body["items"]]
    # Column by column and top to bottom as on the paper form, also where a heading sits in the middle.
    assert listed == [(position, *entry) for position, entry in enumerate(INVENTORY_CATALOG, start=1)]


def test_the_seeded_catalog_is_the_one_the_code_declares(session: Session) -> None:
    active = select(InventoryConceptModel).where(InventoryConceptModel.is_active)
    rows = session.scalars(active.order_by(InventoryConceptModel.position))

    stored = [(row.position, row.section, row.subsection, row.name, row.value_type, row.is_active) for row in rows]

    assert stored == [(position, *entry, True) for position, entry in enumerate(INVENTORY_CATALOG, start=1)]


def test_a_retired_concept_is_not_listed(admin_client: TestClient, retired_concept: UUID) -> None:
    body = admin_client.get(CONCEPTS).json()

    assert str(retired_concept) not in {concept["id"] for concept in body["items"]}
    assert body["total"] == len(INVENTORY_CATALOG)


def test_replacing_the_inventory_keeps_the_answers_about_retired_concepts(
    admin_client: TestClient, vehicle: Vehicle, session: Session, retired_concept: UUID
) -> None:
    created = _create(admin_client, vehicle)
    order_id = UUID(str(created["id"]))
    session.add(OrderInventoryItemModel(order_id=order_id, concept_id=retired_concept, present=True, note="old"))
    session.commit()
    antenna = _concepts(admin_client)["Antena"]
    path = f"{ORDERS}/{order_id}/inventory"
    kept = {"concept_id": str(retired_concept), "present": True, "note": "old"}

    # The screen offers only the concepts in use, so it never sends the retired one.
    answered = admin_client.put(path, json={"items": [{"concept_id": antenna, "present": True}]})
    emptied = admin_client.put(path, json={"items": []})

    assert answered.status_code == 200, answered.text
    assert answered.json()["inventory"] == [{"concept_id": antenna, "present": True, "note": None}, kept]
    assert emptied.json()["inventory"] == [kept]
    [_, first, second] = audit_rows(session)
    assert first.changes == {f"{antenna}.present": {"before": None, "after": True}}
    assert second.changes == {f"{antenna}.present": {"before": True, "after": None}}


def test_the_inventory_of_an_order_is_replaced_as_a_whole_and_audited(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session
) -> None:
    created = _create(admin_client, vehicle)
    concepts = _concepts(admin_client)
    antenna, glass, others, jack = (concepts[name] for name in ("Antena", "Cristales", "Otras", "Gato"))
    path = f"{ORDERS}/{created['id']}/inventory"

    first = admin_client.put(
        path,
        json={
            "items": [
                {"concept_id": jack, "present": True, "note": ""},
                {"concept_id": glass, "present": False, "note": " cracked "},
                {"concept_id": antenna, "present": True},
            ]
        },
    )
    second = admin_client.put(
        path,
        json={
            "items": [
                {"concept_id": others, "note": "roof rack", "present": None},
                {"concept_id": antenna, "present": False, "note": None},
            ]
        },
    )

    assert (first.status_code, second.status_code) == (200, 200), second.text
    # Read back in the order of the catalog, not in the order they were sent.
    assert first.json() == created | {
        "inventory": [
            {"concept_id": antenna, "present": True, "note": None},
            {"concept_id": glass, "present": False, "note": "cracked"},
            {"concept_id": jack, "present": True, "note": None},
        ]
    }
    assert second.json()["inventory"] == [
        {"concept_id": antenna, "present": False, "note": None},
        {"concept_id": others, "present": None, "note": "roof rack"},
    ]
    assert admin_client.get(f"{ORDERS}/{created['id']}").json() == second.json()
    rows = list(session.scalars(select(OrderInventoryItemModel)))
    assert {(str(row.order_id), str(row.concept_id), row.present, row.note) for row in rows} == {
        (created["id"], antenna, False, None),
        (created["id"], others, None, "roof rack"),
    }
    assert all(row.id.version == 4 for row in rows)
    [_, stored, replaced] = audit_rows(session)
    order_id = UUID(str(created["id"]))
    assert audit_summary(stored) == (admin.id, "update", "order_inventory", order_id, order_id)
    assert audit_summary(replaced) == audit_summary(stored)
    assert stored.changes == {
        f"{antenna}.present": {"before": None, "after": True},
        f"{glass}.present": {"before": None, "after": False},
        f"{glass}.note": {"before": None, "after": "cracked"},
        f"{jack}.present": {"before": None, "after": True},
    }
    assert replaced.changes == {
        f"{antenna}.present": {"before": True, "after": False},
        f"{glass}.present": {"before": False, "after": None},
        f"{glass}.note": {"before": "cracked", "after": None},
        f"{jack}.present": {"before": True, "after": None},
        f"{others}.note": {"before": None, "after": "roof rack"},
    }


def test_the_same_inventory_writes_no_audit_entry_and_an_empty_one_clears_it(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    created = _create(admin_client, vehicle)
    antenna = _concepts(admin_client)["Antena"]
    path = f"{ORDERS}/{created['id']}/inventory"
    items = {"items": [{"concept_id": antenna, "present": True}]}

    first, again = admin_client.put(path, json=items), admin_client.put(path, json=items)
    cleared = admin_client.put(path, json={"items": []})

    assert (first.status_code, again.status_code, cleared.status_code) == (200, 200, 200)
    assert again.json() == first.json()
    assert cleared.json() == created
    assert count(session, OrderInventoryItemModel) == 0
    assert [(entry.action, entry.entity_type) for entry in audit_rows(session)] == [
        ("create", "service_order"),
        ("update", "order_inventory"),
        ("update", "order_inventory"),
    ]


def test_an_inventory_with_an_invalid_item_is_a_422_and_leaves_the_stored_one_as_it_was(
    admin_client: TestClient, vehicle: Vehicle, session: Session, retired_concept: UUID
) -> None:
    created = _create(admin_client, vehicle)
    concepts = _concepts(admin_client)
    antenna, others = concepts["Antena"], concepts["Otras"]
    path = f"{ORDERS}/{created['id']}/inventory"
    stored = admin_client.put(path, json={"items": [{"concept_id": antenna, "present": True}]}).json()
    valid = {"concept_id": concepts["Cristales"], "present": True}
    yes, no = {"concept_id": antenna, "present": True}, {"concept_id": antenna, "present": False}
    text_needs_note = "A text concept needs a note and no yes or no"
    cases: list[tuple[object, str]] = [
        ([valid, {"concept_id": str(uuid4()), "present": True}], "Unknown inventory concept"),
        ([valid, {"concept_id": str(retired_concept), "present": True}], "Unknown inventory concept"),
        ([valid, yes, no], "An inventory concept is repeated"),
        ([valid, {"concept_id": antenna}], "A yes/no concept needs yes or no"),
        ([valid, {"concept_id": antenna, "present": None, "note": "x"}], "A yes/no concept needs yes or no"),
        ([valid, {"concept_id": others, "present": True, "note": "x"}], text_needs_note),
        ([valid, {"concept_id": others, "note": " "}], text_needs_note),
        ([valid, {"concept_id": antenna, "present": "yes"}], "Invalid fields: present"),
        ([valid, {"concept_id": antenna, "present": 1}], "Invalid fields: present"),
        ([valid, {"concept_id": antenna, "present": True, "note": "n" * 201}], "Invalid fields: note"),
        ([valid, {"concept_id": antenna, "present": True, "price": 1}], "Invalid fields: price"),
        ([valid, {"present": True}], "Invalid fields: concept_id"),
        (None, "Invalid fields: items"),
    ]

    for items, detail in cases:
        response = admin_client.put(path, json={"items": items})
        assert response.status_code == 422, (items, response.text)
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["detail"] == detail
    assert admin_client.put(path, json=[valid]).status_code == 422
    assert admin_client.put(path, json={"items": [valid], "order_id": str(uuid4())}).status_code == 422

    assert admin_client.get(f"{ORDERS}/{created['id']}").json() == stored
    assert count(session, OrderInventoryItemModel) == 1
    assert len(audit_rows(session)) == 2


def test_orders_are_listed_newest_first_and_filtered(
    admin_client: TestClient, customer: Customer, vehicle: Vehicle, session: Session
) -> None:
    other = store_customer(session, "Customer 2")
    second = store_vehicle(session, customer.id, plates="ABC7891")
    truck = store_vehicle(session, other.id, brand="Ford", model="Ranger", plates="XYZ99")
    now = datetime.now(UTC)
    oldest = _create(admin_client, vehicle, received_at=(now - timedelta(days=2)).isoformat())
    middle = _create(admin_client, truck, received_at=(now - timedelta(days=1)).isoformat())
    newest = _create(admin_client, second)
    _set_status(session, middle["id"], "finished")

    everything = admin_client.get(ORDERS)
    page = admin_client.get(ORDERS, params={"limit": 1, "cursor": newest["id"]})

    assert everything.status_code == 200
    assert (_folios(everything.json()), everything.json()["total"]) == ([3, 2, 1], 3)
    assert all(set(item) == LIST_FIELDS for item in everything.json()["items"])
    assert everything.json()["items"][0] == {key: newest[key] for key in LIST_FIELDS}
    assert everything.json()["items"][2] == {key: oldest[key] for key in LIST_FIELDS}
    assert page.json() == {
        "items": [{key: middle[key] for key in LIST_FIELDS} | {"status": "finished"}],
        "total": 3,
        "next_cursor": middle["id"],
    }
    assert page.json()["items"][0]["customer"] == NO_CUSTOMER_DATA | {
        "id": str(other.id),
        "name": "Customer 2",
        "phone": "5551234567",
    }
    assert page.json()["items"][0]["vehicle"]["plates"] == "XYZ99"

    def listed(**params: object) -> tuple[list[int], int]:
        body = admin_client.get(ORDERS, params=params).json()
        return _folios(body), body["total"]

    assert listed(status="finished") == ([2], 1)
    assert listed(status="received") == ([3, 1], 2)
    assert listed(customer_id=str(customer.id)) == ([3, 1], 2)
    assert listed(vehicle_id=str(truck.id)) == ([2], 1)
    assert listed(customer_id=str(customer.id), vehicle_id=str(truck.id)) == ([], 0)
    assert listed(customer_id=str(uuid4())) == ([], 0)
    assert listed(q="2") == ([2], 1)
    assert listed(q=" customer 1 ") == ([3, 1], 2)
    assert listed(q="CUSTOMER") == ([3, 2, 1], 3)
    assert listed(q="xyz-99") == ([2], 1)
    assert listed(q="abc 78") == ([3, 1], 2)
    assert listed(q="nothing") == ([], 0)
    assert listed(q="  ") == ([3, 2, 1], 3)
    assert listed(q="customer", status="received", limit=1) == ([3], 2)
    # Neither the phone of the customer nor the brand of the vehicle is searched.
    assert listed(q="5551234567") == ([], 0)
    assert listed(q="ford") == ([], 0)
    assert listed(q="99999999999999999999") == ([], 0)


@pytest.mark.parametrize(
    "params",
    [
        {"status": "open"},
        {"customer_id": "1"},
        {"vehicle_id": "x"},
        {"limit": 0},
        {"limit": 101},
        {"cursor": "1"},
        {"q": "x" * 101},
    ],
)
def test_an_invalid_listing_filter_is_a_422(admin_client: TestClient, params: dict[str, object]) -> None:
    response = admin_client.get(ORDERS, params=params)

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {next(iter(params))}"
