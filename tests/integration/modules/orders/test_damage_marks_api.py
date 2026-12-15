from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from app.modules.orders.domain.damage import MAX_DAMAGE_MARKS
from app.modules.orders.infrastructure.models import OrderDamageMarkModel, ServiceOrderModel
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
MARK_FIELDS = {"id", "view", "x", "y", "damage_type", "note", "created_at"}
LIST_FIELDS = {"id", "folio_number", "status", "received_at", "promised_at", "delivered_at", "customer", "vehicle"}
DENT: dict[str, object] = {"view": "left", "x": 0.25, "y": 0.75, "damage_type": "dent"}
CLOSED = "A cancelled or delivered order cannot be edited"
FULL = "This order already has the most damage marks allowed"


def _order(client: TestClient, vehicle: Vehicle) -> dict[str, object]:
    response = client.post(ORDERS, json={"customer_id": str(vehicle.customer_id), "vehicle_id": str(vehicle.id)})
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _marks(order_id: object) -> str:
    return f"{ORDERS}/{order_id}/damage-marks"


def _add(client: TestClient, order_id: object, **fields: object) -> dict[str, object]:
    response = client.post(_marks(order_id), json=DENT | fields)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def _fill(session: Session, order_id: object, marks: int) -> None:
    """Marks stored straight in the table, to reach the limit without one request per mark."""
    session.add_all(
        OrderDamageMarkModel(order_id=UUID(str(order_id)), view="top", x=0.5, y=0.5, damage_type="other")
        for _ in range(marks)
    )
    session.commit()


def _set_status(session: Session, order_id: object, status: str) -> None:
    session.execute(update(ServiceOrderModel).where(ServiceOrderModel.id == UUID(str(order_id))).values(status=status))
    session.commit()


def _stored_marks(session: Session) -> list[tuple[str, str, float, float, str, str | None]]:
    session.rollback()
    rows = session.scalars(
        select(OrderDamageMarkModel)
        .order_by(OrderDamageMarkModel.created_at, OrderDamageMarkModel.id)
        .execution_options(populate_existing=True)
    )
    return [(str(row.id), row.view, row.x, row.y, row.damage_type, row.note) for row in rows]


def test_staff_can_add_change_and_remove_a_mark(
    staff_client: TestClient, staff: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(staff_client, vehicle)

    added = staff_client.post(_marks(order["id"]), json=DENT)
    mark_id = added.json()["id"]
    changed = staff_client.patch(f"{_marks(order['id'])}/{mark_id}", json={"damage_type": "crack"})
    removed = staff_client.delete(f"{_marks(order['id'])}/{mark_id}")

    assert [response.status_code for response in (added, changed, removed)] == [201, 200, 204]
    assert changed.json() == added.json() | {"damage_type": "crack"}
    assert _stored_marks(session) == []
    order_id = UUID(str(order["id"]))
    assert [audit_summary(entry) for entry in audit_rows(session)] == [
        (staff.id, "create", "service_order", order_id, order_id),
        (staff.id, "create", "order_damage_mark", UUID(mark_id), order_id),
        (staff.id, "update", "order_damage_mark", UUID(mark_id), order_id),
        (staff.id, "delete", "order_damage_mark", UUID(mark_id), order_id),
    ]


def test_an_admin_adds_a_mark_and_the_mark_and_its_audit_entry_are_stored(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)

    response = admin_client.post(
        _marks(order["id"]), json={"view": "rear", "x": 0, "y": 1, "damage_type": "scratch", "note": " deep "}
    )

    body = response.json()
    assert response.status_code == 201, response.text
    assert set(body) == MARK_FIELDS
    mark_id = UUID(body["id"])
    assert mark_id.version == 4
    assert body == {
        "id": str(mark_id),
        "view": "rear",
        "x": 0.0,
        "y": 1.0,
        "damage_type": "scratch",
        "note": "deep",
        "created_at": body["created_at"],
    }
    assert datetime.fromisoformat(body["created_at"]).utcoffset() is not None
    row = stored_row(session, OrderDamageMarkModel, mark_id)
    assert row is not None
    assert (str(row.order_id), row.view, row.x, row.y, row.damage_type, row.note) == (
        order["id"],
        "rear",
        0.0,
        1.0,
        "scratch",
        "deep",
    )
    assert row.created_at == datetime.fromisoformat(body["created_at"])
    [_, entry] = audit_rows(session)
    order_id = UUID(str(order["id"]))
    assert audit_summary(entry) == (admin.id, "create", "order_damage_mark", mark_id, order_id)
    assert entry.changes == {
        "view": {"before": None, "after": "rear"},
        "x": {"before": None, "after": 0.0},
        "y": {"before": None, "after": 1.0},
        "damage_type": {"before": None, "after": "scratch"},
        "note": {"before": None, "after": "deep"},
    }


def test_an_order_is_read_with_its_marks_oldest_first_and_the_listing_does_not_carry_them(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle
) -> None:
    order, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    without_marks = admin_client.get(f"{ORDERS}/{order['id']}").json()

    first = _add(admin_client, order["id"], view="top", note="")
    _add(admin_client, other["id"])
    second = _add(admin_client, order["id"], view="front", x=0.123456789, y=0.987654321, damage_type="missing")

    # Before the first mark the order reads as it always did, with an empty list of marks.
    assert without_marks == order
    assert order["damage_marks"] == []
    assert first["note"] is None
    assert (second["x"], second["y"]) == (0.123456789, 0.987654321)
    assert admin_client.get(f"{ORDERS}/{order['id']}").json() == order | {"damage_marks": [first, second]}
    listed = admin_client.get(ORDERS).json()
    assert listed["total"] == 2
    assert all(set(item) == LIST_FIELDS for item in listed["items"])


INVALID_MARKS: list[tuple[dict[str, object], str]] = [
    ({"x": -0.001}, "x"),
    ({"x": 1.001}, "x"),
    ({"y": -0.001}, "y"),
    ({"y": 1.001}, "y"),
    ({"x": "middle"}, "x"),
    ({"y": None}, "y"),
    ({"view": "bottom"}, "view"),
    ({"view": "LEFT"}, "view"),
    ({"view": None}, "view"),
    ({"damage_type": "rust"}, "damage_type"),
    ({"damage_type": ""}, "damage_type"),
    ({"note": "n" * 201}, "note"),
    ({"note": "line\nbreak"}, "note"),
    ({"note": 5}, "note"),
    ({"id": str(uuid4())}, "id"),
    ({"order_id": str(uuid4())}, "order_id"),
]


@pytest.mark.parametrize(
    ("fields", "invalid"), INVALID_MARKS, ids=[f"{name}-{n}" for n, (_, name) in enumerate(INVALID_MARKS)]
)
def test_a_mark_with_an_invalid_field_is_a_422_and_stores_nothing(
    admin_client: TestClient, vehicle: Vehicle, session: Session, fields: dict[str, object], invalid: str
) -> None:
    order = _order(admin_client, vehicle)

    response = admin_client.post(_marks(order["id"]), json=DENT | fields)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {invalid}"
    assert _stored_marks(session) == []
    assert len(audit_rows(session)) == 1


def test_a_mark_missing_a_required_field_or_with_a_position_that_is_not_a_number_is_a_422(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    headers = {"content-type": "application/json"}

    missing = [
        admin_client.post(_marks(order["id"]), json={key: value for key, value in DENT.items() if key != name})
        for name in ("view", "x", "y", "damage_type")
    ]
    # Python's JSON reader takes these three, which are not JSON; the schema has to refuse them.
    not_finite = [
        admin_client.post(
            _marks(order["id"]),
            content=f'{{"view": "left", "x": {value}, "y": 0.5, "damage_type": "dent"}}',
            headers=headers,
        )
        for value in ("NaN", "Infinity", "-Infinity", "1e999")
    ]

    assert [response.json()["detail"] for response in missing] == [
        "Invalid fields: view",
        "Invalid fields: x",
        "Invalid fields: y",
        "Invalid fields: damage_type",
    ]
    for response in (*missing, *not_finite):
        assert response.status_code == 422, response.text
        assert response.headers["content-type"] == "application/problem+json"
    assert all(response.json()["detail"] == "Invalid fields: x" for response in not_finite)
    assert admin_client.post(_marks(order["id"]), json=[DENT]).status_code == 422
    assert _stored_marks(session) == []
    assert len(audit_rows(session)) == 1


def test_the_edges_of_the_drawing_are_valid_positions(admin_client: TestClient, vehicle: Vehicle) -> None:
    order = _order(admin_client, vehicle)

    corners = [_add(admin_client, order["id"], x=x, y=y) for x, y in ((0, 0), (1, 1), (0.0, 1.0), (1.0, 0.0))]

    assert [(mark["x"], mark["y"]) for mark in corners] == [(0.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1.0, 0.0)]


def test_changing_a_mark_updates_only_what_is_sent_and_writes_the_difference_to_the_audit_trail(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    mark = _add(admin_client, order["id"], note="deep")
    untouched = _add(admin_client, order["id"], note="other")
    path = f"{_marks(order['id'])}/{mark['id']}"

    retyped = admin_client.patch(path, json={"damage_type": "crack"})
    renoted = admin_client.patch(path, json={"note": " long ", "damage_type": None})

    assert (retyped.status_code, renoted.status_code) == (200, 200), renoted.text
    assert retyped.json() == mark | {"damage_type": "crack"}
    assert renoted.json() == mark | {"damage_type": "crack", "note": "long"}
    assert admin_client.get(f"{ORDERS}/{order['id']}").json()["damage_marks"] == [renoted.json(), untouched]
    assert _stored_marks(session) == [
        (mark["id"], "left", 0.25, 0.75, "crack", "long"),
        (untouched["id"], "left", 0.25, 0.75, "dent", "other"),
    ]
    [_, _, _, first, second] = audit_rows(session)
    order_id = UUID(str(order["id"]))
    assert audit_summary(first) == (admin.id, "update", "order_damage_mark", UUID(str(mark["id"])), order_id)
    assert audit_summary(second) == audit_summary(first)
    assert first.changes == {"damage_type": {"before": "dent", "after": "crack"}}
    assert second.changes == {"note": {"before": "deep", "after": "long"}}


def test_an_empty_string_clears_the_note_and_an_unchanged_mark_writes_no_audit_entry(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    mark = _add(admin_client, order["id"], note="deep")
    path = f"{_marks(order['id'])}/{mark['id']}"

    same = [
        admin_client.patch(path, json={}),
        admin_client.patch(path, json={"note": None}),
        admin_client.patch(path, json={"damage_type": "dent", "note": " deep "}),
    ]
    entries_before_clearing = len(audit_rows(session))
    cleared = admin_client.patch(path, json={"note": ""})

    assert [response.status_code for response in same] == [200, 200, 200]
    assert all(response.json() == mark for response in same)
    assert entries_before_clearing == 2
    assert cleared.status_code == 200
    assert cleared.json() == mark | {"note": None}
    assert _stored_marks(session) == [(mark["id"], "left", 0.25, 0.75, "dent", None)]
    assert [(entry.action, entry.entity_type) for entry in audit_rows(session)] == [
        ("create", "service_order"),
        ("create", "order_damage_mark"),
        ("update", "order_damage_mark"),
    ]
    assert audit_rows(session)[-1].changes == {"note": {"before": "deep", "after": None}}


@pytest.mark.parametrize(
    ("body", "invalid"),
    [
        ({"x": 0.5}, "x"),
        ({"y": 0.5}, "y"),
        ({"view": "top"}, "view"),
        ({"damage_type": "rust"}, "damage_type"),
        ({"damage_type": ""}, "damage_type"),
        ({"note": "n" * 201}, "note"),
        ({"note": "tab\there"}, "note"),
        ({"damage_type": "crack", "id": str(uuid4())}, "id"),
    ],
)
def test_an_invalid_change_is_a_422_and_leaves_the_mark_unchanged(
    admin_client: TestClient, vehicle: Vehicle, session: Session, body: dict[str, object], invalid: str
) -> None:
    order = _order(admin_client, vehicle)
    mark = _add(admin_client, order["id"], note="deep")

    response = admin_client.patch(f"{_marks(order['id'])}/{mark['id']}", json=body)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {invalid}"
    assert _stored_marks(session) == [(mark["id"], "left", 0.25, 0.75, "dent", "deep")]
    assert len(audit_rows(session)) == 2


def test_removing_a_mark_deletes_it_and_writes_what_it_was_to_the_audit_trail(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    mark = _add(admin_client, order["id"], note="deep")
    kept = _add(admin_client, order["id"])
    path = f"{_marks(order['id'])}/{mark['id']}"

    removed = admin_client.delete(path)
    again = admin_client.delete(path)

    assert removed.status_code == 204
    assert removed.content == b""
    assert again.status_code == 404
    assert again.json() == problem(404, "Not Found", "Damage mark not found")
    assert admin_client.get(f"{ORDERS}/{order['id']}").json() == order | {"damage_marks": [kept]}
    assert _stored_marks(session) == [(kept["id"], "left", 0.25, 0.75, "dent", None)]
    [_, _, _, entry] = audit_rows(session)
    order_id = UUID(str(order["id"]))
    assert audit_summary(entry) == (admin.id, "delete", "order_damage_mark", UUID(str(mark["id"])), order_id)
    assert entry.changes == {
        "view": {"before": "left", "after": None},
        "x": {"before": 0.25, "after": None},
        "y": {"before": 0.75, "after": None},
        "damage_type": {"before": "dent", "after": None},
        "note": {"before": "deep", "after": None},
    }


def test_an_order_holds_at_most_two_hundred_marks(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    full, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    _fill(session, full["id"], MAX_DAMAGE_MARKS - 1)

    last = admin_client.post(_marks(full["id"]), json=DENT)
    one_more = admin_client.post(_marks(full["id"]), json=DENT)
    elsewhere = admin_client.post(_marks(other["id"]), json=DENT)
    entries_while_full = len(audit_rows(session))
    removed = admin_client.delete(f"{_marks(full['id'])}/{last.json()['id']}")
    after_removing = admin_client.post(_marks(full["id"]), json=DENT)

    assert MAX_DAMAGE_MARKS == 200
    assert (last.status_code, elsewhere.status_code) == (201, 201)
    assert one_more.status_code == 409, one_more.text
    assert one_more.headers["content-type"] == "application/problem+json"
    assert one_more.json() == problem(409, "Conflict", FULL)
    # Two orders, the 200th mark and the one of the other order: the refused one left no entry.
    assert entries_while_full == 4
    assert (removed.status_code, after_removing.status_code) == (204, 201)
    assert len(admin_client.get(f"{ORDERS}/{full['id']}").json()["damage_marks"]) == MAX_DAMAGE_MARKS
    assert count(session, OrderDamageMarkModel) == MAX_DAMAGE_MARKS + 1


def test_marks_added_at_the_same_time_never_exceed_the_limit(concurrent_app: FastAPI, engine: Engine) -> None:
    free, attempts = 5, 12
    with Session(engine, expire_on_commit=False) as session:
        staff = store_user(session, STAFF_EMAIL)
        vehicle = store_vehicle(session, store_customer(session).id)
    with TestClient(concurrent_app, base_url=BASE_URL) as client:
        assert login(client, staff.email).status_code == 200
        order = _order(client, vehicle)
    with Session(engine) as session:
        _fill(session, order["id"], MAX_DAMAGE_MARKS - free)
    barrier = Barrier(attempts)

    def add(_: int) -> tuple[int, str]:
        with TestClient(concurrent_app, base_url=BASE_URL) as client:
            assert login(client, staff.email).status_code == 200
            barrier.wait(timeout=60)
            response = client.post(_marks(order["id"]), json=DENT)
            return response.status_code, response.json().get("detail", "")

    with ThreadPoolExecutor(attempts) as pool:
        results = list(pool.map(add, range(attempts)))

    assert sorted(code for code, _ in results) == [201] * free + [409] * (attempts - free), results
    assert {detail for code, detail in results if code == 409} == {FULL}
    with Session(engine) as session:
        assert count(session, OrderDamageMarkModel) == MAX_DAMAGE_MARKS
        assert [entry.entity_type for entry in audit_rows(session)].count("order_damage_mark") == free


@pytest.mark.parametrize("status", ["delivered", "cancelled"])
def test_the_marks_of_a_delivered_or_cancelled_order_cannot_be_changed(
    admin_client: TestClient, vehicle: Vehicle, session: Session, status: str
) -> None:
    order = _order(admin_client, vehicle)
    mark = _add(admin_client, order["id"], note="deep")
    path = f"{_marks(order['id'])}/{mark['id']}"
    _set_status(session, order["id"], status)

    responses = [
        admin_client.post(_marks(order["id"]), json=DENT),
        admin_client.patch(path, json={"damage_type": "crack"}),
        admin_client.delete(path),
        admin_client.delete(f"{_marks(order['id'])}/{uuid4()}"),
    ]

    for response in responses:
        assert response.status_code == 409, response.text
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(409, "Conflict", CLOSED)
    # The marks of a closed order are still read.
    assert admin_client.get(f"{ORDERS}/{order['id']}").json() == order | {"status": status, "damage_marks": [mark]}
    assert _stored_marks(session) == [(mark["id"], "left", 0.25, 0.75, "dent", "deep")]
    assert len(audit_rows(session)) == 2


def test_an_unknown_order_or_mark_is_a_404(
    admin_client: TestClient, vehicle: Vehicle, spare_vehicle: Vehicle, session: Session
) -> None:
    order, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    mark = _add(admin_client, order["id"], note="deep")
    unknown_order = _marks(uuid4())

    no_order = [
        admin_client.post(unknown_order, json=DENT),
        admin_client.patch(f"{unknown_order}/{mark['id']}", json={"damage_type": "crack"}),
        admin_client.delete(f"{unknown_order}/{mark['id']}"),
    ]
    no_mark = [
        admin_client.patch(f"{_marks(order['id'])}/{uuid4()}", json={"damage_type": "crack"}),
        admin_client.delete(f"{_marks(order['id'])}/{uuid4()}"),
        # A mark of another order is as unknown as one that does not exist.
        admin_client.patch(f"{_marks(other['id'])}/{mark['id']}", json={"damage_type": "crack"}),
        admin_client.delete(f"{_marks(other['id'])}/{mark['id']}"),
    ]

    for responses, detail in ((no_order, "Order not found"), (no_mark, "Damage mark not found")):
        for response in responses:
            assert response.status_code == 404, response.text
            assert response.headers["content-type"] == "application/problem+json"
            assert response.json() == problem(404, "Not Found", detail)
    assert admin_client.delete(f"{_marks(order['id'])}/not-a-uuid").status_code == 422
    assert admin_client.post(_marks("not-a-uuid"), json=DENT).status_code == 422
    assert _stored_marks(session) == [(mark["id"], "left", 0.25, 0.75, "dent", "deep")]
    assert len(audit_rows(session)) == 3


def test_marks_are_not_listed_replaced_nor_removed_all_at_once(admin_client: TestClient, vehicle: Vehicle) -> None:
    order = _order(admin_client, vehicle)
    mark = _add(admin_client, order["id"])
    path = f"{_marks(order['id'])}/{mark['id']}"

    responses = [
        admin_client.get(_marks(order["id"])),
        admin_client.delete(_marks(order["id"])),
        admin_client.get(path),
        admin_client.put(path, json=DENT),
    ]

    assert [response.status_code for response in responses] == [405, 405, 405, 405]
    assert admin_client.get(f"{ORDERS}/{order['id']}").json()["damage_marks"] == [mark]
