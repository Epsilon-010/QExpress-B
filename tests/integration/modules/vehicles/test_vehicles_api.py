from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.customers.domain.customer import Customer
from app.modules.users.domain.user import User
from app.modules.vehicles.infrastructure.models import VehicleModel
from tests.integration.modules.support import (
    audit_rows,
    audit_summary,
    count,
    problem,
    store_customer,
    store_vehicle,
    stored_row,
)

VEHICLES = "/api/v1/vehicles"
VEHICLE_FIELDS = {
    "id",
    "customer_id",
    "brand",
    "model",
    "type",
    "color",
    "plates",
    "vin",
    "engine_number",
    "created_at",
}
VIN = "3N1CN7AD5KL812345"
ROUTES = [
    ("GET", VEHICLES, None),
    ("POST", VEHICLES, {"customer_id": str(uuid4()), "brand": "Nissan", "model": "Versa"}),
    ("GET", f"{VEHICLES}/{uuid4()}", None),
    ("PATCH", f"{VEHICLES}/{uuid4()}", {"brand": "Ford"}),
]
ROUTE_IDS = ["list", "create", "get", "update"]


@pytest.fixture
def customer(session: Session) -> Customer:
    return store_customer(session)


def _new_vehicle(customer: Customer, **fields: object) -> dict[str, object]:
    return {"customer_id": str(customer.id), "brand": "Nissan", "model": "Versa"} | fields


def _ids(response_body: dict[str, list[dict[str, str]]]) -> list[str]:
    return [vehicle["id"] for vehicle in response_body["items"]]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=ROUTE_IDS)
def test_an_anonymous_caller_cannot_use_any_vehicles_route(
    client: TestClient, session: Session, method: str, path: str, body: dict[str, str] | None
) -> None:
    response = client.request(method, path, json=body)

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(401, "Unauthorized", "Not authenticated")
    assert count(session, VehicleModel) == 0


def test_staff_can_use_every_vehicles_route(
    staff_client: TestClient, staff: User, customer: Customer, session: Session
) -> None:
    created = staff_client.post(VEHICLES, json=_new_vehicle(customer))
    vehicle_id = created.json()["id"]
    listed = staff_client.get(VEHICLES)
    read = staff_client.get(f"{VEHICLES}/{vehicle_id}")
    updated = staff_client.patch(f"{VEHICLES}/{vehicle_id}", json={"color": "red"})

    assert (created.status_code, listed.status_code, read.status_code, updated.status_code) == (201, 200, 200, 200)
    assert listed.json() == {"items": [created.json()], "total": 1, "next_cursor": None}
    assert read.json() == created.json()
    assert updated.json() == created.json() | {"color": "red"}
    assert [audit_summary(entry) for entry in audit_rows(session)] == [
        (staff.id, "create", "vehicle", UUID(vehicle_id), None),
        (staff.id, "update", "vehicle", UUID(vehicle_id), None),
    ]


def test_an_admin_creates_a_vehicle_with_a_backend_id_and_an_audit_entry(
    admin_client: TestClient, admin: User, customer: Customer, session: Session
) -> None:
    response = admin_client.post(
        VEHICLES,
        json=_new_vehicle(
            customer,
            brand=" Nissan ",
            model=" Versa ",
            type=" sedan ",
            color=" red ",
            plates=" abc-12 34 ",
            vin=f" {VIN.lower()} ",
            engine_number=" HR16-123456 ",
        ),
    )

    body = response.json()
    expected = {
        "customer_id": str(customer.id),
        "brand": "Nissan",
        "model": "Versa",
        "type": "sedan",
        "color": "red",
        "plates": "ABC1234",
        "vin": VIN,
        "engine_number": "HR16-123456",
    }
    assert response.status_code == 201
    assert set(body) == VEHICLE_FIELDS
    assert UUID(body["id"]).version == 4
    assert {key: body[key] for key in expected} == expected
    row = stored_row(session, VehicleModel, body["id"])
    assert row is not None
    assert {key: str(getattr(row, key)) for key in expected} == expected
    assert row.created_at.utcoffset() is not None
    [entry] = audit_rows(session)
    assert audit_summary(entry) == (admin.id, "create", "vehicle", row.id, None)
    assert entry.changes == {key: {"before": None, "after": value} for key, value in expected.items()}


def test_a_vehicle_needs_only_customer_brand_and_model_and_blank_optional_text_is_stored_as_null(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    minimal = admin_client.post(VEHICLES, json=_new_vehicle(customer))
    blank = admin_client.post(
        VEHICLES, json=_new_vehicle(customer, type="", color=" ", plates="", vin="  ", engine_number="")
    )

    assert (minimal.status_code, blank.status_code) == (201, 201)
    for response in (minimal, blank):
        row = stored_row(session, VehicleModel, response.json()["id"])
        assert row is not None
        assert (row.type, row.color, row.plates, row.vin, row.engine_number) == (None, None, None, None, None)
        assert {response.json()[key] for key in ("type", "color", "plates", "vin", "engine_number")} == {None}


def test_several_vehicles_without_vin_are_allowed(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    first = admin_client.post(VEHICLES, json=_new_vehicle(customer))
    second = admin_client.post(VEHICLES, json=_new_vehicle(customer, vin=""))
    third = admin_client.post(VEHICLES, json=_new_vehicle(customer, vin=None))

    assert (first.status_code, second.status_code, third.status_code) == (201, 201, 201)
    assert count(session, VehicleModel) == 3


def test_a_vehicle_for_an_unknown_customer_is_a_404_and_stores_nothing(
    admin_client: TestClient, session: Session
) -> None:
    response = admin_client.post(VEHICLES, json={"customer_id": str(uuid4()), "brand": "Nissan", "model": "Versa"})

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(404, "Not Found", "Customer not found")
    assert count(session, VehicleModel) == 0
    assert audit_rows(session) == []


def test_a_duplicate_vin_on_create_is_a_409_and_stores_nothing(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    store_vehicle(session, customer.id, vin=VIN)

    response = admin_client.post(VEHICLES, json=_new_vehicle(customer, model="Sentra", vin=f" {VIN.lower()} "))

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(409, "Conflict", "That serial number is already registered")
    assert count(session, VehicleModel) == 1
    assert audit_rows(session) == []
    assert admin_client.get(VEHICLES).json()["total"] == 1


def test_a_duplicate_vin_on_update_is_a_409_and_leaves_the_vehicle_unchanged(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    store_vehicle(session, customer.id, vin=VIN)
    other = store_vehicle(session, customer.id, model="Sentra", vin="OTHER12345")

    response = admin_client.patch(f"{VEHICLES}/{other.id}", json={"vin": VIN, "color": "blue"})

    assert response.status_code == 409
    assert response.json() == problem(409, "Conflict", "That serial number is already registered")
    row = stored_row(session, VehicleModel, other.id)
    assert row is not None
    assert (row.model, row.vin, row.color) == ("Sentra", "OTHER12345", None)
    assert audit_rows(session) == []
    assert admin_client.get(f"{VEHICLES}/{other.id}").json()["vin"] == "OTHER12345"


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"customer_id": "not-a-uuid"}, "customer_id"),
        ({"customer_id": None}, "customer_id"),
        ({"brand": "   "}, "brand"),
        ({"brand": "x" * 61}, "brand"),
        ({"model": ""}, "model"),
        ({"type": "x" * 61}, "type"),
        ({"color": "x" * 41}, "color"),
        ({"plates": "A" * 16}, "plates"),
        ({"plates": "ABC_123"}, "plates"),
        ({"vin": "ABC"}, "vin"),
        ({"vin": "A" * 18}, "vin"),
        ({"vin": "3N1CN-7AD5"}, "vin"),
        ({"engine_number": "x" * 41}, "engine_number"),
        ({"id": str(uuid4())}, "id"),
        ({"customer": {"name": "Customer 1"}}, "customer"),
    ],
)
def test_invalid_input_is_a_422_that_names_the_field_and_stores_nothing(
    admin_client: TestClient, customer: Customer, session: Session, change: dict[str, object], field: str
) -> None:
    response = admin_client.post(VEHICLES, json=_new_vehicle(customer) | change)

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {field}"
    assert count(session, VehicleModel) == 0
    assert audit_rows(session) == []


def test_vehicles_are_listed_in_pages_by_customer_and_the_total_counts_every_match(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    second_customer = store_customer(session, "Customer 2")
    versa = store_vehicle(session, customer.id, plates="ABC1234")
    sentra = store_vehicle(session, customer.id, model="Sentra", vin=VIN)
    ranger = store_vehicle(session, second_customer.id, brand="Ford", model="Ranger")

    everything = admin_client.get(VEHICLES)
    after_sentra = {"customer_id": str(customer.id), "limit": 1, "cursor": str(sentra.id)}
    of_first = admin_client.get(VEHICLES, params=after_sentra)
    of_nobody = admin_client.get(VEHICLES, params={"customer_id": str(uuid4())})

    assert everything.status_code == 200
    assert set(everything.json()) == {"items", "total", "next_cursor"}
    assert (_ids(everything.json()), everything.json()["total"]) == ([str(ranger.id), str(sentra.id), str(versa.id)], 3)
    assert all(set(vehicle) == VEHICLE_FIELDS for vehicle in everything.json()["items"])
    assert everything.json()["items"][0]["customer_id"] == str(second_customer.id)
    assert (_ids(of_first.json()), of_first.json()["total"]) == ([str(versa.id)], 2)
    assert of_nobody.json() == {"items": [], "total": 0, "next_cursor": None}
    assert admin_client.get(f"{VEHICLES}/{ranger.id}").json() == everything.json()["items"][0]


def test_a_search_matches_plates_or_vin_normalized_and_brand_or_model_as_text(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    second_customer = store_customer(session, "Customer 2")
    versa = store_vehicle(session, customer.id, plates="ABC1234")
    sentra = store_vehicle(session, customer.id, model="Sentra", vin=VIN)
    ranger = store_vehicle(session, second_customer.id, brand="Ford", model="Ranger", plates="XYZ99")

    def found(q: str, **params: str) -> list[str]:
        response = admin_client.get(VEHICLES, params={"q": q} | params)
        assert response.status_code == 200
        assert response.json()["total"] == len(response.json()["items"])
        return _ids(response.json())

    assert found("abc-12 34") == [str(versa.id)]
    assert found("xyz 99") == [str(ranger.id)]
    assert found(VIN.lower()) == [str(sentra.id)]
    assert found("kl-812") == [str(sentra.id)]
    assert found("NISSAN") == [str(sentra.id), str(versa.id)]
    assert found("ford ran") == [str(ranger.id)]
    assert found("nissan", customer_id=str(second_customer.id)) == []
    assert found("%") == []
    assert found("   ") == [str(ranger.id), str(sentra.id), str(versa.id)]


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 101}, "limit"),
        ({"cursor": "1"}, "cursor"),
        ({"customer_id": "not-a-uuid"}, "customer_id"),
        ({"q": "x" * 101}, "q"),
        ({"q": "bad\x00text"}, "q"),
    ],
)
def test_an_invalid_listing_parameter_is_a_422(admin_client: TestClient, params: dict[str, object], field: str) -> None:
    response = admin_client.get(VEHICLES, params=params)

    assert response.status_code == 422
    assert response.json()["detail"] == f"Invalid fields: {field}"


@pytest.mark.parametrize("method", ["GET", "PATCH"])
def test_an_unknown_vehicle_is_a_404(admin_client: TestClient, session: Session, method: str) -> None:
    response = admin_client.request(
        method, f"{VEHICLES}/{uuid4()}", json={"brand": "Nobody"} if method == "PATCH" else None
    )

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(404, "Not Found", "Vehicle not found")
    assert audit_rows(session) == []


def test_an_update_stores_only_the_sent_fields_and_audits_before_and_after(
    admin_client: TestClient, admin: User, customer: Customer, session: Session
) -> None:
    vehicle = store_vehicle(session, customer.id, color="red", plates="ABC1234")

    response = admin_client.patch(
        f"{VEHICLES}/{vehicle.id}", json={"model": " Sentra ", "plates": "xyz-99", "vin": VIN.lower(), "color": None}
    )

    assert response.status_code == 200
    assert set(response.json()) == VEHICLE_FIELDS
    row = stored_row(session, VehicleModel, vehicle.id)
    assert row is not None
    assert (row.customer_id, row.brand, row.model, row.color, row.plates, row.vin) == (
        customer.id,
        "Nissan",
        "Sentra",
        "red",
        "XYZ99",
        VIN,
    )
    assert {key: response.json()[key] for key in ("model", "color", "plates", "vin")} == {
        "model": "Sentra",
        "color": "red",
        "plates": "XYZ99",
        "vin": VIN,
    }
    [entry] = audit_rows(session)
    assert audit_summary(entry) == (admin.id, "update", "vehicle", vehicle.id, None)
    assert entry.changes == {
        "model": {"before": "Versa", "after": "Sentra"},
        "plates": {"before": "ABC1234", "after": "XYZ99"},
        "vin": {"before": None, "after": VIN},
    }


def test_a_vehicle_moves_to_another_existing_customer(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    second_customer = store_customer(session, "Customer 2")
    vehicle = store_vehicle(session, customer.id)

    response = admin_client.patch(f"{VEHICLES}/{vehicle.id}", json={"customer_id": str(second_customer.id)})

    assert response.status_code == 200
    assert response.json()["customer_id"] == str(second_customer.id)
    row = stored_row(session, VehicleModel, vehicle.id)
    assert row is not None
    assert row.customer_id == second_customer.id
    [entry] = audit_rows(session)
    assert entry.changes == {"customer_id": {"before": str(customer.id), "after": str(second_customer.id)}}


def test_moving_a_vehicle_to_an_unknown_customer_is_a_404_and_changes_nothing(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    vehicle = store_vehicle(session, customer.id)

    response = admin_client.patch(f"{VEHICLES}/{vehicle.id}", json={"customer_id": str(uuid4()), "brand": "Ford"})

    assert response.status_code == 404
    assert response.json() == problem(404, "Not Found", "Customer not found")
    row = stored_row(session, VehicleModel, vehicle.id)
    assert row is not None
    assert (row.customer_id, row.brand) == (customer.id, "Nissan")
    assert audit_rows(session) == []


def test_an_empty_string_clears_the_optional_fields(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    vehicle = store_vehicle(
        session, customer.id, type="sedan", color="red", plates="ABC1234", vin=VIN, engine_number="HR16-123456"
    )

    response = admin_client.patch(
        f"{VEHICLES}/{vehicle.id}", json={"type": "", "color": " ", "plates": "", "vin": "", "engine_number": ""}
    )

    assert response.status_code == 200
    row = stored_row(session, VehicleModel, vehicle.id)
    assert row is not None
    assert (row.type, row.color, row.plates, row.vin, row.engine_number) == (None, None, None, None, None)
    [entry] = audit_rows(session)
    assert entry.changes == {
        "type": {"before": "sedan", "after": None},
        "color": {"before": "red", "after": None},
        "plates": {"before": "ABC1234", "after": None},
        "vin": {"before": VIN, "after": None},
        "engine_number": {"before": "HR16-123456", "after": None},
    }


def test_an_update_that_changes_nothing_writes_no_audit_entry(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    vehicle = store_vehicle(session, customer.id, plates="ABC1234", vin=VIN)

    same = admin_client.patch(
        f"{VEHICLES}/{vehicle.id}",
        json={"customer_id": str(customer.id), "brand": "Nissan", "plates": "abc 1234", "vin": VIN.lower()},
    )
    empty = admin_client.patch(f"{VEHICLES}/{vehicle.id}", json={})

    assert (same.status_code, empty.status_code) == (200, 200)
    assert same.json() == empty.json()
    assert audit_rows(session) == []


def test_an_invalid_update_is_a_422_and_leaves_the_vehicle_as_it_was(
    admin_client: TestClient, customer: Customer, session: Session
) -> None:
    vehicle = store_vehicle(session, customer.id)

    for change, field in [({"brand": ""}, "brand"), ({"vin": "AB"}, "vin"), ({"id": "1"}, "id")]:
        response = admin_client.patch(f"{VEHICLES}/{vehicle.id}", json={"color": "red"} | change)
        assert response.status_code == 422
        assert response.json()["detail"] == f"Invalid fields: {field}"

    row = stored_row(session, VehicleModel, vehicle.id)
    assert row is not None
    assert (row.brand, row.color, row.vin) == ("Nissan", None, None)
    assert audit_rows(session) == []


def test_a_vehicle_cannot_be_deleted(admin_client: TestClient, customer: Customer, session: Session) -> None:
    vehicle = store_vehicle(session, customer.id)

    response = admin_client.delete(f"{VEHICLES}/{vehicle.id}")

    assert response.status_code == 405
    assert stored_row(session, VehicleModel, vehicle.id) is not None


def test_every_vehicles_route_documents_its_error_answers(app: FastAPI) -> None:
    document = app.openapi()
    expected = {
        ("get", VEHICLES): {"200", "401", "403", "404"},
        ("post", VEHICLES): {"201", "401", "403", "404", "409"},
        ("get", f"{VEHICLES}/{{vehicle_id}}"): {"200", "401", "403", "404"},
        ("patch", f"{VEHICLES}/{{vehicle_id}}"): {"200", "401", "403", "404", "409"},
    }

    for (method, path), statuses in expected.items():
        assert set(document["paths"][path][method]["responses"]) == statuses | {"422", "4XX"}, (method, path)
    assert set(document["paths"][VEHICLES]) == {"get", "post"}
    assert set(document["paths"][f"{VEHICLES}/{{vehicle_id}}"]) == {"get", "patch"}
    assert document["components"]["schemas"]["VehicleCreate"]["additionalProperties"] is False
    assert document["components"]["schemas"]["VehicleUpdate"]["additionalProperties"] is False
    assert set(document["components"]["schemas"]["VehicleOut"]["properties"]) == VEHICLE_FIELDS
    assert set(document["components"]["schemas"]["VehiclePage"]["properties"]) == {"items", "total", "next_cursor"}
