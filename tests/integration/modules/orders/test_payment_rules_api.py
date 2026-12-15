"""Payments repeated by the browser, beyond what is owed or dated long before the vehicle came in."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.modules.orders.infrastructure.models import PaymentModel
from app.modules.vehicles.domain.vehicle import Vehicle
from tests.conftest import BASE_URL
from tests.integration.modules.orders.test_status_payments_api import (
    CASH,
    DAY,
    ORDERS,
    T0,
    WHY,
    _cancel,
    _invalid,
    _ok,
    _order,
    _parallel,
    _parallel_order,
    _pay,
    _reach,
    _read,
    _refused,
    _snapshot,
    _status,
)
from tests.integration.modules.support import audit_rows, count, login, store_vehicle, stored_row
from tests.unit.modules.fakes import FixedClock

REUSED = "That payment request was already used with other data"
TOO_MUCH = "The payment is more than what is owed"
TOO_EARLY = "The payment date cannot be more than 30 days before the reception"


def _work(client: TestClient, order_id: object, cents: int) -> None:
    """Finished work worth that much."""
    path = f"{ORDERS}/{order_id}/work-items"
    item = _ok(client.post(path, json={"kind": "labor", "description": "Brakes", "unit_price_cents": cents}), 201)
    _ok(client.post(f"{path}/{item['id']}/status", json={"status": "done"}))


@pytest.mark.parametrize("dated", [{}, {"paid_at": "2026-12-13T09:00:00Z"}], ids=["now", "yesterday"])
def test_a_repeated_request_answers_the_same_and_charges_once(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock, dated: dict[str, object]
) -> None:
    order = _order(admin_client, vehicle)
    request = {"request_id": str(uuid4())} | dated
    paid = _ok(_pay(admin_client, order["id"], **request), 201)
    snapshot = _snapshot(session)
    # The browser asks again later: the payment keeps the moment it was taken.
    clock.advance(timedelta(minutes=5))

    again = _ok(_pay(admin_client, order["id"], **request), 201)

    assert again == paid
    assert _snapshot(session) == snapshot
    row = stored_row(session, PaymentModel, paid["payments"][0]["id"])
    assert row is not None
    assert row.request_id == UUID(str(request["request_id"]))


def test_a_repeated_request_answers_the_same_when_nothing_more_could_be_charged(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    """The answer to the first request got lost; the second finds the debt paid, or the order cancelled."""
    order = _order(admin_client, vehicle)
    _work(admin_client, order["id"], 50_000)
    _reach(admin_client, order["id"], "finished")
    request = {"request_id": str(uuid4())}
    paid = _ok(_pay(admin_client, order["id"], **request), 201)

    assert _ok(_pay(admin_client, order["id"], **request), 201) == paid
    cancelled = _ok(_status(admin_client, order["id"], "cancelled", note=WHY))
    assert _ok(_pay(admin_client, order["id"], **request), 201) == cancelled


def test_a_request_id_used_with_other_data_or_on_another_order_is_a_409(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    request = {"request_id": str(uuid4())}
    _ok(_pay(admin_client, order["id"], **request), 201)
    snapshot = _snapshot(session)

    refused = [
        _pay(admin_client, order["id"], **request, amount_cents=50_001),
        _pay(admin_client, order["id"], **request, method="card"),
        _pay(admin_client, order["id"], **request, paid_at="2026-12-14T08:00:00Z"),
        _pay(admin_client, other["id"], **request),
    ]

    assert all(_refused(response, REUSED) for response in refused)
    assert _invalid(_pay(admin_client, order["id"], request_id="1"), "request_id")
    assert _snapshot(session) == snapshot
    # Another id, or none, is another payment.
    _ok(_pay(admin_client, order["id"], request_id=str(uuid4())), 201)
    _ok(_pay(admin_client, order["id"], request_id=None), 201)
    assert len(_ok(_pay(admin_client, order["id"]), 201)["payments"]) == 4


def test_the_same_request_sent_many_times_at_once_charges_once(concurrent_app: FastAPI, engine: Engine) -> None:
    staff, order = _parallel_order(concurrent_app, engine, "received")
    body = CASH | {"request_id": str(uuid4())}

    results = _parallel(concurrent_app, staff.email, 8, f"{ORDERS}/{order['id']}/payments", body)

    assert [code for code, _ in results] == [201] * 8, results
    with Session(engine) as session:
        assert count(session, PaymentModel) == 1
        assert [entry.entity_type for entry in audit_rows(session)].count("payment") == 1


def test_the_same_request_on_two_orders_at_once_is_taken_by_one(concurrent_app: FastAPI, engine: Engine) -> None:
    staff, order = _parallel_order(concurrent_app, engine, "received")
    body = CASH | {"request_id": str(uuid4())}
    with Session(engine, expire_on_commit=False) as session:
        vehicle = store_vehicle(session, UUID(order["customer"]["id"]))
    barrier = Barrier(2)

    def pay(order_id: str) -> tuple[int, dict[str, Any]]:
        with TestClient(concurrent_app, base_url=BASE_URL, raise_server_exceptions=False) as client:
            assert login(client, staff.email).status_code == 200
            barrier.wait(timeout=60)
            response = client.post(f"{ORDERS}/{order_id}/payments", json=body)
            return response.status_code, response.json()

    with TestClient(concurrent_app, base_url=BASE_URL) as client:
        assert login(client, staff.email).status_code == 200
        other = _order(client, vehicle)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(pay, [order["id"], other["id"]]))

    assert sorted(code for code, _ in results) == [201, 409], results
    assert [answer["detail"] for code, answer in results if code == 409] == [REUSED]
    with Session(engine) as session:
        assert count(session, PaymentModel) == 1


@pytest.mark.parametrize("status", ["finished", "notified", "delivered"])
def test_once_the_work_is_finished_a_payment_is_never_more_than_what_is_owed(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock, status: str
) -> None:
    order = _order(admin_client, vehicle)
    _work(admin_client, order["id"], 100_000)
    _ok(_pay(admin_client, order["id"], amount_cents=30_000), 201)
    _reach(admin_client, order["id"], status)
    snapshot = _snapshot(session)

    assert _refused(_pay(admin_client, order["id"], amount_cents=70_001), TOO_MUCH)
    assert _snapshot(session) == snapshot
    settled = _ok(_pay(admin_client, order["id"], amount_cents=70_000), 201)
    assert settled["balance"]["due_cents"] == 0
    assert _refused(_pay(admin_client, order["id"], amount_cents=1), TOO_MUCH)
    # A payment that is cancelled is owed again.
    last = next(payment for payment in settled["payments"] if payment["amount_cents"] == 70_000)
    _ok(_cancel(admin_client, order["id"], last["id"]))
    assert _ok(_pay(admin_client, order["id"], amount_cents=70_000), 201)["balance"]["due_cents"] == 0


def test_what_is_owed_counts_the_storage(admin_client: TestClient, vehicle: Vehicle, clock: FixedClock) -> None:
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], "notified")
    clock.advance(4 * DAY)

    assert _refused(_pay(admin_client, order["id"], amount_cents=15_001), TOO_MUCH)
    assert _ok(_pay(admin_client, order["id"], amount_cents=15_000), 201)["balance"]["due_cents"] == 0


@pytest.mark.parametrize("status", ["received", "diagnosing", "awaiting_approval", "in_progress"])
def test_before_that_an_advance_of_any_amount_is_taken(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock, status: str
) -> None:
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], status)

    assert _ok(_pay(admin_client, order["id"], amount_cents=5_000), 201)["balance"]["due_cents"] == -5_000


def test_a_payment_is_dated_at_most_thirty_days_before_the_reception(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    snapshot = _snapshot(session)
    limit = T0 - 30 * DAY

    early = _pay(admin_client, order["id"], paid_at=(limit - timedelta(seconds=1)).isoformat())

    assert _refused(early, TOO_EARLY)
    assert _snapshot(session) == snapshot
    _ok(_pay(admin_client, order["id"], paid_at=limit.isoformat()), 201)


def test_a_cancelled_order_charges_nothing_so_what_was_paid_is_owed_back(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    _work(admin_client, order["id"], 100_000)
    _ok(_pay(admin_client, order["id"], amount_cents=30_000), 201)
    _reach(admin_client, order["id"], "notified")
    clock.advance(5 * DAY)
    assert _read(admin_client, order["id"])["balance"]["charged_cents"] == 130_000

    cancelled = _ok(_status(admin_client, order["id"], "cancelled", note=WHY))

    assert cancelled["balance"] == {
        "work_cents": 0,
        "storage_cents": 0,
        "charged_cents": 0,
        "paid_cents": 30_000,
        "due_cents": -30_000,
    }
    assert cancelled["totals"]["total_cents"] == 100_000
