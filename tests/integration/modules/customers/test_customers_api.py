from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.customers.infrastructure.models import CustomerModel
from app.modules.users.domain.user import User
from tests.integration.modules.support import (
    audit_rows,
    audit_summary,
    count,
    problem,
    store_customer,
    stored_row,
)

CUSTOMERS = "/api/v1/customers"
CUSTOMER_FIELDS = {"id", "name", "phone", "address", "postal_code", "rfc", "created_at"}
NEW_CUSTOMER = {
    "name": "Customer 1",
    "phone": "(555) 123-4567",
    "address": "1 Main Street",
    "postal_code": "01000",
    "rfc": "xaxx010101000",
}
ROUTES = [
    ("GET", CUSTOMERS, None),
    ("POST", CUSTOMERS, NEW_CUSTOMER),
    ("GET", f"{CUSTOMERS}/{uuid4()}", None),
    ("PATCH", f"{CUSTOMERS}/{uuid4()}", {"name": "Customer 9"}),
]
ROUTE_IDS = ["list", "create", "get", "update"]


def _ids(response_body: dict[str, list[dict[str, str]]]) -> list[str]:
    return [customer["id"] for customer in response_body["items"]]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=ROUTE_IDS)
def test_an_anonymous_caller_cannot_use_any_customers_route(
    client: TestClient, session: Session, method: str, path: str, body: dict[str, str] | None
) -> None:
    response = client.request(method, path, json=body)

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(401, "Unauthorized", "Not authenticated")
    assert count(session, CustomerModel) == 0


def test_staff_can_use_every_customers_route(staff_client: TestClient, staff: User, session: Session) -> None:
    created = staff_client.post(CUSTOMERS, json=NEW_CUSTOMER)
    customer_id = created.json()["id"]
    listed = staff_client.get(CUSTOMERS)
    read = staff_client.get(f"{CUSTOMERS}/{customer_id}")
    updated = staff_client.patch(f"{CUSTOMERS}/{customer_id}", json={"name": "Customer 9"})

    assert (created.status_code, listed.status_code, read.status_code, updated.status_code) == (201, 200, 200, 200)
    assert listed.json() == {"items": [created.json()], "total": 1, "next_cursor": None}
    assert read.json() == created.json()
    assert updated.json() == created.json() | {"name": "Customer 9"}
    assert [audit_summary(entry) for entry in audit_rows(session)] == [
        (staff.id, "create", "customer", UUID(customer_id), None),
        (staff.id, "update", "customer", UUID(customer_id), None),
    ]


def test_an_admin_creates_a_customer_with_a_backend_id_and_an_audit_entry(
    admin_client: TestClient, admin: User, session: Session
) -> None:
    response = admin_client.post(
        CUSTOMERS,
        json={
            "name": "  Customer 1 ",
            "phone": " (555) 123-4567 ",
            "address": " 1 Main Street ",
            "postal_code": " 01000 ",
            "rfc": " xaxx010101000 ",
        },
    )

    body = response.json()
    expected = {
        "name": "Customer 1",
        "phone": "(555) 123-4567",
        "address": "1 Main Street",
        "postal_code": "01000",
        "rfc": "XAXX010101000",
    }
    assert response.status_code == 201
    assert set(body) == CUSTOMER_FIELDS
    assert UUID(body["id"]).version == 4
    assert {key: body[key] for key in expected} == expected
    row = stored_row(session, CustomerModel, body["id"])
    assert row is not None
    assert {key: getattr(row, key) for key in expected} == expected
    assert row.created_at.utcoffset() is not None
    [entry] = audit_rows(session)
    assert audit_summary(entry) == (admin.id, "create", "customer", row.id, None)
    assert entry.changes == {key: {"before": None, "after": value} for key, value in expected.items()}


def test_a_customer_needs_only_a_name_and_blank_optional_text_is_stored_as_null(
    admin_client: TestClient, session: Session
) -> None:
    minimal = admin_client.post(CUSTOMERS, json={"name": "Customer 1"})
    blank = admin_client.post(
        CUSTOMERS, json={"name": "Customer 2", "phone": " ", "address": " ", "postal_code": "", "rfc": "  "}
    )

    assert (minimal.status_code, blank.status_code) == (201, 201)
    for response in (minimal, blank):
        row = stored_row(session, CustomerModel, response.json()["id"])
        assert row is not None
        assert (row.phone, row.address, row.postal_code, row.rfc) == (None, None, None, None)
        assert {response.json()[key] for key in ("phone", "address", "postal_code", "rfc")} == {None}
    # A search written like a phone skips them instead of failing.
    assert admin_client.get(CUSTOMERS, params={"q": "555"}).json() == {"items": [], "total": 0, "next_cursor": None}


def test_several_customers_may_share_the_same_name_and_phone(admin_client: TestClient, session: Session) -> None:
    first = admin_client.post(CUSTOMERS, json=NEW_CUSTOMER)
    second = admin_client.post(CUSTOMERS, json=NEW_CUSTOMER)

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["id"] != second.json()["id"]
    assert count(session, CustomerModel) == 2


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"name": "   "}, "name"),
        ({"name": "x" * 161}, "name"),
        ({"phone": "12345"}, "phone"),
        ({"address": "x" * 301}, "address"),
        ({"address": "two\nlines"}, "address"),
        ({"postal_code": "1234"}, "postal_code"),
        ({"postal_code": "12a45"}, "postal_code"),
        ({"rfc": "XAXX01010100"[:11]}, "rfc"),
        ({"rfc": "XAXX-10101000"}, "rfc"),
        ({"id": str(uuid4())}, "id"),
    ],
)
def test_invalid_input_is_a_422_that_names_the_field_and_stores_nothing(
    admin_client: TestClient, session: Session, change: dict[str, object], field: str
) -> None:
    response = admin_client.post(CUSTOMERS, json=NEW_CUSTOMER | change)

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {field}"
    assert count(session, CustomerModel) == 0
    assert audit_rows(session) == []


def test_customers_are_listed_by_name_in_pages_and_the_total_counts_every_match(
    admin_client: TestClient, session: Session
) -> None:
    third = store_customer(session, "Customer 3")
    first = store_customer(session, "customer 1")
    second = store_customer(session, "Customer 2")
    other = store_customer(session, "Other")

    everything = admin_client.get(CUSTOMERS)
    page = admin_client.get(CUSTOMERS, params={"q": "customer", "limit": 2, "cursor": str(first.id)})
    beyond = admin_client.get(CUSTOMERS, params={"q": "customer", "cursor": str(third.id)})

    assert everything.status_code == 200
    assert set(everything.json()) == {"items", "total", "next_cursor"}
    assert _ids(everything.json()) == [str(first.id), str(second.id), str(third.id), str(other.id)]
    assert everything.json()["total"] == 4
    assert all(set(customer) == CUSTOMER_FIELDS for customer in everything.json()["items"])
    assert (_ids(page.json()), page.json()["total"]) == ([str(second.id), str(third.id)], 3)
    assert beyond.json() == {"items": [], "total": 3, "next_cursor": None}
    assert admin_client.get(f"{CUSTOMERS}/{other.id}").json() == everything.json()["items"][3]


def test_the_default_page_has_25_customers(admin_client: TestClient, session: Session) -> None:
    for number in range(27):
        store_customer(session, f"Customer {number:02}")

    response = admin_client.get(CUSTOMERS)

    assert (len(response.json()["items"]), response.json()["total"]) == (25, 27)


def test_a_search_matches_name_phone_digits_or_rfc(admin_client: TestClient, session: Session) -> None:
    by_name = store_customer(session, "Garage North", phone="555 000 1111")
    by_phone = store_customer(session, "Customer 2", phone="(555) 123-4567")
    by_rfc = store_customer(session, "Customer 3", phone="5559998888", rfc="XAXX010101000")

    def found(q: str) -> list[str]:
        response = admin_client.get(CUSTOMERS, params={"q": q})
        assert response.status_code == 200
        assert response.json()["total"] == len(response.json()["items"])
        return _ids(response.json())

    assert found("garage") == [str(by_name.id)]
    assert found(" AGE NOR ") == [str(by_name.id)]
    assert found("5551234567") == [str(by_phone.id)]
    assert found("555-123") == [str(by_phone.id)]
    assert found("xaxx0101") == [str(by_rfc.id)]
    assert found("customer") == [str(by_phone.id), str(by_rfc.id)]
    # A text search does not look its digits up in the phones.
    assert found("Customer 2") == [str(by_phone.id)]
    assert found("nobody") == []
    assert found("   ") == [str(by_phone.id), str(by_rfc.id), str(by_name.id)]


@pytest.mark.parametrize("q", ["%", "_", "100%", "\\"])
def test_search_wildcards_are_taken_literally(admin_client: TestClient, session: Session, q: str) -> None:
    store_customer(session)

    response = admin_client.get(CUSTOMERS, params={"q": q})

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "next_cursor": None}


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 101}, "limit"),
        ({"cursor": "1"}, "cursor"),
        ({"q": "x" * 101}, "q"),
        ({"q": "bad\x00text"}, "q"),
    ],
)
def test_an_invalid_listing_parameter_is_a_422(admin_client: TestClient, params: dict[str, object], field: str) -> None:
    response = admin_client.get(CUSTOMERS, params=params)

    assert response.status_code == 422
    assert response.json()["detail"] == f"Invalid fields: {field}"


def test_the_largest_page_has_100_customers(admin_client: TestClient) -> None:
    assert admin_client.get(CUSTOMERS, params={"limit": 100}).status_code == 200


@pytest.mark.parametrize("method", ["GET", "PATCH"])
def test_an_unknown_customer_is_a_404(admin_client: TestClient, session: Session, method: str) -> None:
    response = admin_client.request(
        method, f"{CUSTOMERS}/{uuid4()}", json={"name": "Nobody"} if method == "PATCH" else None
    )

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(404, "Not Found", "Customer not found")
    assert audit_rows(session) == []


def test_an_update_stores_only_the_sent_fields_and_audits_before_and_after(
    admin_client: TestClient, admin: User, session: Session
) -> None:
    customer = store_customer(session, address="1 Main Street")

    response = admin_client.patch(
        f"{CUSTOMERS}/{customer.id}",
        json={"name": " Customer 9 ", "phone": "555 999 0000", "rfc": "xaxx010101000", "address": None},
    )

    assert response.status_code == 200
    assert set(response.json()) == CUSTOMER_FIELDS
    row = stored_row(session, CustomerModel, customer.id)
    assert row is not None
    assert (row.name, row.phone, row.address, row.postal_code, row.rfc) == (
        "Customer 9",
        "555 999 0000",
        "1 Main Street",
        None,
        "XAXX010101000",
    )
    assert response.json() | {"created_at": None} == {
        "id": str(customer.id),
        "name": "Customer 9",
        "phone": "555 999 0000",
        "address": "1 Main Street",
        "postal_code": None,
        "rfc": "XAXX010101000",
        "created_at": None,
    }
    [entry] = audit_rows(session)
    assert audit_summary(entry) == (admin.id, "update", "customer", customer.id, None)
    assert entry.changes == {
        "name": {"before": "Customer 1", "after": "Customer 9"},
        "phone": {"before": "5551234567", "after": "555 999 0000"},
        "rfc": {"before": None, "after": "XAXX010101000"},
    }


def test_an_empty_string_clears_the_optional_fields(admin_client: TestClient, session: Session) -> None:
    customer = store_customer(session, address="1 Main Street", postal_code="01000", rfc="XAXX010101000")

    cleared = admin_client.patch(
        f"{CUSTOMERS}/{customer.id}", json={"phone": "", "address": "", "postal_code": " ", "rfc": ""}
    )

    assert cleared.status_code == 200
    row = stored_row(session, CustomerModel, customer.id)
    assert row is not None
    assert (row.phone, row.address, row.postal_code, row.rfc) == (None, None, None, None)
    [entry] = audit_rows(session)
    assert entry.changes == {
        "phone": {"before": "5551234567", "after": None},
        "address": {"before": "1 Main Street", "after": None},
        "postal_code": {"before": "01000", "after": None},
        "rfc": {"before": "XAXX010101000", "after": None},
    }


def test_an_update_that_changes_nothing_writes_no_audit_entry(admin_client: TestClient, session: Session) -> None:
    customer = store_customer(session, rfc="XAXX010101000")

    same = admin_client.patch(f"{CUSTOMERS}/{customer.id}", json={"name": "Customer 1", "rfc": "xaxx010101000"})
    empty = admin_client.patch(f"{CUSTOMERS}/{customer.id}", json={})

    assert (same.status_code, empty.status_code) == (200, 200)
    assert same.json() == empty.json()
    assert audit_rows(session) == []


def test_an_invalid_update_is_a_422_and_leaves_the_customer_as_it_was(
    admin_client: TestClient, session: Session
) -> None:
    customer = store_customer(session)

    for change, field in [({"name": ""}, "name"), ({"postal_code": "123"}, "postal_code"), ({"id": "1"}, "id")]:
        response = admin_client.patch(f"{CUSTOMERS}/{customer.id}", json={"address": "1 Main Street"} | change)
        assert response.status_code == 422
        assert response.json()["detail"] == f"Invalid fields: {field}"

    row = stored_row(session, CustomerModel, customer.id)
    assert row is not None
    assert (row.name, row.address, row.postal_code) == ("Customer 1", None, None)
    assert audit_rows(session) == []


def test_a_customer_cannot_be_deleted(admin_client: TestClient, session: Session) -> None:
    customer = store_customer(session)

    response = admin_client.delete(f"{CUSTOMERS}/{customer.id}")

    assert response.status_code == 405
    assert stored_row(session, CustomerModel, customer.id) is not None


def test_every_customers_route_documents_its_error_answers(app: FastAPI) -> None:
    document = app.openapi()
    expected = {
        ("get", CUSTOMERS): {"200", "401", "403", "404"},
        ("post", CUSTOMERS): {"201", "401", "403"},
        ("get", f"{CUSTOMERS}/{{customer_id}}"): {"200", "401", "403", "404"},
        ("patch", f"{CUSTOMERS}/{{customer_id}}"): {"200", "401", "403", "404"},
    }

    for (method, path), statuses in expected.items():
        assert set(document["paths"][path][method]["responses"]) == statuses | {"422", "4XX"}, (method, path)
    assert set(document["paths"][CUSTOMERS]) == {"get", "post"}
    assert set(document["paths"][f"{CUSTOMERS}/{{customer_id}}"]) == {"get", "patch"}
    assert document["components"]["schemas"]["CustomerCreate"]["additionalProperties"] is False
    assert document["components"]["schemas"]["CustomerUpdate"]["additionalProperties"] is False
    assert set(document["components"]["schemas"]["CustomerOut"]["properties"]) == CUSTOMER_FIELDS
    assert set(document["components"]["schemas"]["CustomerPage"]["properties"]) == {"items", "total", "next_cursor"}
