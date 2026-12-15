"""Attacks against the whole API: getting in without a session, going beyond a role, reaching a record
through another one, sending fields nobody offered and writing code where text goes.

The routes come from the API itself, so a route added later is attacked without touching this file.
"""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_app
from app.modules.customers.infrastructure.models import CustomerModel
from app.modules.users.domain.user import Role, User
from app.shared.infrastructure.config import get_settings
from tests.integration.modules.support import (
    ADMIN_EMAIL,
    STAFF_EMAIL,
    count,
    login,
    store_customer,
    store_user,
    store_vehicle,
)

API = "/api/v1"
PUBLIC = {
    ("POST", f"{API}/auth/login"),
    ("POST", f"{API}/auth/logout"),
    ("POST", f"{API}/auth/refresh"),
    ("GET", f"{API}/health"),
    ("GET", f"{API}/tracking/{{token}}"),
}
ADMIN_ONLY = (f"{API}/users", f"{API}/audit-log")

INJECTIONS = [
    "'; DROP TABLE customers; --",
    "' OR '1'='1",
    "%' UNION SELECT password_hash FROM users --",
    "<script>alert(document.cookie)</script>",
    "{{7*7}} ${7*7}",
    "$(reboot) `reboot`",
    "../../../../etc/passwd",
]


def _routes() -> Iterator[tuple[str, str]]:
    paths = create_app(get_settings().model_copy(update={"environment": "test"})).openapi()["paths"]
    for path, operations in paths.items():
        for method in operations:
            yield method.upper(), path


PRIVATE = sorted(set(_routes()) - PUBLIC)


def _url(path: str) -> str:
    """The route with an id that does not exist in the place of each parameter."""
    return "/".join(str(uuid4()) if part.startswith("{") else part for part in path.split("/"))


@pytest.fixture
def staff(session: Session, client: TestClient) -> TestClient:
    store_user(session, STAFF_EMAIL)
    assert login(client, STAFF_EMAIL).status_code == 200
    return client


def _order(client: TestClient, session: Session) -> str:
    customer = store_customer(session)
    vehicle = store_vehicle(session, customer.id)
    answer = client.post(f"{API}/orders", json={"customer_id": str(customer.id), "vehicle_id": str(vehicle.id)})
    assert answer.status_code == 201
    return str(answer.json()["id"])


def test_every_public_route_is_public_on_purpose() -> None:
    assert set(_routes()) >= PUBLIC


@pytest.mark.parametrize(("method", "path"), PRIVATE)
def test_no_private_route_answers_without_a_session(app: FastAPI, client: TestClient, method: str, path: str) -> None:
    assert client.request(method, _url(path), json={}).status_code == 401


@pytest.mark.parametrize(("method", "path"), PRIVATE)
def test_staff_is_refused_exactly_where_only_the_admin_goes(staff: TestClient, method: str, path: str) -> None:
    status = staff.request(method, _url(path), json={}).status_code

    assert (status == 403) is path.startswith(ADMIN_ONLY)
    assert status not in (401, 500)


def test_staff_cannot_make_itself_admin(session: Session, client: TestClient) -> None:
    user: User = store_user(session, STAFF_EMAIL)
    login(client, STAFF_EMAIL)

    assert client.patch(f"{API}/users/{user.id}", json={"role": "admin"}).status_code == 403
    assert client.patch(f"{API}/auth/me", json={"role": "admin"}).status_code == 405
    assert client.get(f"{API}/auth/me").json()["role"] == "staff"


def test_a_record_is_never_reached_through_another_order(staff: TestClient, session: Session) -> None:
    order, other = _order(staff, session), _order(staff, session)
    base, foreign = f"{API}/orders/{order}", f"{API}/orders/{other}"
    work = staff.post(f"{base}/work-items", json={"kind": "labor", "description": "Paint", "unit_price_cents": 100})
    mark = staff.post(f"{base}/damage-marks", json={"view": "left", "x": 0.5, "y": 0.5, "damage_type": "dent"})
    payment = staff.post(f"{base}/payments", json={"method": "cash", "amount_cents": 100})
    assert [answer.status_code for answer in (work, mark, payment)] == [201, 201, 201]
    assert staff.post(f"{base}/status", json={"status": "finished"}).status_code == 200
    assert staff.post(f"{base}/notifications", json={"channel": "call"}).status_code == 201
    before = staff.get(base).json()
    work_id, mark_id = before["work_items"][0]["id"], before["damage_marks"][0]["id"]
    payment_id, notice_id = before["payments"][0]["id"], before["notifications"][0]["id"]

    answers = [
        staff.patch(f"{foreign}/work-items/{work_id}", json={"unit_price_cents": 1}),
        staff.post(f"{foreign}/work-items/{work_id}/status", json={"status": "in_progress"}),
        staff.patch(f"{foreign}/damage-marks/{mark_id}", json={"note": "Changed"}),
        staff.delete(f"{foreign}/damage-marks/{mark_id}"),
        staff.post(f"{foreign}/payments/{payment_id}/cancel", json={"reason": "Stolen"}),
        staff.post(f"{foreign}/notifications/{notice_id}/cancel", json={"reason": "Stolen"}),
    ]

    assert [answer.status_code for answer in answers] == [404] * 6
    assert staff.get(base).json() == before


@pytest.mark.parametrize(
    "extra",
    [
        {"folio_number": 1},
        {"advisor_id": str(uuid4())},
        {"status": "delivered"},
        {"tracking_token": "known"},
        {"id": str(uuid4())},
    ],
)
def test_fields_the_system_decides_are_refused(staff: TestClient, session: Session, extra: dict[str, object]) -> None:
    order = _order(staff, session)

    assert staff.patch(f"{API}/orders/{order}", json={"notes": "Hello"} | extra).status_code == 422
    assert staff.get(f"{API}/orders/{order}").json()["notes"] is None


@pytest.mark.parametrize("text", INJECTIONS)
def test_code_written_as_text_is_only_text(staff: TestClient, session: Session, text: str) -> None:
    store_customer(session, "Customer 1")

    created = staff.post(f"{API}/customers", json={"name": text, "phone": "5551234567"})

    assert created.status_code == 201
    assert created.json()["name"] == text
    assert created.headers["content-type"] == "application/json"
    found = staff.get(f"{API}/customers", params={"q": text})
    assert [item["name"] for item in found.json()["items"]] == [text]
    assert count(session, CustomerModel) == 2


@pytest.mark.parametrize("text", INJECTIONS)
def test_no_search_is_fooled_into_listing_everything(staff: TestClient, session: Session, text: str) -> None:
    _order(staff, session)

    for route in ("customers", "vehicles", "orders"):
        answer = staff.get(f"{API}/{route}", params={"q": text})
        assert (answer.status_code, answer.json()["total"]) == (200, 0)


@pytest.mark.parametrize("email", ["' OR '1'='1' --@example.com", f"{ADMIN_EMAIL}' --"])
def test_the_login_is_not_skipped_with_sql(session: Session, client: TestClient, email: str) -> None:
    store_user(session, ADMIN_EMAIL, Role.ADMIN, name="Admin 1")

    assert login(client, email, "' OR '1'='1").status_code in (401, 422)
    assert client.get(f"{API}/auth/me").status_code == 401


def test_text_the_database_cannot_hold_is_refused_not_an_error(staff: TestClient) -> None:
    answer = staff.post(f"{API}/customers", json={"name": "Customer\x00 1", "phone": "5551234567"})

    assert answer.status_code == 422


def test_no_answer_about_users_carries_the_password(session: Session, client: TestClient) -> None:
    admin = store_user(session, ADMIN_EMAIL, Role.ADMIN, name="Admin 1")
    login(client, ADMIN_EMAIL)

    for path in ("auth/me", "users", f"users/{admin.id}", "audit-log"):
        assert "password" not in client.get(f"{API}/{path}").text
        assert "argon2" not in client.get(f"{API}/{path}").text
