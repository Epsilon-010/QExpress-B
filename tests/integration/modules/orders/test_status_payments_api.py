from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from itertools import product
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.modules.orders.domain.notification import MAX_NOTIFICATIONS
from app.modules.orders.domain.payment import MAX_PAYMENTS
from app.modules.orders.infrastructure.models import (
    OrderNotificationModel,
    OrderStatusHistoryModel,
    PaymentModel,
    ServiceOrderModel,
)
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
from tests.unit.modules.fakes import FixedClock

ORDERS = "/api/v1/orders"
T0 = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
DAY = timedelta(days=1)
WORKSHOP = ["received", "diagnosing", "awaiting_approval", "in_progress", "finished"]
STATUSES = [*WORKSHOP, "notified", "delivered", "cancelled"]
# Every move the rules allow; any other pair of statuses is refused.
ALLOWED = (
    {(start, end) for start, end in product(WORKSHOP, WORKSHOP) if start != end}
    | {("finished", "delivered"), ("notified", "delivered")}
    | {(start, "cancelled") for start in [*WORKSHOP, "notified"]}
)
REFUSED = [move for move in product(STATUSES, STATUSES) if move not in ALLOWED]
NEW_FIELDS = {"notifications", "storage", "payments", "payment_method", "balance"}
LIST_FIELDS = {"id", "folio_number", "status", "received_at", "promised_at", "delivered_at", "customer", "vehicle"}
NO_STORAGE = {"free_until": None, "days_charged": 0, "fee_cents": 0}
NO_BALANCE = {"work_cents": 0, "storage_cents": 0, "charged_cents": 0, "paid_cents": 0, "due_cents": 0}
NOT_ALLOWED = "That status change is not allowed"
NEEDS_REASON = "A reason is needed to cancel"
NOT_FINISHED = "The customer is notified once the work is finished"
OUTSIDE_STAY = "The notice date is outside the stay of the vehicle"
NOTICES_FULL = "This order already has the most notices allowed"
IN_THE_FUTURE = "The payment date cannot be in the future"
NO_PAYMENTS = "A cancelled order takes no payments"
PAYMENTS_FULL = "This order already has the most payments allowed"
ALREADY_CANCELLED = "That payment is already cancelled"
CLOSED = "A cancelled or delivered order cannot be edited"
WHY = "The customer took the car"
CASH: dict[str, object] = {"method": "cash", "amount_cents": 50_000}


def _order(client: TestClient, vehicle: Vehicle, **fields: object) -> dict[str, Any]:
    response = client.post(
        ORDERS, json={"customer_id": str(vehicle.customer_id), "vehicle_id": str(vehicle.id)} | fields
    )
    return _ok(response, 201)


def _ok(response: Response, code: int = 200) -> dict[str, Any]:
    assert response.status_code == code, response.text
    body: dict[str, Any] = response.json()
    return body


def _read(client: TestClient, order_id: object) -> dict[str, Any]:
    return _ok(client.get(f"{ORDERS}/{order_id}"))


def _status(client: TestClient, order_id: object, status: object, **fields: object) -> Response:
    response: Response = client.post(f"{ORDERS}/{order_id}/status", json={"status": status} | fields)
    return response


def _notify(client: TestClient, order_id: object, **fields: object) -> Response:
    response: Response = client.post(f"{ORDERS}/{order_id}/notifications", json={"channel": "call"} | fields)
    return response


def _pay(client: TestClient, order_id: object, **fields: object) -> Response:
    response: Response = client.post(f"{ORDERS}/{order_id}/payments", json=CASH | fields)
    return response


def _cancel(client: TestClient, order_id: object, payment_id: object, reason: object = "Typed twice") -> Response:
    response: Response = client.post(f"{ORDERS}/{order_id}/payments/{payment_id}/cancel", json={"reason": reason})
    return response


def _reach(client: TestClient, order_id: object, status: str) -> dict[str, Any]:
    """Take a received order to that status the way the system does, and return how it reads there."""
    if status == "notified":
        _ok(_status(client, order_id, "finished"))
        return _ok(_notify(client, order_id), 201)
    if status == "delivered":
        _ok(_status(client, order_id, "finished"))
    if status != "received":
        _ok(_status(client, order_id, status, **({"note": WHY} if status == "cancelled" else {})))
    return _read(client, order_id)


def _refused(response: Response, detail: str, code: int = 409) -> bool:
    title = {404: "Not Found", 409: "Conflict"}[code]
    assert response.status_code == code, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(code, title, detail)
    return True


def _invalid(response: Response, field: str) -> bool:
    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {field}"
    return True


def _timeline(session: Session) -> list[tuple[str | None, str, str | None]]:
    session.rollback()
    rows = session.scalars(
        select(OrderStatusHistoryModel)
        .order_by(OrderStatusHistoryModel.created_at, OrderStatusHistoryModel.id)
        .execution_options(populate_existing=True)
    )
    return [(row.from_status, row.to_status, row.note) for row in rows]


def _snapshot(session: Session) -> tuple[Any, ...]:
    """Everything these routes write, to prove that a refused request left it all as it was."""
    session.rollback()
    fresh = {"populate_existing": True}
    orders = session.scalars(
        select(ServiceOrderModel).order_by(ServiceOrderModel.folio_number).execution_options(**fresh)
    )
    payments = session.scalars(select(PaymentModel).order_by(PaymentModel.id).execution_options(**fresh))
    return (
        [(row.id, row.status, row.delivered_at, row.payment_method) for row in orders],
        _timeline(session),
        count(session, OrderNotificationModel),
        [(row.id, row.amount_cents, row.cancelled_at, row.cancel_reason) for row in payments],
        len(audit_rows(session)),
    )


def _fill_notices(session: Session, order_id: object, user_id: UUID, notices: int) -> None:
    """Notices stored straight in the table, to reach the limit without one request per notice."""
    session.add_all(
        OrderNotificationModel(
            order_id=UUID(str(order_id)), channel="call", phone="5551234567", notified_at=T0, notified_by=user_id
        )
        for _ in range(notices)
    )
    session.commit()


def _fill_payments(session: Session, order_id: object, user_id: UUID, payments: int) -> None:
    session.add_all(
        PaymentModel(order_id=UUID(str(order_id)), method="cash", amount_cents=100, paid_at=T0, received_by=user_id)
        for _ in range(payments)
    )
    session.commit()


ROUTES: list[tuple[str, dict[str, object]]] = [
    ("status", {"status": "diagnosing"}),
    ("notifications", {"channel": "call"}),
    ("payments", CASH),
    (f"payments/{uuid4()}/cancel", {"reason": "Typed twice"}),
    (f"notifications/{uuid4()}/cancel", {"reason": "Typed twice"}),
]
ROUTE_IDS = ["status", "notify", "pay", "cancel-payment", "cancel-notice"]


@pytest.mark.parametrize("route", ROUTES, ids=ROUTE_IDS)
def test_an_anonymous_caller_cannot_use_the_status_notice_or_payment_routes(
    admin_client: TestClient,
    client: TestClient,
    vehicle: Vehicle,
    session: Session,
    route: tuple[str, dict[str, object]],
) -> None:
    tail, body = route
    order = _order(admin_client, vehicle)
    snapshot = _snapshot(session)
    client.cookies.clear()

    for order_id in (order["id"], uuid4()):
        response = client.post(f"{ORDERS}/{order_id}/{tail}", json=body)

        assert response.status_code == 401
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(401, "Unauthorized", "Not authenticated")
    assert _snapshot(session) == snapshot


@pytest.mark.parametrize(("tail", "body"), ROUTES, ids=ROUTE_IDS)
def test_an_unknown_order_is_a_404_on_the_status_notice_and_payment_routes(
    admin_client: TestClient, session: Session, tail: str, body: dict[str, object]
) -> None:
    assert _refused(admin_client.post(f"{ORDERS}/{uuid4()}/{tail}", json=body), "Order not found", 404)
    assert admin_client.post(f"{ORDERS}/not-a-uuid/{tail}", json=body).status_code == 422
    assert _snapshot(session) == ([], [], 0, [], 0)


def test_staff_can_move_notify_take_payments_and_cancel_them(
    staff_client: TestClient, staff: User, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(staff_client, vehicle)
    order_id = UUID(str(order["id"]))

    paid = _pay(staff_client, order_id)
    payment_id = paid.json()["payments"][0]["id"]
    cancelled = _cancel(staff_client, order_id, payment_id)
    finished = _status(staff_client, order_id, "finished")
    notified = _notify(staff_client, order_id)
    delivered = _status(staff_client, order_id, "delivered")

    codes = [response.status_code for response in (finished, notified, paid, cancelled, delivered)]
    assert codes == [200, 201, 201, 200, 200]
    notice_id = notified.json()["notifications"][0]["id"]
    assert (delivered.json()["status"], delivered.json()["delivered_at"]) == ("delivered", "2026-12-14T09:00:00Z")
    assert {step["changed_by_name"] for step in delivered.json()["status_history"]} == {"Staff 1"}
    assert notified.json()["notifications"][0]["notified_by_name"] == "Staff 1"
    assert paid.json()["payments"][0]["received_by_name"] == "Staff 1"
    assert [audit_summary(entry) for entry in audit_rows(session)] == [
        (staff.id, "create", "service_order", order_id, order_id),
        (staff.id, "create", "payment", UUID(payment_id), order_id),
        (staff.id, "cancel", "payment", UUID(payment_id), order_id),
        (staff.id, "status_change", "service_order", order_id, order_id),
        (staff.id, "create", "order_notification", UUID(notice_id), order_id),
        (staff.id, "status_change", "service_order", order_id, order_id),
        (staff.id, "status_change", "service_order", order_id, order_id),
    ]


def test_an_order_reads_with_empty_notices_and_payments_no_storage_and_a_balance_of_zero(
    admin_client: TestClient, vehicle: Vehicle
) -> None:
    created = _order(admin_client, vehicle)

    read = _read(admin_client, created["id"])
    listed = admin_client.get(ORDERS).json()

    assert read == created
    assert set(read) > NEW_FIELDS
    assert {name: read[name] for name in NEW_FIELDS} == {
        "notifications": [],
        "storage": NO_STORAGE,
        "payments": [],
        "payment_method": None,
        "balance": NO_BALANCE,
    }
    # The listing does not carry the detail of an order.
    assert [set(item) for item in listed["items"]] == [LIST_FIELDS]


@pytest.mark.parametrize("move", sorted(ALLOWED), ids="-to-".join)
def test_an_allowed_move_stores_the_status_a_step_of_the_timeline_and_its_audit_entry(  # noqa: PLR0917 - fixtures
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session, clock: FixedClock, move: tuple[str, str]
) -> None:
    start, end = move
    order = _order(admin_client, vehicle)
    order_id = UUID(str(order["id"]))
    before = _reach(admin_client, order_id, start)
    steps, entries = _timeline(session), len(audit_rows(session))
    clock.advance(timedelta(hours=2))
    cancelling, delivering = end == "cancelled", end == "delivered"

    response = _status(admin_client, order_id, end, **({"note": f"  {WHY} "} if cancelling else {}))

    body = _ok(response)
    history = body["status_history"]
    step = history[-1]
    assert UUID(step["id"]).version == 4
    assert step == {
        "id": step["id"],
        "from_status": start,
        "to_status": end,
        "changed_by": str(admin.id),
        "changed_by_name": "Admin 1",
        "changed_at": "2026-12-14T11:00:00Z",
        "note": WHY if cancelling else None,
    }
    assert body == before | {
        "status": end,
        "delivered_at": "2026-12-14T11:00:00Z" if delivering else None,
        "status_history": [*before["status_history"], step],
    }
    assert _read(admin_client, order_id) == body
    row = stored_row(session, ServiceOrderModel, order_id)
    assert row is not None
    assert (row.status, row.delivered_at) == (end, T0 + timedelta(hours=2) if delivering else None)
    assert _timeline(session) == [*steps, (start, end, WHY if cancelling else None)]
    stored_step = stored_row(session, OrderStatusHistoryModel, step["id"])
    assert stored_step is not None
    assert (stored_step.order_id, stored_step.changed_by, stored_step.changed_at) == (
        order_id,
        admin.id,
        T0 + timedelta(hours=2),
    )
    [entry] = audit_rows(session)[entries:]
    assert audit_summary(entry) == (
        admin.id,
        "cancel" if cancelling else "status_change",
        "service_order",
        order_id,
        order_id,
    )
    expected: dict[str, object] = {"status": {"before": start, "after": end}}
    if delivering:
        expected["delivered_at"] = {"before": None, "after": "2026-12-14T11:00:00+00:00"}
    if cancelling:
        expected["note"] = {"before": None, "after": WHY}
    assert entry.changes == expected


@pytest.mark.parametrize("move", REFUSED, ids="-to-".join)
def test_any_other_move_is_a_409_and_leaves_the_order_and_its_timeline_as_they_were(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock, move: tuple[str, str]
) -> None:
    start, end = move
    order = _order(admin_client, vehicle)
    before = _reach(admin_client, order["id"], start)
    snapshot = _snapshot(session)

    responses = [
        _status(admin_client, order["id"], end),
        # Whether the move is allowed is told before anything about the note.
        _status(admin_client, order["id"], end, note=WHY),
        _status(admin_client, order["id"], end, note=None),
    ]

    assert all(_refused(response, NOT_ALLOWED) for response in responses)
    assert _snapshot(session) == snapshot
    assert _read(admin_client, order["id"]) == before


def test_the_moves_cover_every_pair_of_statuses() -> None:
    assert (len(ALLOWED), len(REFUSED)) == (28, 36)
    assert {end for _, end in ALLOWED} == set(STATUSES) - {"notified"}


@pytest.mark.parametrize("start", [*WORKSHOP, "notified"])
def test_cancelling_without_a_reason_is_a_409_and_the_order_stays(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock, start: str
) -> None:
    order = _order(admin_client, vehicle)
    before = _reach(admin_client, order["id"], start)
    snapshot = _snapshot(session)

    responses = [
        _status(admin_client, order["id"], "cancelled"),
        _status(admin_client, order["id"], "cancelled", note=None),
    ]

    assert all(_refused(response, NEEDS_REASON) for response in responses)
    assert _snapshot(session) == snapshot
    assert _read(admin_client, order["id"]) == before


def test_any_move_may_carry_a_note_that_is_stored_trimmed_in_the_timeline_and_audited(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)

    longest = _ok(_status(admin_client, order["id"], "diagnosing", note="n" * 300))
    body = _ok(_status(admin_client, order["id"], "awaiting_approval", note="  Waiting for the customer "))

    assert longest["status_history"][-1]["note"] == "n" * 300
    assert _timeline(session)[-1] == ("diagnosing", "awaiting_approval", "Waiting for the customer")
    assert body["status_history"][-1]["note"] == "Waiting for the customer"
    assert audit_rows(session)[-1].changes == {
        "status": {"before": "diagnosing", "after": "awaiting_approval"},
        "note": {"before": None, "after": "Waiting for the customer"},
    }


@pytest.mark.parametrize(
    ("body", "invalid"),
    [
        ({}, "status"),
        ({"status": "paused"}, "status"),
        ({"status": "FINISHED"}, "status"),
        ({"status": None}, "status"),
        ({"status": "cancelled", "note": ""}, "note"),
        ({"status": "cancelled", "note": "   "}, "note"),
        ({"status": "finished", "note": "n" * 301}, "note"),
        ({"status": "finished", "note": "line\nbreak"}, "note"),
        ({"status": "finished", "note": 5}, "note"),
        ({"status": "cancelled", "reason": WHY}, "reason"),
        ({"status": "delivered", "delivered_at": "2026-12-14T09:00:00Z"}, "delivered_at"),
    ],
)
def test_an_invalid_status_change_is_a_422_and_leaves_the_order_as_it_was(
    admin_client: TestClient, vehicle: Vehicle, session: Session, body: dict[str, object], invalid: str
) -> None:
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], "finished")
    snapshot = _snapshot(session)

    response = admin_client.post(f"{ORDERS}/{order['id']}/status", json=body)

    assert _invalid(response, invalid)
    assert _snapshot(session) == snapshot


@pytest.mark.parametrize("status", ["delivered", "cancelled"])
def test_an_order_closed_through_its_status_still_refuses_every_edit_of_its_detail(
    admin_client: TestClient, vehicle: Vehicle, session: Session, status: str
) -> None:
    order = _order(admin_client, vehicle, tower="3")
    path = f"{ORDERS}/{order['id']}"
    dent = {"view": "left", "x": 0.5, "y": 0.5, "damage_type": "dent"}
    labor = {"kind": "labor", "description": "Change the brake pads", "unit_price_cents": 45_000}
    mark = _ok(admin_client.post(f"{path}/damage-marks", json=dent), 201)
    item = _ok(admin_client.post(f"{path}/work-items", json=labor), 201)
    item = _ok(admin_client.post(f"{path}/work-items/{item['id']}/status", json={"status": "done"}))
    closed = _reach(admin_client, order["id"], status)
    snapshot = _snapshot(session)

    responses = [
        admin_client.patch(path, json={"tower": "4"}),
        admin_client.patch(path, json={"payment_method": "cash"}),
        admin_client.put(f"{path}/inventory", json={"items": []}),
        admin_client.post(f"{path}/damage-marks", json=dent),
        admin_client.patch(f"{path}/damage-marks/{mark['id']}", json={"note": "deep"}),
        admin_client.delete(f"{path}/damage-marks/{mark['id']}"),
        admin_client.post(f"{path}/work-items", json=labor),
        admin_client.patch(f"{path}/work-items/{item['id']}", json={"quantity": 2}),
        admin_client.post(f"{path}/work-items/{item['id']}/status", json={"status": "in_progress"}),
    ]

    assert all(_refused(response, CLOSED) for response in responses)
    assert _snapshot(session) == snapshot
    assert _read(admin_client, order["id"]) == closed
    assert (closed["tower"], closed["damage_marks"], closed["work_items"]) == ("3", [mark], [item])


def test_notifying_a_finished_order_stores_the_notice_moves_it_to_notified_and_audits_both(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle, notify_phone="555 000 1111")
    order_id = UUID(str(order["id"]))
    finished = _reach(admin_client, order_id, "finished")
    entries = len(audit_rows(session))
    clock.advance(timedelta(hours=3))

    response = _notify(
        admin_client, order_id, channel="message", phone=" 555 222 3333 ", notified_at="2026-12-14T05:30:00-06:00"
    )

    body = _ok(response, 201)
    [notice] = body["notifications"]
    step = body["status_history"][-1]
    assert UUID(notice["id"]).version == 4
    assert notice == {
        "id": notice["id"],
        "channel": "message",
        "phone": "555 222 3333",
        "notified_at": "2026-12-14T11:30:00Z",
        "notified_by": str(admin.id),
        "notified_by_name": "Admin 1",
        "cancelled_at": None,
        "cancel_reason": None,
    }
    assert (step["from_status"], step["to_status"], step["changed_at"], step["note"]) == (
        "finished",
        "notified",
        "2026-12-14T12:00:00Z",
        None,
    )
    assert body == finished | {
        "status": "notified",
        "status_history": [*finished["status_history"], step],
        "notifications": [notice],
        "storage": {"free_until": "2026-12-17T11:30:00Z", "days_charged": 0, "fee_cents": 0},
    }
    assert _read(admin_client, order_id) == body
    row = stored_row(session, OrderNotificationModel, notice["id"])
    assert row is not None
    assert (row.order_id, row.channel, row.phone, row.notified_at, row.notified_by, row.created_at) == (
        order_id,
        "message",
        "555 222 3333",
        T0 + timedelta(hours=2, minutes=30),
        admin.id,
        T0 + timedelta(hours=3),
    )
    assert _timeline(session)[-1] == ("finished", "notified", None)
    created, moved = audit_rows(session)[entries:]
    assert audit_summary(created) == (admin.id, "create", "order_notification", UUID(notice["id"]), order_id)
    assert created.changes == {
        "channel": {"before": None, "after": "message"},
        "phone": {"before": None, "after": "555 222 3333"},
        "notified_at": {"before": None, "after": "2026-12-14T11:30:00+00:00"},
        "notified_by": {"before": None, "after": str(admin.id)},
    }
    assert audit_summary(moved) == (admin.id, "status_change", "service_order", order_id, order_id)
    assert moved.changes == {"status": {"before": "finished", "after": "notified"}}


def test_a_notice_needs_a_phone_when_neither_the_order_nor_the_customer_has_one(
    admin_client: TestClient, session: Session
) -> None:
    vehicle = store_vehicle(session, store_customer(session, "Guest 1", phone=None).id)
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], "finished")
    entries = len(audit_rows(session))

    refused = _notify(admin_client, order["id"])

    assert refused.status_code == 409
    assert refused.json()["detail"] == "There is no phone to notify"
    assert len(audit_rows(session)) == entries
    assert _read(admin_client, order["id"])["status"] == "finished"
    written = _ok(_notify(admin_client, order["id"], phone="555 222 3333"), 201)
    assert (written["status"], written["customer"]["phone"]) == ("notified", None)
    # The copy a closed order keeps has no phone either.
    delivered = _ok(admin_client.post(f"{ORDERS}/{order['id']}/status", json={"status": "delivered"}))
    assert delivered["customer"]["phone"] is None
    assert _read(admin_client, order["id"])["customer"]["phone"] is None


def test_a_notified_order_takes_more_notices_oldest_first_without_another_step_of_the_timeline(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    with_phone, without_phone = (
        _order(admin_client, vehicle, notify_phone="555 000 1111"),
        _order(admin_client, spare_vehicle),
    )
    for order in (with_phone, without_phone):
        _reach(admin_client, order["id"], "finished")
    clock.advance(timedelta(hours=1))
    first = _ok(_notify(admin_client, with_phone["id"]), 201)
    steps, entries = _timeline(session), len(audit_rows(session))
    clock.advance(DAY)

    second = _ok(_notify(admin_client, with_phone["id"], channel="message", notified_at=None, phone=None), 201)
    between = _ok(_notify(admin_client, with_phone["id"], notified_at="2026-12-14T12:00:00Z"), 201)
    elsewhere = _ok(_notify(admin_client, without_phone["id"]), 201)

    assert [(notice["notified_at"], notice["channel"], notice["phone"]) for notice in between["notifications"]] == [
        ("2026-12-14T10:00:00Z", "call", "555 000 1111"),
        ("2026-12-14T12:00:00Z", "call", "555 000 1111"),
        ("2026-12-15T10:00:00Z", "message", "555 000 1111"),
    ]
    # The phone of the order comes first; without one, the notice goes to the phone of the customer.
    assert [notice["phone"] for notice in elsewhere["notifications"]] == ["5551234567"]
    assert (first["status"], second["status"], between["status"]) == ("notified", "notified", "notified")
    assert between["status_history"] == first["status_history"]
    # The free days follow the first notice, not the last one.
    assert (
        between["storage"]
        == first["storage"]
        == {
            "free_until": "2026-12-17T10:00:00Z",
            "days_charged": 0,
            "fee_cents": 0,
        }
    )
    assert _timeline(session) == [*steps, ("finished", "notified", None)]
    assert [(entry.action, entry.entity_type) for entry in audit_rows(session)[entries:]] == [
        ("create", "order_notification"),
        ("create", "order_notification"),
        ("create", "order_notification"),
        ("status_change", "service_order"),
    ]


@pytest.mark.parametrize("status", [*WORKSHOP[:-1], "delivered", "cancelled"])
def test_an_order_that_is_not_finished_or_notified_takes_no_notice(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock, status: str
) -> None:
    order = _order(admin_client, vehicle)
    before = _reach(admin_client, order["id"], status)
    snapshot = _snapshot(session)

    responses = [
        _notify(admin_client, order["id"]),
        # The status of the order is told before anything about the date.
        _notify(admin_client, order["id"], notified_at="2020-01-01T00:00:00Z"),
    ]

    assert all(_refused(response, NOT_FINISHED) for response in responses)
    assert _snapshot(session) == snapshot
    assert _read(admin_client, order["id"]) == before


def test_a_notice_dated_before_the_reception_or_in_the_future_is_a_409_and_stores_nothing(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], "finished")
    clock.advance(DAY)
    snapshot = _snapshot(session)

    outside = [
        _notify(admin_client, order["id"], notified_at="2026-12-14T08:59:59Z"),
        _notify(admin_client, order["id"], notified_at="2026-12-15T09:00:01Z"),
        _notify(admin_client, order["id"], notified_at="2026-12-15T03:00:01-06:00"),
    ]

    assert all(_refused(response, OUTSIDE_STAY) for response in outside)
    assert _snapshot(session) == snapshot
    assert _read(admin_client, order["id"])["status"] == "finished"
    # The moment the vehicle arrived and this very moment are both inside the stay.
    edges = [
        _notify(admin_client, order["id"], notified_at=moment)
        for moment in ("2026-12-14T09:00:00Z", "2026-12-15T09:00:00Z")
    ]
    assert [response.status_code for response in edges] == [201, 201]


@pytest.mark.parametrize(
    ("body", "invalid"),
    [
        ({}, "channel"),
        ({"channel": "email"}, "channel"),
        ({"channel": None}, "channel"),
        ({"channel": "call", "phone": "12"}, "phone"),
        ({"channel": "call", "phone": ""}, "phone"),
        ({"channel": "call", "phone": "p" * 21}, "phone"),
        ({"channel": "call", "notified_at": "2026-12-14T10:00:00"}, "notified_at"),
        ({"channel": "call", "notified_at": "yesterday"}, "notified_at"),
        ({"channel": "call", "notified_by": str(uuid4())}, "notified_by"),
        ({"channel": "call", "note": "x"}, "note"),
    ],
)
def test_an_invalid_notice_is_a_422_and_stores_nothing(
    admin_client: TestClient, vehicle: Vehicle, session: Session, body: dict[str, object], invalid: str
) -> None:
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], "finished")
    snapshot = _snapshot(session)

    response = admin_client.post(f"{ORDERS}/{order['id']}/notifications", json=body)

    assert _invalid(response, invalid)
    assert _snapshot(session) == snapshot


def test_an_order_holds_at_most_fifty_notices(
    admin_client: TestClient, admin: User, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    full, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    for order in (full, other):
        _reach(admin_client, order["id"], "finished")
    _fill_notices(session, full["id"], admin.id, MAX_NOTIFICATIONS - 1)

    last = _notify(admin_client, full["id"])
    snapshot = _snapshot(session)
    one_more = _notify(admin_client, full["id"])
    elsewhere = _notify(admin_client, other["id"])

    assert MAX_NOTIFICATIONS == 50
    assert (last.status_code, elsewhere.status_code) == (201, 201)
    assert _refused(one_more, NOTICES_FULL)
    assert len(last.json()["notifications"]) == MAX_NOTIFICATIONS
    assert count(session, OrderNotificationModel) == MAX_NOTIFICATIONS + 1
    assert _snapshot(session)[3:] == (snapshot[3], snapshot[4] + 2)


def test_storage_is_charged_per_started_day_after_three_free_ones_and_stops_at_the_delivery(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], "finished")
    clock.advance(timedelta(hours=1))
    notified = _ok(_notify(admin_client, order["id"]), 201)
    clock.advance(3 * DAY)
    on_time = _read(admin_client, order["id"])
    clock.advance(timedelta(seconds=1))
    late = _read(admin_client, order["id"])
    clock.advance(2 * DAY)
    again = _ok(_notify(admin_client, order["id"]), 201)
    delivered = _ok(_status(admin_client, order["id"], "delivered"))
    clock.advance(30 * DAY)
    long_after = _read(admin_client, order["id"])
    settled = _ok(_pay(admin_client, order["id"], amount_cents=45_000), 201)

    free = {"free_until": "2026-12-17T10:00:00Z"}
    assert notified["storage"] == on_time["storage"] == free | {"days_charged": 0, "fee_cents": 0}
    assert late["storage"] == free | {"days_charged": 1, "fee_cents": 15_000}
    assert late["balance"] == NO_BALANCE | {"storage_cents": 15_000, "charged_cents": 15_000, "due_cents": 15_000}
    assert again["storage"] == delivered["storage"] == free | {"days_charged": 3, "fee_cents": 45_000}
    assert delivered["delivered_at"] == "2026-12-19T10:00:01Z"
    assert long_after == delivered
    assert settled["balance"] == {
        "work_cents": 0,
        "storage_cents": 45_000,
        "charged_cents": 45_000,
        "paid_cents": 45_000,
        "due_cents": 0,
    }


def test_the_storage_of_a_cancelled_order_stops_at_its_cancellation_and_an_earlier_notice_moves_the_free_days(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], "finished")
    clock.advance(DAY)
    _ok(_notify(admin_client, order["id"]), 201)
    clock.advance(4 * DAY)
    # A notice given earlier and written down late: the free days follow the earliest one.
    earlier = _ok(_notify(admin_client, order["id"], notified_at="2026-12-14T09:00:00Z"), 201)
    cancelled = _ok(_status(admin_client, order["id"], "cancelled", note=WHY))
    clock.advance(30 * DAY)

    assert earlier["storage"] == {"free_until": "2026-12-17T09:00:00Z", "days_charged": 2, "fee_cents": 30_000}
    assert cancelled["storage"] == earlier["storage"]
    assert _read(admin_client, order["id"]) == cancelled


def test_a_payment_is_stored_with_who_received_it_and_its_audit_entry(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    order_id = UUID(str(order["id"]))
    clock.advance(timedelta(hours=2))

    response = _pay(admin_client, order_id, method="transfer", amount_cents=45_050)

    body = _ok(response, 201)
    [payment] = body["payments"]
    payment_id = UUID(payment["id"])
    assert payment_id.version == 4
    assert payment == {
        "id": str(payment_id),
        "method": "transfer",
        "amount_cents": 45_050,
        "paid_at": "2026-12-14T11:00:00Z",
        "received_by": str(admin.id),
        "received_by_name": "Admin 1",
        "cancelled_at": None,
        "cancel_reason": None,
    }
    assert body == order | {"payments": [payment], "balance": NO_BALANCE | {"paid_cents": 45_050, "due_cents": -45_050}}
    assert _read(admin_client, order_id) == body
    row = stored_row(session, PaymentModel, payment_id)
    assert row is not None
    assert (row.order_id, row.method, row.amount_cents, row.paid_at, row.received_by) == (
        order_id,
        "transfer",
        45_050,
        T0 + timedelta(hours=2),
        admin.id,
    )
    assert (row.cancelled_at, row.cancel_reason, row.created_at) == (None, None, T0 + timedelta(hours=2))
    [_, entry] = audit_rows(session)
    assert audit_summary(entry) == (admin.id, "create", "payment", payment_id, order_id)
    assert entry.changes == {
        "method": {"before": None, "after": "transfer"},
        "amount_cents": {"before": None, "after": 45_050},
        "paid_at": {"before": None, "after": "2026-12-14T11:00:00+00:00"},
        "received_by": {"before": None, "after": str(admin.id)},
    }


def test_payments_read_oldest_first_take_a_past_date_and_whole_amounts_up_to_the_limit(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    headers = {"content-type": "application/json"}
    path = f"{ORDERS}/{order['id']}/payments"

    _ok(_pay(admin_client, order["id"], method="other", amount_cents=9_999_999_999, paid_at=None), 201)
    _ok(_pay(admin_client, order["id"], method="card", amount_cents=1, paid_at="2026-12-01T10:00:00-06:00"), 201)
    clock.advance(timedelta(minutes=1))
    # JSON has one kind of number: 2.0 is 2. Money still comes out as an integer.
    lax = admin_client.post(path, content='{"method": "cash", "amount_cents": 25000.0}', headers=headers)

    body = _ok(lax, 201)
    assert [(payment["paid_at"], payment["method"], payment["amount_cents"]) for payment in body["payments"]][:2] == [
        ("2026-12-01T16:00:00Z", "card", 1),
        ("2026-12-14T09:00:00Z", "other", 9_999_999_999),
    ]
    assert '"amount_cents":25000,' in lax.text
    assert body["balance"] == NO_BALANCE | {"paid_cents": 10_000_025_000, "due_cents": -10_000_025_000}
    assert sorted(row[1] for row in _snapshot(session)[3]) == [1, 25_000, 9_999_999_999]


@pytest.mark.parametrize(
    ("fields", "invalid"),
    [
        ({"method": "check"}, "method"),
        ({"method": ""}, "method"),
        ({"method": None}, "method"),
        ({"amount_cents": 0}, "amount_cents"),
        ({"amount_cents": -1}, "amount_cents"),
        ({"amount_cents": 10_000_000_000}, "amount_cents"),
        ({"amount_cents": 10.5}, "amount_cents"),
        ({"amount_cents": "100"}, "amount_cents"),
        ({"amount_cents": True}, "amount_cents"),
        ({"amount_cents": None}, "amount_cents"),
        ({"paid_at": "2026-12-14T10:00:00"}, "paid_at"),
        ({"paid_at": "today"}, "paid_at"),
        ({"received_by": str(uuid4())}, "received_by"),
        ({"cancel_reason": "x"}, "cancel_reason"),
    ],
)
def test_an_invalid_payment_is_a_422_and_stores_nothing(
    admin_client: TestClient, vehicle: Vehicle, session: Session, fields: dict[str, object], invalid: str
) -> None:
    order = _order(admin_client, vehicle)
    snapshot = _snapshot(session)

    response = _pay(admin_client, order["id"], **fields)
    missing = [
        admin_client.post(
            f"{ORDERS}/{order['id']}/payments", json={name: value for name, value in CASH.items() if name != key}
        )
        for key in ("method", "amount_cents")
    ]

    assert _invalid(response, invalid)
    assert [_invalid(response, key) for response, key in zip(missing, ("method", "amount_cents"), strict=True)]
    assert _snapshot(session) == snapshot


@pytest.mark.parametrize("status", [*WORKSHOP, "notified", "delivered"])
def test_payments_are_taken_in_every_status_but_cancelled_and_never_dated_in_the_future(  # noqa: PLR0917 - fixtures
    admin_client: TestClient,
    vehicle: Vehicle,
    spare_vehicle: Vehicle,
    session: Session,
    clock: FixedClock,
    status: str,
) -> None:
    order, dropped = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    work = f"{ORDERS}/{order['id']}/work-items"
    item = _ok(admin_client.post(work, json={"kind": "part", "description": "Pads", "unit_price_cents": 80_000}), 201)
    _ok(admin_client.post(f"{work}/{item['id']}/status", json={"status": "done"}))
    before = _reach(admin_client, order["id"], status)
    _reach(admin_client, dropped["id"], "cancelled")
    snapshot = _snapshot(session)

    refused = [_pay(admin_client, dropped["id"]), _pay(admin_client, dropped["id"], paid_at="2030-01-01T00:00:00Z")]
    future = _pay(admin_client, order["id"], paid_at="2026-12-14T09:00:01Z")
    unchanged = _snapshot(session)
    paid = _ok(_pay(admin_client, order["id"], paid_at="2026-12-14T09:00:00Z"), 201)

    # What the order is comes before anything about the date.
    assert all(_refused(response, NO_PAYMENTS) for response in refused)
    assert _refused(future, IN_THE_FUTURE)
    assert unchanged == snapshot
    assert paid == before | {
        "payments": paid["payments"],
        "balance": before["balance"] | {"paid_cents": 50_000, "due_cents": 30_000},
    }
    assert len(paid["payments"]) == 1


def test_an_order_holds_at_most_one_hundred_payments_cancelled_ones_included(
    admin_client: TestClient, admin: User, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    full, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    _fill_payments(session, full["id"], admin.id, MAX_PAYMENTS - 1)

    last = _ok(_pay(admin_client, full["id"]), 201)
    one_more = _pay(admin_client, full["id"])
    elsewhere = _pay(admin_client, other["id"])
    entries = len(audit_rows(session))
    newest = max(last["payments"], key=lambda payment: payment["amount_cents"])
    _ok(_cancel(admin_client, full["id"], newest["id"]))
    after_cancelling = _pay(admin_client, full["id"])

    assert MAX_PAYMENTS == 100
    assert elsewhere.status_code == 201
    assert len(last["payments"]) == MAX_PAYMENTS
    assert _refused(one_more, PAYMENTS_FULL)
    # Two orders, the hundredth payment and the one of the other order: the refused one left no entry.
    assert entries == 4
    # Cancelling makes no room: the payment is still part of the order.
    assert _refused(after_cancelling, PAYMENTS_FULL)
    assert count(session, PaymentModel) == MAX_PAYMENTS + 1


@pytest.mark.parametrize("status", [*WORKSHOP, "notified", "delivered", "cancelled"])
def test_a_payment_is_cancelled_with_a_reason_in_any_status_and_nothing_is_deleted(  # noqa: PLR0917 - fixtures
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session, clock: FixedClock, status: str
) -> None:
    order = _order(admin_client, vehicle)
    order_id = UUID(str(order["id"]))
    kept = _ok(_pay(admin_client, order_id, amount_cents=20_000), 201)["payments"][0]
    clock.advance(timedelta(minutes=1))
    mistaken = _ok(_pay(admin_client, order_id, amount_cents=70_000), 201)["payments"][1]
    before = _reach(admin_client, order_id, status)
    entries = len(audit_rows(session))
    clock.advance(timedelta(hours=1))

    response = _cancel(admin_client, order_id, mistaken["id"], "  Typed twice ")

    body = _ok(response)
    cancelled = mistaken | {"cancelled_at": "2026-12-14T10:01:00Z", "cancel_reason": "Typed twice"}
    assert body == before | {
        "payments": [kept, cancelled],
        "balance": before["balance"] | {"paid_cents": 20_000, "due_cents": -20_000},
    }
    assert before["balance"]["paid_cents"] == 90_000
    assert _read(admin_client, order_id) == body
    row = stored_row(session, PaymentModel, mistaken["id"])
    assert row is not None
    assert (row.amount_cents, row.method, row.cancelled_at, row.cancel_reason) == (
        70_000,
        "cash",
        T0 + timedelta(hours=1, minutes=1),
        "Typed twice",
    )
    assert count(session, PaymentModel) == 2
    [entry] = audit_rows(session)[entries:]
    assert audit_summary(entry) == (admin.id, "cancel", "payment", UUID(mistaken["id"]), order_id)
    assert entry.changes == {
        "cancelled_at": {"before": None, "after": "2026-12-14T10:01:00+00:00"},
        "cancel_reason": {"before": None, "after": "Typed twice"},
    }


def test_a_payment_is_cancelled_once_only_in_its_own_order_and_never_deleted(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    order, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    payment = _ok(_pay(admin_client, order["id"]), 201)["payments"][0]
    path = f"{ORDERS}/{order['id']}/payments/{payment['id']}"
    done = _ok(_cancel(admin_client, order["id"], payment["id"]))
    snapshot = _snapshot(session)

    unknown = [_cancel(admin_client, order["id"], uuid4()), _cancel(admin_client, other["id"], payment["id"])]
    again = [_cancel(admin_client, order["id"], payment["id"], reason) for reason in ("Again", "Typed twice")]
    invalid = [
        (admin_client.post(f"{path}/cancel", json=body), field)
        for body, field in (
            ({}, "reason"),
            ({"reason": ""}, "reason"),
            ({"reason": "   "}, "reason"),
            ({"reason": "r" * 301}, "reason"),
            ({"reason": "line\nbreak"}, "reason"),
            ({"reason": None}, "reason"),
            ({"reason": "Typed twice", "cancelled_at": "2026-12-14T09:00:00Z"}, "cancelled_at"),
        )
    ]
    no_route = [
        admin_client.delete(f"{path}/cancel"),
        admin_client.patch(f"{path}/cancel", json={"amount_cents": 1}),
        admin_client.put(f"{path}/cancel", json=CASH),
        admin_client.get(f"{path}/cancel"),
        admin_client.delete(f"{ORDERS}/{order['id']}/payments"),
        admin_client.delete(f"{ORDERS}/{order['id']}/notifications"),
        admin_client.delete(f"{ORDERS}/{order['id']}/status"),
    ]

    assert all(_refused(response, "Payment not found", 404) for response in unknown)
    assert all(_refused(response, ALREADY_CANCELLED) for response in again)
    assert all(_invalid(response, field) for response, field in invalid)
    assert (
        admin_client.post(f"{ORDERS}/{order['id']}/payments/not-a-uuid/cancel", json={"reason": "x"}).status_code == 422
    )
    assert [response.status_code for response in no_route] == [405] * 7
    assert _snapshot(session) == snapshot
    assert _read(admin_client, order["id"]) == done


def test_the_balance_adds_work_and_storage_and_takes_off_the_payments_that_stand(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    work = f"{ORDERS}/{order['id']}/work-items"
    labor = {"kind": "labor", "description": "Change the brake pads", "unit_price_cents": 45_000}
    _ok(admin_client.post(work, json=labor), 201)
    dropped = _ok(admin_client.post(work, json=labor | {"kind": "part", "unit_price_cents": 70_000}), 201)
    _ok(admin_client.post(f"{work}/{dropped['id']}/status", json={"status": "cancelled", "reason": "No longer wanted"}))
    _reach(admin_client, order["id"], "notified")
    clock.advance(4 * DAY + timedelta(hours=1))
    _ok(_pay(admin_client, order["id"], amount_cents=30_000), 201)
    clock.advance(timedelta(minutes=1))
    mistaken = _ok(_pay(admin_client, order["id"], amount_cents=45_000), 201)["payments"][1]

    owed = _ok(_cancel(admin_client, order["id"], mistaken["id"]))
    settled = _ok(_pay(admin_client, order["id"], amount_cents=40_000), 201)

    assert owed["totals"]["total_cents"] == 45_000
    assert owed["balance"] == {
        "work_cents": 45_000,
        "storage_cents": 30_000,
        "charged_cents": 75_000,
        "paid_cents": 30_000,
        "due_cents": 45_000,
    }
    assert settled["balance"] == owed["balance"] | {"paid_cents": 70_000, "due_cents": 5_000}


def test_the_payment_method_of_the_form_is_stored_changed_and_cleared_like_the_fuel_level(
    admin_client: TestClient, admin: User, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    created = _order(admin_client, vehicle, payment_method="card")
    blank = _order(admin_client, spare_vehicle, payment_method="")
    path = f"{ORDERS}/{created['id']}"

    changed = _ok(admin_client.patch(path, json={"payment_method": "transfer"}))
    same = _ok(admin_client.patch(path, json={"payment_method": None, "tower": "3"}))
    cleared = _ok(admin_client.patch(path, json={"payment_method": ""}))
    invalid = [
        admin_client.patch(path, json={"payment_method": "check"}),
        admin_client.patch(path, json={"payment_method": " cash"}),
        admin_client.post(
            ORDERS,
            json={"customer_id": str(vehicle.customer_id), "vehicle_id": str(vehicle.id)} | {"payment_method": "CASH"},
        ),
    ]

    assert (created["payment_method"], blank["payment_method"]) == ("card", None)
    assert changed == created | {"payment_method": "transfer"}
    assert same == changed | {"tower": "3"}
    assert cleared == same | {"payment_method": None}
    assert all(_invalid(response, "payment_method") for response in invalid)
    row = stored_row(session, ServiceOrderModel, str(created["id"]))
    assert row is not None
    assert (row.payment_method, count(session, ServiceOrderModel)) == (None, 2)
    order_id = UUID(str(created["id"]))
    first, _, second, third, fourth = audit_rows(session)
    assert first.changes["payment_method"] == {"before": None, "after": "card"}
    assert [audit_summary(entry) for entry in (second, third, fourth)] == [
        (admin.id, "update", "service_order", order_id, order_id)
    ] * 3
    assert [entry.changes for entry in (second, third, fourth)] == [
        {"payment_method": {"before": "card", "after": "transfer"}},
        {"tower": {"before": None, "after": "3"}},
        {"payment_method": {"before": "transfer", "after": None}},
    ]


def _parallel(app: FastAPI, email: str, attempts: int, path: str, body: dict[str, object]) -> list[tuple[int, str]]:
    """Send the same request from `attempts` sessions at once; return each status and problem detail."""
    barrier = Barrier(attempts)

    def send(_: int) -> tuple[int, str]:
        with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as client:
            assert login(client, email).status_code == 200
            barrier.wait(timeout=60)
            response = client.post(path, json=body)
            return response.status_code, response.json().get("detail", "")

    with ThreadPoolExecutor(attempts) as pool:
        return list(pool.map(send, range(attempts)))


def _parallel_order(app: FastAPI, engine: Engine, status: str) -> tuple[User, dict[str, Any]]:
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
        vehicle = store_vehicle(session, store_customer(session).id)
    with TestClient(app, base_url=BASE_URL) as client:
        assert login(client, staff.email).status_code == 200
        order = _order(client, vehicle)
        _reach(client, order["id"], status)
    return staff, order


def test_an_order_delivered_ten_times_at_once_is_delivered_once(concurrent_app: FastAPI, engine: Engine) -> None:
    staff, order = _parallel_order(concurrent_app, engine, "finished")

    results = _parallel(concurrent_app, staff.email, 10, f"{ORDERS}/{order['id']}/status", {"status": "delivered"})

    assert sorted(code for code, _ in results) == [200] + [409] * 9, results
    assert {detail for code, detail in results if code == 409} == {NOT_ALLOWED}
    with Session(engine) as session:
        assert _timeline(session) == [
            (None, "received", None),
            ("received", "finished", None),
            ("finished", "delivered", None),
        ]
        assert [entry.action for entry in audit_rows(session)] == ["create", "status_change", "status_change"]
        row = stored_row(session, ServiceOrderModel, str(order["id"]))
        assert row is not None
        assert (row.status, row.delivered_at is not None) == ("delivered", True)


def test_notices_recorded_at_the_same_time_never_exceed_the_limit_and_notify_the_order_once(
    concurrent_app: FastAPI, engine: Engine
) -> None:
    free, attempts = 3, 10
    staff, order = _parallel_order(concurrent_app, engine, "finished")
    with Session(engine) as session:
        _fill_notices(session, order["id"], staff.id, MAX_NOTIFICATIONS - free)

    results = _parallel(
        concurrent_app, staff.email, attempts, f"{ORDERS}/{order['id']}/notifications", {"channel": "call"}
    )

    assert sorted(code for code, _ in results) == [201] * free + [409] * (attempts - free), results
    assert {detail for code, detail in results if code == 409} == {NOTICES_FULL}
    with Session(engine) as session:
        assert count(session, OrderNotificationModel) == MAX_NOTIFICATIONS
        assert _timeline(session)[2:] == [("finished", "notified", None)]
        kinds = [(entry.action, entry.entity_type) for entry in audit_rows(session)]
        assert kinds.count(("create", "order_notification")) == free
        assert kinds.count(("status_change", "service_order")) == 2


def test_payments_taken_at_the_same_time_never_exceed_the_limit(concurrent_app: FastAPI, engine: Engine) -> None:
    free, attempts = 4, 10
    staff, order = _parallel_order(concurrent_app, engine, "received")
    with Session(engine) as session:
        _fill_payments(session, order["id"], staff.id, MAX_PAYMENTS - free)

    results = _parallel(concurrent_app, staff.email, attempts, f"{ORDERS}/{order['id']}/payments", CASH)

    assert sorted(code for code, _ in results) == [201] * free + [409] * (attempts - free), results
    assert {detail for code, detail in results if code == 409} == {PAYMENTS_FULL}
    with Session(engine) as session:
        assert count(session, PaymentModel) == MAX_PAYMENTS
        assert [entry.entity_type for entry in audit_rows(session)].count("payment") == free


def test_a_payment_cancelled_many_times_at_once_is_cancelled_once(concurrent_app: FastAPI, engine: Engine) -> None:
    staff, order = _parallel_order(concurrent_app, engine, "received")
    with TestClient(concurrent_app, base_url=BASE_URL) as client:
        assert login(client, staff.email).status_code == 200
        payment = _ok(_pay(client, order["id"]), 201)["payments"][0]
    path = f"{ORDERS}/{order['id']}/payments/{payment['id']}/cancel"

    results = _parallel(concurrent_app, staff.email, 8, path, {"reason": "Typed twice"})

    assert sorted(code for code, _ in results) == [200] + [409] * 7, results
    assert {detail for code, detail in results if code == 409} == {ALREADY_CANCELLED}
    with Session(engine) as session:
        assert [(entry.action, entry.entity_type) for entry in audit_rows(session)].count(("cancel", "payment")) == 1
