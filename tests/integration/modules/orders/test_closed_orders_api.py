"""A closed order keeps the customer and the vehicle it was closed with; an open one follows them."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.orders.infrastructure.models import ServiceOrderModel
from app.modules.vehicles.domain.vehicle import Vehicle
from tests.integration.modules.orders.test_status_payments_api import ORDERS, _ok, _order, _reach, _read
from tests.integration.modules.support import audit_rows, store_customer, store_vehicle, stored_row

CUSTOMER: dict[str, Any] = {
    "name": "Customer 1",
    "phone": "5551234567",
    "address": "Street 1",
    "postal_code": "01234",
    "rfc": "XAXX010101000",
}
VEHICLE: dict[str, object] = {
    "brand": "Nissan",
    "model": "Versa",
    "type": "Sedan",
    "color": "red",
    "plates": "GHI1230",
    "vin": "1HGCM82633A004352",
    "engine_number": "HR16-1",
}
NEW_CUSTOMER: dict[str, object] = {
    "name": "Renamed 9",
    "phone": "5550009999",
    "address": "Street 9",
    "postal_code": "99999",
    "rfc": "XEXX010101000",
}
NEW_VEHICLE: dict[str, object] = {
    "brand": "Ford",
    "model": "Ranger",
    "type": "Pickup",
    "color": "blue",
    "plates": "ZZZ9990",
    "vin": "OTHER12345",
    "engine_number": "X-9",
}


@pytest.fixture
def full_vehicle(session: Session) -> Vehicle:
    return store_vehicle(session, store_customer(session, **CUSTOMER).id, **VEHICLE)


def _edit_both(client: TestClient, vehicle: Vehicle) -> None:
    _ok(client.patch(f"/api/v1/customers/{vehicle.customer_id}", json=NEW_CUSTOMER))
    _ok(client.patch(f"/api/v1/vehicles/{vehicle.id}", json=NEW_VEHICLE))


def _parties(vehicle: Vehicle, customer: dict[str, object], car: dict[str, object]) -> dict[str, object]:
    return {
        "customer": {"id": str(vehicle.customer_id)} | customer,
        "vehicle": {"id": str(vehicle.id)} | car,
    }


def _shown(body: dict[str, Any]) -> dict[str, object]:
    return {key: body[key] for key in ("customer", "vehicle")}


def _found(client: TestClient, text: str) -> int:
    return int(_ok(client.get(ORDERS, params={"q": text}))["total"])


def _tracked(client: TestClient, anybody: TestClient, order_id: object) -> dict[str, Any]:
    link = _ok(client.post(f"{ORDERS}/{order_id}/tracking-link"), 201)["tracking_link"]
    return _ok(anybody.get(f"/api/v1/tracking/{str(link['url']).rsplit('/', 1)[-1]}"))


@pytest.mark.parametrize("status", ["delivered", "cancelled"])
def test_a_closed_order_keeps_the_customer_and_the_vehicle_it_had(
    admin_client: TestClient,
    new_client: Callable[..., TestClient],
    full_vehicle: Vehicle,
    session: Session,
    status: str,
) -> None:
    order = _order(admin_client, full_vehicle)
    closed = _reach(admin_client, order["id"], status)
    as_closed = _parties(full_vehicle, CUSTOMER, VEHICLE)
    assert _shown(closed) == as_closed

    _edit_both(admin_client, full_vehicle)

    assert _read(admin_client, order["id"]) == closed
    [row] = _ok(admin_client.get(ORDERS))["items"]
    assert _shown(row) == as_closed
    page = _tracked(admin_client, new_client(), order["id"])
    assert page["vehicle"] == {key: VEHICLE[key] for key in ("brand", "model", "color", "plates")}
    # The message of the link speaks of that vehicle too.
    assert "Nissan Versa" in _read(admin_client, order["id"])["tracking_link"]["message"]
    # The listing is searched by what it shows.
    assert [_found(admin_client, text) for text in ("customer 1", "ghi-12")] == [1, 1]
    assert [_found(admin_client, text) for text in ("renamed", "zzz")] == [0, 0]
    # The snapshot holds personal data and repeats the catalogs: the audit trail does not copy it.
    moved = [entry for entry in audit_rows(session) if entry.action in {"status_change", "cancel"}][-1]
    assert set(moved.changes) <= {"status", "delivered_at", "note"}


def test_an_open_order_follows_its_customer_and_its_vehicle(
    admin_client: TestClient, new_client: Callable[..., TestClient], full_vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, full_vehicle)
    _reach(admin_client, order["id"], "notified")

    _edit_both(admin_client, full_vehicle)

    now = _parties(full_vehicle, NEW_CUSTOMER, NEW_VEHICLE)
    assert _shown(_read(admin_client, order["id"])) == now
    [row] = _ok(admin_client.get(ORDERS))["items"]
    assert _shown(row) == now
    page = _tracked(admin_client, new_client(), order["id"])
    assert page["vehicle"] == {key: NEW_VEHICLE[key] for key in ("brand", "model", "color", "plates")}
    assert [_found(admin_client, text) for text in ("customer 1", "ghi-12", "renamed", "zzz")] == [0, 0, 1, 1]
    stored = stored_row(session, ServiceOrderModel, order["id"])
    assert stored is not None
    assert stored.closed_snapshot is None


def test_the_text_searched_in_a_closed_order_is_taken_literally(
    admin_client: TestClient, full_vehicle: Vehicle
) -> None:
    _reach(admin_client, _order(admin_client, full_vehicle)["id"], "cancelled")

    assert [_found(admin_client, text) for text in ("%", "_", "-", "null", "1")] == [0, 0, 0, 0, 1]


def test_two_orders_of_one_vehicle_show_each_its_own_owner(
    admin_client: TestClient, full_vehicle: Vehicle, session: Session
) -> None:
    before = _order(admin_client, full_vehicle)
    _reach(admin_client, before["id"], "delivered")
    buyer = store_customer(session, "Customer 2")
    _ok(admin_client.patch(f"/api/v1/vehicles/{full_vehicle.id}", json={"customer_id": str(buyer.id)}))
    after = _ok(admin_client.post(ORDERS, json={"customer_id": str(buyer.id), "vehicle_id": str(full_vehicle.id)}), 201)

    names = {item["id"]: item["customer"]["name"] for item in _ok(admin_client.get(ORDERS))["items"]}
    assert names == {before["id"]: "Customer 1", after["id"]: "Customer 2"}


@pytest.mark.parametrize("text", ["G-1", "g-1", "G1", "g1", " G-1 ", "1"])
def test_the_listing_is_searched_by_the_folio_as_it_is_shown(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, text: str
) -> None:
    for car in (vehicle, spare_vehicle):
        _order(admin_client, car)

    found = _ok(admin_client.get(ORDERS, params={"q": text}))["items"]

    # "1" is also part of the name "Customer 1", which both orders have.
    assert [item["folio_number"] for item in found] == ([2, 1] if text == "1" else [1])
