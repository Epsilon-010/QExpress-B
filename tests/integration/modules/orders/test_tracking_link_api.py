from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.orders.infrastructure.models import ServiceOrderModel
from app.modules.users.domain.user import User
from app.modules.vehicles.domain.vehicle import Vehicle
from tests.integration.modules.support import audit_rows, audit_summary, problem, stored_row

ORDERS = "/api/v1/orders"
PUBLIC_URL = "http://127.0.0.1:5183"


@pytest.fixture
def order(staff_client: TestClient, vehicle: Vehicle) -> dict[str, Any]:
    response = staff_client.post(ORDERS, json={"customer_id": str(vehicle.customer_id), "vehicle_id": str(vehicle.id)})
    assert response.status_code == 201
    body: dict[str, Any] = response.json()
    return body


def test_staff_generates_the_link_and_finds_it_again_in_the_order(
    staff_client: TestClient, staff: User, order: dict[str, Any], session: Session
) -> None:
    assert order["tracking_link"] is None

    response = staff_client.post(f"{ORDERS}/{order['id']}/tracking-link")

    assert response.status_code == 201
    body = response.json()
    row = stored_row(session, ServiceOrderModel, order["id"])
    assert row is not None
    assert row.tracking_token is not None
    assert len(row.tracking_token) == 43
    url = f"{PUBLIC_URL}/t/{row.tracking_token}"
    assert set(body["tracking_link"]) == {"url", "message", "created_at"}
    assert body["tracking_link"]["url"] == url
    assert body["tracking_link"]["message"] == (
        f"Puedes ver el estado de tu vehículo Nissan Versa en este enlace: {url}"
    )
    assert body | {"tracking_link": None} == order
    assert staff_client.get(f"{ORDERS}/{order['id']}").json() == body
    entry = audit_rows(session)[-1]
    assert audit_summary(entry) == (staff.id, "update", "service_order", row.id, row.id)
    assert list(entry.changes) == ["tracking_token_created_at"]
    assert row.tracking_token not in str(entry.changes)


def test_generating_again_replaces_the_token_and_other_changes_keep_it(
    staff_client: TestClient, order: dict[str, Any]
) -> None:
    path = f"{ORDERS}/{order['id']}"
    first = staff_client.post(f"{path}/tracking-link").json()["tracking_link"]
    second = staff_client.post(f"{path}/tracking-link").json()["tracking_link"]

    assert first["url"] != second["url"]
    assert staff_client.patch(path, json={"tower": "T1"}).json()["tracking_link"] == second
    assert staff_client.post(f"{path}/status", json={"status": "finished"}).json()["tracking_link"] == second


def test_the_link_of_an_unknown_order_answers_404(staff_client: TestClient) -> None:
    response = staff_client.post(f"{ORDERS}/{uuid4()}/tracking-link")

    assert (response.status_code, response.json()) == (404, problem(404, "Not Found", "Order not found"))


def test_without_a_session_no_link_is_generated(
    new_client: Callable[..., TestClient], order: dict[str, Any], session: Session
) -> None:
    assert new_client().post(f"{ORDERS}/{order['id']}/tracking-link").status_code == 401

    row = stored_row(session, ServiceOrderModel, order["id"])
    assert row is not None
    assert row.tracking_token is None


def test_the_list_of_orders_does_not_carry_links(staff_client: TestClient, order: dict[str, Any]) -> None:
    staff_client.post(f"{ORDERS}/{order['id']}/tracking-link")

    listing = staff_client.get(ORDERS)

    assert "/t/" not in listing.text
    assert "tracking" not in listing.text
