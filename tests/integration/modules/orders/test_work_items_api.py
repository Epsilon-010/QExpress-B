from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from app.modules.orders.domain.work import MAX_WORK_ITEMS
from app.modules.orders.infrastructure.models import OrderWorkItemModel, ServiceOrderModel
from app.modules.users.domain.user import User
from app.modules.vehicles.domain.vehicle import Vehicle
from app.modules.workers.infrastructure.models import WorkerModel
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
    store_worker,
    stored_row,
)

ORDERS = "/api/v1/orders"
ITEM_FIELDS = {
    "id",
    "kind",
    "description",
    "quantity",
    "unit_price_cents",
    "total_cents",
    "status",
    "worker_id",
    "worker_name",
    "position",
    "cancel_reason",
    "created_at",
}
LIST_FIELDS = {"id", "folio_number", "status", "received_at", "promised_at", "delivered_at", "customer", "vehicle"}
LABOR: dict[str, object] = {"kind": "labor", "description": "Change the brake pads", "unit_price_cents": 45_000}
NO_TOTALS = {"parts_cents": 0, "labor_cents": 0, "outsourced_cents": 0, "total_cents": 0}
NO_BALANCE = {"work_cents": 0, "storage_cents": 0, "charged_cents": 0, "paid_cents": 0, "due_cents": 0}
CLOSED = "A cancelled or delivered order cannot be edited"
FULL = "This order already has the most work items allowed"
NOT_ALLOWED = "That status change is not allowed"
NEEDS_REASON = "A reason is needed to cancel"
ONLY_TO_CANCEL = "A reason is only for cancelling"
FINISHED = "A finished or cancelled work item cannot be edited"
WHY = "No longer wanted"

StoredItem = tuple[str, str, str, int, int, str, str | None, int, str | None]


def _order(client: TestClient, vehicle: Vehicle) -> dict[str, object]:
    response = client.post(ORDERS, json={"customer_id": str(vehicle.customer_id), "vehicle_id": str(vehicle.id)})
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _items(order_id: object) -> str:
    return f"{ORDERS}/{order_id}/work-items"


def _add(client: TestClient, order_id: object, **fields: object) -> dict[str, object]:
    response = client.post(_items(order_id), json=LABOR | fields)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _move(client: TestClient, order_id: object, item_id: object, status: str, **fields: object) -> dict[str, object]:
    response = client.post(f"{_items(order_id)}/{item_id}/status", json={"status": status} | fields)
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def _in_status(client: TestClient, order_id: object, status: str) -> dict[str, object]:
    item = _add(client, order_id)
    if status == "pending":
        return item
    return _move(client, order_id, item["id"], status, **({"reason": WHY} if status == "cancelled" else {}))


def _fill(session: Session, order_id: object, items: int) -> None:
    """Items stored straight in the table, to reach the limit without one request per item."""
    session.add_all(
        OrderWorkItemModel(
            order_id=UUID(str(order_id)),
            kind="labor",
            description="Filler",
            quantity=1,
            unit_price_cents=100,
            status="pending",
            position=position,
        )
        for position in range(1, items + 1)
    )
    session.commit()


def _set_status(session: Session, order_id: object, status: str) -> None:
    session.execute(update(ServiceOrderModel).where(ServiceOrderModel.id == UUID(str(order_id))).values(status=status))
    session.commit()


def _stored(row: OrderWorkItemModel) -> StoredItem:
    return (
        str(row.id),
        row.kind,
        row.description,
        row.quantity,
        row.unit_price_cents,
        row.status,
        None if row.worker_id is None else str(row.worker_id),
        row.position,
        row.cancel_reason,
    )


def _stored_items(session: Session) -> list[StoredItem]:
    session.rollback()
    rows = session.scalars(
        select(OrderWorkItemModel)
        .order_by(OrderWorkItemModel.order_id, OrderWorkItemModel.position)
        .execution_options(populate_existing=True)
    )
    return [_stored(row) for row in rows]


def _as_stored(item: dict[str, object]) -> StoredItem:
    return (
        str(item["id"]),
        str(item["kind"]),
        str(item["description"]),
        int(str(item["quantity"])),
        int(str(item["unit_price_cents"])),
        str(item["status"]),
        None if item["worker_id"] is None else str(item["worker_id"]),
        int(str(item["position"])),
        None if item["cancel_reason"] is None else str(item["cancel_reason"]),
    )


def test_staff_can_add_change_assign_and_move_work(
    staff_client: TestClient, staff: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(staff_client, vehicle)
    worker = store_worker(session)
    path = _items(order["id"])

    added = staff_client.post(path, json=LABOR)
    item_id = added.json()["id"]
    changed = staff_client.patch(f"{path}/{item_id}", json={"quantity": 2})
    assigned = staff_client.patch(f"{path}/{item_id}", json={"worker_id": str(worker.id)})
    started = staff_client.post(f"{path}/{item_id}/status", json={"status": "in_progress"})
    cancelled = staff_client.post(f"{path}/{item_id}/status", json={"status": "cancelled", "reason": WHY})

    codes = [response.status_code for response in (added, changed, assigned, started, cancelled)]
    assert codes == [201, 200, 200, 200, 200]
    assert cancelled.json() == added.json() | {
        "quantity": 2,
        "total_cents": 90_000,
        "worker_id": str(worker.id),
        "worker_name": "Worker 1",
        "status": "cancelled",
        "cancel_reason": WHY,
    }
    order_id = UUID(str(order["id"]))
    assert [audit_summary(entry) for entry in audit_rows(session)] == [
        (staff.id, "create", "service_order", order_id, order_id),
        (staff.id, "create", "order_work_item", UUID(item_id), order_id),
        (staff.id, "update", "order_work_item", UUID(item_id), order_id),
        (staff.id, "assign", "order_work_item", UUID(item_id), order_id),
        (staff.id, "status_change", "order_work_item", UUID(item_id), order_id),
        (staff.id, "cancel", "order_work_item", UUID(item_id), order_id),
    ]


def test_an_admin_adds_work_and_the_item_and_its_audit_entry_are_stored(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    worker = store_worker(session)

    response = admin_client.post(
        _items(order["id"]),
        json={
            "kind": "part",
            "description": "  Brake pads ",
            "quantity": 2,
            "unit_price_cents": 35_050,
            "worker_id": str(worker.id),
        },
    )

    body = response.json()
    assert response.status_code == 201, response.text
    assert set(body) == ITEM_FIELDS
    item_id = UUID(body["id"])
    assert item_id.version == 4
    assert body == {
        "id": str(item_id),
        "kind": "part",
        "description": "Brake pads",
        "quantity": 2,
        "unit_price_cents": 35_050,
        "total_cents": 70_100,
        "status": "pending",
        "worker_id": str(worker.id),
        "worker_name": "Worker 1",
        "position": 1,
        "cancel_reason": None,
        "created_at": body["created_at"],
    }
    assert datetime.fromisoformat(body["created_at"]).utcoffset() is not None
    row = stored_row(session, OrderWorkItemModel, item_id)
    assert row is not None
    assert str(row.order_id) == order["id"]
    assert _stored(row) == (str(item_id), "part", "Brake pads", 2, 35_050, "pending", str(worker.id), 1, None)
    assert row.created_at == datetime.fromisoformat(body["created_at"])
    [_, entry] = audit_rows(session)
    order_id = UUID(str(order["id"]))
    assert audit_summary(entry) == (admin.id, "create", "order_work_item", item_id, order_id)
    assert entry.changes == {
        "kind": {"before": None, "after": "part"},
        "description": {"before": None, "after": "Brake pads"},
        "quantity": {"before": None, "after": 2},
        "unit_price_cents": {"before": None, "after": 35_050},
        "status": {"before": None, "after": "pending"},
        "worker_id": {"before": None, "after": str(worker.id)},
        "position": {"before": None, "after": 1},
    }


def test_work_takes_one_as_quantity_no_worker_and_the_next_position_of_its_order(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle
) -> None:
    order, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)

    first = _add(admin_client, order["id"])
    elsewhere = _add(admin_client, other["id"])
    free = _add(admin_client, order["id"], unit_price_cents=0, worker_id=None)
    _move(admin_client, order["id"], first["id"], "cancelled", reason=WHY)
    third = _add(admin_client, order["id"], quantity=9999, unit_price_cents=99_999_999)

    assert (first["quantity"], first["total_cents"], first["worker_id"], first["worker_name"]) == (
        1,
        45_000,
        None,
        None,
    )
    assert (free["quantity"], free["unit_price_cents"], free["total_cents"]) == (1, 0, 0)
    assert third["total_cents"] == 999_899_990_001
    # A cancelled item keeps its place: positions are never reused.
    assert [item["position"] for item in (first, free, third)] == [1, 2, 3]
    assert elsewhere["position"] == 1


def test_a_whole_number_written_with_decimals_is_read_as_the_whole_number_it_is(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    headers = {"content-type": "application/json"}

    # JSON has one kind of number: 2.0 is 2. Money and quantities still come out as integers.
    added = admin_client.post(
        _items(order["id"]),
        content='{"kind": "part", "description": "Brake pads", "quantity": 2.0, "unit_price_cents": 35050.0}',
        headers=headers,
    )
    changed = admin_client.patch(
        f"{_items(order['id'])}/{added.json()['id']}",
        content='{"quantity": 3.0, "unit_price_cents": 1e2}',
        headers=headers,
    )

    assert (added.status_code, changed.status_code) == (201, 200), changed.text
    for body, expected in ((added.json(), (2, 35_050, 70_100)), (changed.json(), (3, 100, 300))):
        amounts = (body["quantity"], body["unit_price_cents"], body["total_cents"])
        assert amounts == expected
        assert all(type(amount) is int for amount in amounts)
    assert '"quantity":3,"unit_price_cents":100,"total_cents":300' in changed.text
    assert [(row[3], row[4]) for row in _stored_items(session)] == [(3, 100)]


def test_an_order_is_read_with_its_work_by_position_and_the_three_totals_of_the_form(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    order, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    worker = store_worker(session)
    without_work = admin_client.get(f"{ORDERS}/{order['id']}").json()

    labor = _add(admin_client, order["id"], worker_id=str(worker.id))
    _add(admin_client, other["id"], unit_price_cents=1)
    parts = _add(admin_client, order["id"], kind="part", quantity=2, unit_price_cents=35_000)
    outside = _add(admin_client, order["id"], kind="outsourced", unit_price_cents=80_000)
    dropped = _add(admin_client, order["id"], kind="part", unit_price_cents=99_999)
    before_cancelling = admin_client.get(f"{ORDERS}/{order['id']}").json()["totals"]
    cancelled = _move(admin_client, order["id"], dropped["id"], "cancelled", reason=WHY)
    done = _move(admin_client, order["id"], labor["id"], "done")

    # Before the first item the order reads as it always did, with no work and totals of zero.
    assert without_work == order
    assert (order["work_items"], order["totals"], order["balance"]) == ([], NO_TOTALS, NO_BALANCE)
    assert before_cancelling == {
        "parts_cents": 169_999,
        "labor_cents": 45_000,
        "outsourced_cents": 80_000,
        "total_cents": 294_999,
    }
    # A cancelled item is still listed and no longer counted; a finished one is still counted.
    assert admin_client.get(f"{ORDERS}/{order['id']}").json() == order | {
        "work_items": [done, parts, outside, cancelled],
        "totals": {"parts_cents": 70_000, "labor_cents": 45_000, "outsourced_cents": 80_000, "total_cents": 195_000},
        "balance": NO_BALANCE | {"work_cents": 195_000, "charged_cents": 195_000, "due_cents": 195_000},
    }
    listed = admin_client.get(ORDERS).json()
    assert listed["total"] == 2
    assert all(set(item) == LIST_FIELDS for item in listed["items"])


INVALID_ITEMS: list[tuple[dict[str, object], str]] = [
    ({"kind": "paint"}, "kind"),
    ({"kind": "LABOR"}, "kind"),
    ({"kind": None}, "kind"),
    ({"description": ""}, "description"),
    ({"description": "   "}, "description"),
    ({"description": "d" * 301}, "description"),
    ({"description": "line\nbreak"}, "description"),
    ({"description": None}, "description"),
    ({"quantity": 0}, "quantity"),
    ({"quantity": -1}, "quantity"),
    ({"quantity": 10_000}, "quantity"),
    ({"quantity": 1.5}, "quantity"),
    ({"quantity": "2"}, "quantity"),
    ({"quantity": True}, "quantity"),
    ({"quantity": None}, "quantity"),
    ({"unit_price_cents": -1}, "unit_price_cents"),
    ({"unit_price_cents": 100_000_000}, "unit_price_cents"),
    ({"unit_price_cents": 10.5}, "unit_price_cents"),
    ({"unit_price_cents": "450"}, "unit_price_cents"),
    ({"unit_price_cents": None}, "unit_price_cents"),
    ({"worker_id": "not-a-uuid"}, "worker_id"),
    ({"status": "done"}, "status"),
    ({"position": 7}, "position"),
    ({"total_cents": 1}, "total_cents"),
    ({"cancel_reason": WHY}, "cancel_reason"),
    ({"id": str(uuid4())}, "id"),
]


@pytest.mark.parametrize(
    ("fields", "invalid"), INVALID_ITEMS, ids=[f"{name}-{n}" for n, (_, name) in enumerate(INVALID_ITEMS)]
)
def test_work_with_an_invalid_field_is_a_422_and_stores_nothing(
    admin_client: TestClient, vehicle: Vehicle, session: Session, fields: dict[str, object], invalid: str
) -> None:
    order = _order(admin_client, vehicle)

    response = admin_client.post(_items(order["id"]), json=LABOR | fields)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {invalid}"
    assert _stored_items(session) == []
    assert len(audit_rows(session)) == 1


def test_work_missing_a_required_field_is_a_422(admin_client: TestClient, vehicle: Vehicle, session: Session) -> None:
    order = _order(admin_client, vehicle)

    missing = [
        admin_client.post(_items(order["id"]), json={key: value for key, value in LABOR.items() if key != name})
        for name in ("kind", "description", "unit_price_cents")
    ]

    assert [response.status_code for response in missing] == [422, 422, 422]
    assert [response.json()["detail"] for response in missing] == [
        "Invalid fields: kind",
        "Invalid fields: description",
        "Invalid fields: unit_price_cents",
    ]
    assert admin_client.post(_items(order["id"]), json=[LABOR]).status_code == 422
    assert _stored_items(session) == []


def test_work_is_given_only_to_a_worker_that_exists_and_is_active(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    inactive = store_worker(session, "Worker 2", is_active=False)
    item = _add(admin_client, order["id"])
    path = f"{_items(order['id'])}/{item['id']}"

    unknown = [
        admin_client.post(_items(order["id"]), json=LABOR | {"worker_id": str(uuid4())}),
        admin_client.patch(path, json={"worker_id": str(uuid4()), "quantity": 5}),
    ]
    not_active = [
        admin_client.post(_items(order["id"]), json=LABOR | {"worker_id": str(inactive.id)}),
        admin_client.patch(path, json={"worker_id": str(inactive.id)}),
    ]

    for response in unknown:
        assert response.status_code == 404, response.text
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(404, "Not Found", "Worker not found")
    for response in not_active:
        assert response.status_code == 409, response.text
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(409, "Conflict", "That worker is inactive")
    assert _stored_items(session) == [_as_stored(item)]
    assert len(audit_rows(session)) == 2


def test_changing_work_updates_only_what_is_sent_and_writes_the_difference_to_the_audit_trail(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    item = _add(admin_client, order["id"])
    untouched = _add(admin_client, order["id"], description="Oil change")
    path = f"{_items(order['id'])}/{item['id']}"

    repriced = admin_client.patch(path, json={"unit_price_cents": 50_000, "quantity": 2})
    renamed = admin_client.patch(
        path, json={"description": " New pads ", "kind": "part", "quantity": None, "unit_price_cents": None}
    )
    free = admin_client.patch(path, json={"unit_price_cents": 0})

    assert [response.status_code for response in (repriced, renamed, free)] == [200, 200, 200], free.text
    assert repriced.json() == item | {"unit_price_cents": 50_000, "quantity": 2, "total_cents": 100_000}
    assert renamed.json() == repriced.json() | {"description": "New pads", "kind": "part"}
    assert free.json() == renamed.json() | {"unit_price_cents": 0, "total_cents": 0}
    assert admin_client.get(f"{ORDERS}/{order['id']}").json()["work_items"] == [free.json(), untouched]
    assert _stored_items(session) == [
        (item["id"], "part", "New pads", 2, 0, "pending", None, 1, None),
        _as_stored(untouched),
    ]
    [_, _, _, first, second, third] = audit_rows(session)
    order_id = UUID(str(order["id"]))
    assert audit_summary(first) == (admin.id, "update", "order_work_item", UUID(str(item["id"])), order_id)
    assert audit_summary(second) == audit_summary(third) == audit_summary(first)
    assert first.changes == {
        "unit_price_cents": {"before": 45_000, "after": 50_000},
        "quantity": {"before": 1, "after": 2},
    }
    assert second.changes == {
        "description": {"before": "Change the brake pads", "after": "New pads"},
        "kind": {"before": "labor", "after": "part"},
    }
    assert third.changes == {"unit_price_cents": {"before": 50_000, "after": 0}}


def test_a_null_worker_takes_the_worker_off_and_a_missing_one_keeps_it(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    first, second = store_worker(session, "Worker 1"), store_worker(session, "Worker 2")
    item = _add(admin_client, order["id"])
    path = f"{_items(order['id'])}/{item['id']}"

    assigned = admin_client.patch(path, json={"worker_id": str(first.id)})
    kept = admin_client.patch(path, json={"quantity": 2})
    both = admin_client.patch(path, json={"worker_id": str(second.id), "quantity": 3})
    released = admin_client.patch(path, json={"worker_id": None})

    assert [response.status_code for response in (assigned, kept, both, released)] == [200, 200, 200, 200]
    assert assigned.json() == item | {"worker_id": str(first.id), "worker_name": "Worker 1"}
    assert kept.json() == assigned.json() | {"quantity": 2, "total_cents": 90_000}
    assert both.json() == kept.json() | {"worker_id": str(second.id), "worker_name": "Worker 2", "quantity": 3} | {
        "total_cents": 135_000
    }
    assert released.json() == both.json() | {"worker_id": None, "worker_name": None}
    assert _stored_items(session) == [_as_stored(released.json())]
    entries = audit_rows(session)[2:]
    order_id = UUID(str(order["id"]))
    assert [audit_summary(entry) for entry in entries] == [
        (admin.id, action, "order_work_item", UUID(str(item["id"])), order_id)
        for action in ("assign", "update", "update", "assign")
    ]
    assert [entry.changes for entry in entries] == [
        {"worker_id": {"before": None, "after": str(first.id)}},
        {"quantity": {"before": 1, "after": 2}},
        {"worker_id": {"before": str(first.id), "after": str(second.id)}, "quantity": {"before": 2, "after": 3}},
        {"worker_id": {"before": str(second.id), "after": None}},
    ]


def test_a_worker_deactivated_after_being_assigned_stays_on_the_item(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    worker = store_worker(session)
    item = _add(admin_client, order["id"], worker_id=str(worker.id))
    path = f"{_items(order['id'])}/{item['id']}"
    session.execute(update(WorkerModel).where(WorkerModel.id == worker.id).values(is_active=False))
    session.commit()

    resent = admin_client.patch(path, json={"worker_id": str(worker.id), "quantity": 2})
    done = admin_client.post(f"{path}/status", json={"status": "done"})
    again = admin_client.post(_items(order["id"]), json=LABOR | {"worker_id": str(worker.id)})

    assert (resent.status_code, done.status_code) == (200, 200)
    assert done.json() == item | {"quantity": 2, "total_cents": 90_000, "status": "done"}
    assert done.json()["worker_name"] == "Worker 1"
    assert admin_client.get(f"{ORDERS}/{order['id']}").json()["work_items"] == [done.json()]
    assert again.json() == problem(409, "Conflict", "That worker is inactive")


def test_an_unchanged_item_writes_no_audit_entry(admin_client: TestClient, vehicle: Vehicle, session: Session) -> None:
    order = _order(admin_client, vehicle)
    worker = store_worker(session)
    item = _add(admin_client, order["id"], worker_id=str(worker.id))
    path = f"{_items(order['id'])}/{item['id']}"

    same = [
        admin_client.patch(path, json={}),
        admin_client.patch(path, json={"kind": None, "description": None, "quantity": None, "unit_price_cents": None}),
        admin_client.patch(path, json={"description": " Change the brake pads ", "quantity": 1, "kind": "labor"}),
        admin_client.patch(path, json={"worker_id": str(worker.id), "unit_price_cents": 45_000}),
    ]

    assert [response.status_code for response in same] == [200, 200, 200, 200]
    assert all(response.json() == item for response in same)
    assert _stored_items(session) == [_as_stored(item)]
    assert [(entry.action, entry.entity_type) for entry in audit_rows(session)] == [
        ("create", "service_order"),
        ("create", "order_work_item"),
    ]


@pytest.mark.parametrize(
    ("body", "invalid"),
    [
        ({"kind": "paint"}, "kind"),
        ({"description": ""}, "description"),
        ({"description": "d" * 301}, "description"),
        ({"description": "tab\there"}, "description"),
        ({"quantity": 0}, "quantity"),
        ({"quantity": 10_000}, "quantity"),
        ({"quantity": 1.5}, "quantity"),
        ({"unit_price_cents": -1}, "unit_price_cents"),
        ({"unit_price_cents": 100_000_000}, "unit_price_cents"),
        ({"unit_price_cents": 0.5}, "unit_price_cents"),
        ({"worker_id": "nobody"}, "worker_id"),
        ({"status": "done"}, "status"),
        ({"position": 2}, "position"),
        ({"cancel_reason": WHY}, "cancel_reason"),
        ({"quantity": 2, "id": str(uuid4())}, "id"),
    ],
)
def test_an_invalid_change_is_a_422_and_leaves_the_item_unchanged(
    admin_client: TestClient, vehicle: Vehicle, session: Session, body: dict[str, object], invalid: str
) -> None:
    order = _order(admin_client, vehicle)
    item = _add(admin_client, order["id"])

    response = admin_client.patch(f"{_items(order['id'])}/{item['id']}", json=body)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {invalid}"
    assert _stored_items(session) == [_as_stored(item)]
    assert len(audit_rows(session)) == 2


@pytest.mark.parametrize("status", ["done", "cancelled"])
def test_a_finished_or_cancelled_item_cannot_be_edited(
    admin_client: TestClient, vehicle: Vehicle, session: Session, status: str
) -> None:
    order = _order(admin_client, vehicle)
    worker = store_worker(session)
    item = _in_status(admin_client, order["id"], status)
    path = f"{_items(order['id'])}/{item['id']}"
    entries = len(audit_rows(session))

    responses = [
        admin_client.patch(path, json={"quantity": 2}),
        admin_client.patch(path, json={"worker_id": str(worker.id)}),
        # What the item is comes before whether the worker exists.
        admin_client.patch(path, json={"worker_id": str(uuid4())}),
        admin_client.patch(path, json={}),
    ]

    for response in responses:
        assert response.status_code == 409, response.text
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(409, "Conflict", FINISHED)
    assert _stored_items(session) == [_as_stored(item)]
    assert len(audit_rows(session)) == entries


@pytest.mark.parametrize(
    "move", [("pending", "in_progress"), ("pending", "done"), ("in_progress", "done"), ("done", "in_progress")]
)
def test_work_moves_forward_or_is_reopened_and_the_move_is_audited_as_a_status_change(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session, move: tuple[str, str]
) -> None:
    start, end = move
    order = _order(admin_client, vehicle)
    item = _in_status(admin_client, order["id"], start)

    response = admin_client.post(f"{_items(order['id'])}/{item['id']}/status", json={"status": end, "reason": None})

    assert response.status_code == 200, response.text
    assert response.json() == item | {"status": end}
    assert _stored_items(session) == [_as_stored(item | {"status": end})]
    entry = audit_rows(session)[-1]
    order_id = UUID(str(order["id"]))
    assert audit_summary(entry) == (admin.id, "status_change", "order_work_item", UUID(str(item["id"])), order_id)
    assert entry.changes == {"status": {"before": start, "after": end}}


@pytest.mark.parametrize("start", ["pending", "in_progress", "done"])
def test_work_that_is_not_cancelled_is_cancelled_with_a_reason_that_is_stored_and_audited(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session, start: str
) -> None:
    order = _order(admin_client, vehicle)
    item = _in_status(admin_client, order["id"], start)

    response = admin_client.post(
        f"{_items(order['id'])}/{item['id']}/status", json={"status": "cancelled", "reason": f"  {WHY} "}
    )

    assert response.status_code == 200, response.text
    assert response.json() == item | {"status": "cancelled", "cancel_reason": WHY}
    assert _stored_items(session) == [_as_stored(response.json())]
    assert admin_client.get(f"{ORDERS}/{order['id']}").json()["totals"] == NO_TOTALS
    entry = audit_rows(session)[-1]
    order_id = UUID(str(order["id"]))
    assert audit_summary(entry) == (admin.id, "cancel", "order_work_item", UUID(str(item["id"])), order_id)
    assert entry.changes == {
        "status": {"before": start, "after": "cancelled"},
        "cancel_reason": {"before": None, "after": WHY},
    }


REFUSED_MOVES: list[tuple[str, dict[str, object], str]] = [
    ("pending", {"status": "pending"}, NOT_ALLOWED),
    ("in_progress", {"status": "pending"}, NOT_ALLOWED),
    ("in_progress", {"status": "in_progress"}, NOT_ALLOWED),
    ("done", {"status": "pending"}, NOT_ALLOWED),
    ("done", {"status": "done"}, NOT_ALLOWED),
    ("done", {"status": "cancelled"}, NEEDS_REASON),
    ("done", {"status": "in_progress", "reason": WHY}, ONLY_TO_CANCEL),
    ("cancelled", {"status": "pending"}, NOT_ALLOWED),
    ("cancelled", {"status": "in_progress"}, NOT_ALLOWED),
    ("cancelled", {"status": "done"}, NOT_ALLOWED),
    ("cancelled", {"status": "cancelled", "reason": "Again"}, NOT_ALLOWED),
    ("pending", {"status": "cancelled"}, NEEDS_REASON),
    ("pending", {"status": "cancelled", "reason": None}, NEEDS_REASON),
    ("in_progress", {"status": "cancelled"}, NEEDS_REASON),
    ("pending", {"status": "in_progress", "reason": WHY}, ONLY_TO_CANCEL),
    ("pending", {"status": "done", "reason": WHY}, ONLY_TO_CANCEL),
    ("in_progress", {"status": "done", "reason": WHY}, ONLY_TO_CANCEL),
]


@pytest.mark.parametrize(
    "refused",
    REFUSED_MOVES,
    ids=[f"{start}-to-{body['status']}-{n}" for n, (start, body, _) in enumerate(REFUSED_MOVES)],
)
def test_a_refused_status_move_is_a_409_and_leaves_the_item_as_it_was(
    admin_client: TestClient, vehicle: Vehicle, session: Session, refused: tuple[str, dict[str, object], str]
) -> None:
    start, body, detail = refused
    order = _order(admin_client, vehicle)
    item = _in_status(admin_client, order["id"], start)
    entries = len(audit_rows(session))

    response = admin_client.post(f"{_items(order['id'])}/{item['id']}/status", json=body)

    assert response.status_code == 409, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(409, "Conflict", detail)
    assert _stored_items(session) == [_as_stored(item)]
    assert len(audit_rows(session)) == entries


@pytest.mark.parametrize(
    ("body", "invalid"),
    [
        ({}, "status"),
        ({"status": "paused"}, "status"),
        ({"status": None}, "status"),
        ({"status": "cancelled", "reason": ""}, "reason"),
        ({"status": "cancelled", "reason": "   "}, "reason"),
        ({"status": "cancelled", "reason": "r" * 301}, "reason"),
        ({"status": "cancelled", "reason": "line\nbreak"}, "reason"),
        ({"status": "done", "reason": 5}, "reason"),
        ({"status": "done", "note": "x"}, "note"),
    ],
)
def test_an_invalid_status_change_is_a_422_and_leaves_the_item_as_it_was(
    admin_client: TestClient, vehicle: Vehicle, session: Session, body: dict[str, object], invalid: str
) -> None:
    order = _order(admin_client, vehicle)
    item = _add(admin_client, order["id"])

    response = admin_client.post(f"{_items(order['id'])}/{item['id']}/status", json=body)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {invalid}"
    assert _stored_items(session) == [_as_stored(item)]
    assert len(audit_rows(session)) == 2


def test_an_order_holds_at_most_two_hundred_work_items(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    full, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    _fill(session, full["id"], MAX_WORK_ITEMS - 1)

    last = admin_client.post(_items(full["id"]), json=LABOR)
    one_more = admin_client.post(_items(full["id"]), json=LABOR)
    elsewhere = admin_client.post(_items(other["id"]), json=LABOR)
    entries_while_full = len(audit_rows(session))
    cancelled = _move(admin_client, full["id"], last.json()["id"], "cancelled", reason=WHY)
    after_cancelling = admin_client.post(_items(full["id"]), json=LABOR)

    assert MAX_WORK_ITEMS == 200
    assert (last.status_code, elsewhere.status_code) == (201, 201)
    assert (last.json()["position"], elsewhere.json()["position"]) == (200, 1)
    assert one_more.status_code == 409, one_more.text
    assert one_more.headers["content-type"] == "application/problem+json"
    assert one_more.json() == problem(409, "Conflict", FULL)
    # Two orders, the 200th item and the one of the other order: the refused one left no entry.
    assert entries_while_full == 4
    # Cancelling makes no room: the item is still part of the order.
    assert cancelled["status"] == "cancelled"
    assert after_cancelling.json() == problem(409, "Conflict", FULL)
    assert len(admin_client.get(f"{ORDERS}/{full['id']}").json()["work_items"]) == MAX_WORK_ITEMS
    assert count(session, OrderWorkItemModel) == MAX_WORK_ITEMS + 1


def test_work_added_at_the_same_time_never_exceeds_the_limit_nor_shares_a_position(
    concurrent_app: FastAPI, engine: Engine
) -> None:
    free, attempts = 5, 12
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
        vehicle = store_vehicle(session, store_customer(session).id)
    with TestClient(concurrent_app, base_url=BASE_URL) as client:
        assert login(client, staff.email).status_code == 200
        order = _order(client, vehicle)
    with Session(engine) as session:
        _fill(session, order["id"], MAX_WORK_ITEMS - free)
    barrier = Barrier(attempts)

    def add(_: int) -> tuple[int, str, int | None]:
        with TestClient(concurrent_app, base_url=BASE_URL, raise_server_exceptions=False) as client:
            assert login(client, staff.email).status_code == 200
            barrier.wait(timeout=60)
            response = client.post(_items(order["id"]), json=LABOR)
            body = response.json()
            return response.status_code, body.get("detail", ""), body.get("position")

    with ThreadPoolExecutor(attempts) as pool:
        results = list(pool.map(add, range(attempts)))

    assert sorted(code for code, _, _ in results) == [201] * free + [409] * (attempts - free), results
    assert {detail for code, detail, _ in results if code == 409} == {FULL}
    assert sorted(position for code, _, position in results if code == 201 and position is not None) == list(
        range(MAX_WORK_ITEMS - free + 1, MAX_WORK_ITEMS + 1)
    )
    with Session(engine) as session:
        positions = session.scalars(select(OrderWorkItemModel.position).order_by(OrderWorkItemModel.position))
        assert list(positions) == list(range(1, MAX_WORK_ITEMS + 1))
        assert [entry.entity_type for entry in audit_rows(session)].count("order_work_item") == free


@pytest.mark.parametrize("status", ["delivered", "cancelled"])
def test_the_work_of_a_delivered_or_cancelled_order_cannot_be_changed(
    admin_client: TestClient, vehicle: Vehicle, session: Session, status: str
) -> None:
    order = _order(admin_client, vehicle)
    item = _add(admin_client, order["id"])
    path = f"{_items(order['id'])}/{item['id']}"
    _set_status(session, order["id"], status)

    responses = [
        admin_client.post(_items(order["id"]), json=LABOR),
        admin_client.patch(path, json={"quantity": 2}),
        admin_client.post(f"{path}/status", json={"status": "done"}),
        # The state of the order is told before whether the item exists.
        admin_client.post(f"{_items(order['id'])}/{uuid4()}/status", json={"status": "done"}),
    ]

    for response in responses:
        assert response.status_code == 409, response.text
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(409, "Conflict", CLOSED)
    # The work of a closed order is still read, with its totals; a cancelled one charges nothing.
    owed = {"work_cents": 45_000, "charged_cents": 45_000, "due_cents": 45_000} if status == "delivered" else {}
    assert admin_client.get(f"{ORDERS}/{order['id']}").json() == order | {
        "status": status,
        "work_items": [item],
        "totals": NO_TOTALS | {"labor_cents": 45_000, "total_cents": 45_000},
        "balance": NO_BALANCE | owed,
    }
    assert _stored_items(session) == [_as_stored(item)]
    assert len(audit_rows(session)) == 2


def test_an_unknown_order_or_item_is_a_404(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    order, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    item = _add(admin_client, order["id"])
    unknown_order = _items(uuid4())

    no_order = [
        admin_client.post(unknown_order, json=LABOR),
        admin_client.patch(f"{unknown_order}/{item['id']}", json={"quantity": 2}),
        admin_client.post(f"{unknown_order}/{item['id']}/status", json={"status": "done"}),
    ]
    no_item = [
        admin_client.patch(f"{_items(order['id'])}/{uuid4()}", json={"quantity": 2}),
        admin_client.post(f"{_items(order['id'])}/{uuid4()}/status", json={"status": "done"}),
        # An item of another order is as unknown as one that does not exist.
        admin_client.patch(f"{_items(other['id'])}/{item['id']}", json={"quantity": 2}),
        admin_client.post(f"{_items(other['id'])}/{item['id']}/status", json={"status": "done"}),
    ]

    for responses, detail in ((no_order, "Order not found"), (no_item, "Work item not found")):
        for response in responses:
            assert response.status_code == 404, response.text
            assert response.headers["content-type"] == "application/problem+json"
            assert response.json() == problem(404, "Not Found", detail)
    assert admin_client.patch(f"{_items(order['id'])}/not-a-uuid", json={"quantity": 2}).status_code == 422
    assert admin_client.post(_items("not-a-uuid"), json=LABOR).status_code == 422
    assert _stored_items(session) == [_as_stored(item)]
    assert len(audit_rows(session)) == 3


def test_work_is_never_deleted_nor_listed_or_replaced_on_its_own(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    item = _add(admin_client, order["id"])
    path = f"{_items(order['id'])}/{item['id']}"

    responses = [
        admin_client.delete(path),
        admin_client.delete(_items(order["id"])),
        admin_client.delete(f"{path}/status"),
        admin_client.get(_items(order["id"])),
        admin_client.get(path),
        admin_client.put(path, json=LABOR),
        admin_client.patch(f"{path}/status", json={"status": "done"}),
    ]

    assert [response.status_code for response in responses] == [405] * 7
    assert _stored_items(session) == [_as_stored(item)]
    assert admin_client.get(f"{ORDERS}/{order['id']}").json()["work_items"] == [item]


@pytest.mark.parametrize("status", ["pending", "in_progress"])
def test_an_order_with_unfinished_work_is_not_delivered(
    admin_client: TestClient, vehicle: Vehicle, session: Session, status: str
) -> None:
    order = _order(admin_client, vehicle)
    path = f"{ORDERS}/{order['id']}/status"
    _in_status(admin_client, order["id"], "done")
    _in_status(admin_client, order["id"], "cancelled")
    item = _in_status(admin_client, order["id"], status)
    finished = admin_client.post(path, json={"status": "finished"}).json()
    entries = len(audit_rows(session))

    refused = admin_client.post(path, json={"status": "delivered"})

    assert refused.status_code == 409, refused.text
    assert refused.json() == problem(409, "Conflict", "An order with unfinished work cannot be delivered")
    assert admin_client.get(f"{ORDERS}/{order['id']}").json() == finished
    assert len(audit_rows(session)) == entries
    # Finished or cancelled, the work is over and the vehicle can leave.
    _move(admin_client, order["id"], item["id"], "done")
    assert admin_client.post(path, json={"status": "delivered"}).json()["status"] == "delivered"
