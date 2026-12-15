from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.main import create_app
from app.modules.tracking.domain.policy import LOOKUP_WINDOW, MAX_FAILED_LOOKUPS
from app.modules.tracking.infrastructure.models import FailedLookupModel
from app.modules.users.domain.user import User
from app.shared.domain.clock import utc_now
from app.shared.infrastructure.config import Settings
from app.shared.infrastructure.database import get_session
from tests.conftest import BASE_URL
from tests.integration.modules.support import count, problem, store_customer, store_vehicle, store_worker

ORDERS = "/api/v1/orders"
TRACKING = "/api/v1/tracking"
NOT_VALID = (404, problem(404, "Not Found", "This link is not valid"))
TOO_MANY = (429, problem(429, "Too Many Requests", "Too many attempts; try again later"))
UNKNOWN = "a" * 43


def _ok(response: Response, code: int) -> dict[str, Any]:
    assert response.status_code == code, response.text
    body: dict[str, Any] = response.json()
    return body


def _token(client: TestClient, order_id: str) -> str:
    link = _ok(client.post(f"{ORDERS}/{order_id}/tracking-link"), 201)["tracking_link"]
    return str(link["url"]).rsplit("/", 1)[-1]


@pytest.fixture
def order_id(staff_client: TestClient, session: Session) -> str:
    """An order with something private in every place the staff can write."""
    customer = store_customer(session, "Private customer", phone="5550001111", address="Private street")
    vehicle = store_vehicle(session, customer.id, color="red", plates="ABC7890", vin="1HGCM82633A004352")
    body = {"customer_id": str(customer.id), "vehicle_id": str(vehicle.id), "notes": "Private note", "tower": "PT"}
    order = _ok(staff_client.post(ORDERS, json=body | {"notify_phone": "5550002222"}), 201)
    path = f"{ORDERS}/{order['id']}"
    worker = store_worker(session, "Private worker")
    work = {"kind": "labor", "description": "Brakes", "unit_price_cents": 123457, "worker_id": str(worker.id)}
    _ok(staff_client.post(f"{path}/work-items", json=work), 201)
    part = _ok(
        staff_client.post(
            f"{path}/work-items", json={"kind": "part", "description": "Mirror", "unit_price_cents": 765431}
        ),
        201,
    )
    _ok(
        staff_client.post(
            f"{path}/work-items/{part['id']}/status", json={"status": "cancelled", "reason": "Private reason"}
        ),
        200,
    )
    mark = {"view": "left", "x": 0.25, "y": 0.5, "damage_type": "dent", "note": "Private mark"}
    _ok(staff_client.post(f"{path}/damage-marks", json=mark), 201)
    _ok(staff_client.post(f"{path}/payments", json={"method": "cash", "amount_cents": 334455}), 201)
    _ok(staff_client.post(f"{path}/status", json={"status": "finished", "note": "Private step"}), 200)
    _ok(staff_client.post(f"{path}/notifications", json={"channel": "call"}), 201)
    return str(order["id"])


def test_anybody_with_the_link_sees_the_state_of_the_order_and_nothing_else(
    staff_client: TestClient, new_client: Callable[..., TestClient], staff: User, order_id: str, session: Session
) -> None:
    inside = _ok(staff_client.get(f"{ORDERS}/{order_id}"), 200)
    token = _token(staff_client, order_id)

    response = new_client().get(f"{TRACKING}/{token}")

    steps = inside["status_history"]
    assert _ok(response, 200) == {
        "folio_number": inside["folio_number"],
        "status": "notified",
        "received_at": inside["received_at"],
        "promised_at": None,
        "delivered_at": None,
        "vehicle": {"brand": "Nissan", "model": "Versa", "color": "red", "plates": "ABC7890"},
        "work": [{"description": "Brakes", "status": "pending"}, {"description": "Mirror", "status": "cancelled"}],
        "damage": [{"view": "left", "x": 0.25, "y": 0.5, "damage_type": "dent"}],
        "timeline": [{"status": step["to_status"], "changed_at": step["changed_at"]} for step in steps],
    }
    assert [step["to_status"] for step in steps] == ["received", "finished", "notified"]
    private = ["Private", "cents", "123457", "765431", "334455", "5550001111", "5550002222", "1HGCM82633A004352"]
    private += [staff.name, staff.email, str(staff.id), order_id, token]
    assert [text for text in private if text in response.text] == []
    assert response.headers["cache-control"] == "no-store"
    assert count(session, FailedLookupModel) == 0


def test_a_replaced_an_unknown_and_a_malformed_token_cannot_be_told_apart(
    staff_client: TestClient, new_client: Callable[..., TestClient], order_id: str
) -> None:
    old = _token(staff_client, order_id)
    new = _token(staff_client, order_id)
    visitor = new_client()

    for token in (old, UNKNOWN, "abc", "%00", order_id, new + "a", new.swapcase()):
        response = visitor.get(f"{TRACKING}/{token}")
        assert (response.status_code, response.json()) == NOT_VALID, token

    assert visitor.get(f"{TRACKING}/{new}").status_code == 200


def test_an_address_that_keeps_failing_is_blocked_and_the_others_are_not(
    staff_client: TestClient, new_client: Callable[..., TestClient], order_id: str, session: Session
) -> None:
    token = _token(staff_client, order_id)
    guesser = new_client("203.0.113.1")
    session.add(FailedLookupModel(client_ip="203.0.113.9", created_at=utc_now() - LOOKUP_WINDOW - timedelta(minutes=1)))
    session.commit()

    codes = [guesser.get(f"{TRACKING}/{UNKNOWN}").status_code for _ in range(MAX_FAILED_LOOKUPS)]

    assert codes == [404] * MAX_FAILED_LOOKUPS
    for path in (UNKNOWN, token):
        blocked = guesser.get(f"{TRACKING}/{path}")
        assert (blocked.status_code, blocked.json()) == TOO_MANY
    assert new_client("203.0.113.2").get(f"{TRACKING}/{token}").status_code == 200
    # The old failure of another address was forgotten; the blocked calls were not stored.
    assert count(session, FailedLookupModel) == MAX_FAILED_LOOKUPS


@pytest.fixture
def concurrent_client(settings: Settings, engine: Engine, clean_database: None) -> Iterator[TestClient]:
    """One database session per request, as in production, so requests really overlap."""

    def per_request_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app = create_app(settings)
    app.dependency_overrides[get_session] = per_request_session
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as client:
        yield client


def test_parallel_failures_do_not_pass_the_limit(concurrent_client: TestClient) -> None:
    calls = MAX_FAILED_LOOKUPS + 10
    barrier = Barrier(calls)

    def guess(_: int) -> int:
        barrier.wait()
        response: Response = concurrent_client.get(f"{TRACKING}/{UNKNOWN}")
        return response.status_code

    with ThreadPoolExecutor(calls) as pool:
        codes = sorted(pool.map(guess, range(calls)))

    assert codes == [404] * MAX_FAILED_LOOKUPS + [429] * 10
