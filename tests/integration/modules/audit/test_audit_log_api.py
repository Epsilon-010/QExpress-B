from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.audit.domain.audit import AuditAction
from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.users.domain.user import User
from tests.integration.modules.support import PASSWORD, problem, store_customer, store_vehicle, store_worker

AUDIT = "/api/v1/audit-log"
ORDERS = "/api/v1/orders"
T0 = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
ENTRY_FIELDS = {
    "id",
    "created_at",
    "user_id",
    "user_name",
    "action",
    "entity_type",
    "entity_id",
    "order_id",
    "folio_number",
    "changes",
}


def _read(client: TestClient, **query: object) -> dict[str, Any]:
    response = client.get(AUDIT, params=query)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _store_entry(session: Session, user: User, minutes: int = 0, **fields: object) -> UUID:
    values: dict[str, object] = {
        "action": "create",
        "entity_type": "worker",
        "entity_id": uuid4(),
        "changes": {},
        "created_at": T0 + timedelta(minutes=minutes),
    } | fields
    row = AuditLogModel(user_id=user.id, **values)
    session.add(row)
    session.commit()
    return row.id


def _ids(page: dict[str, Any]) -> list[str]:
    return [entry["id"] for entry in page["items"]]


def test_staff_and_strangers_cannot_read_the_log(client: TestClient, staff_client: TestClient) -> None:
    refused = staff_client.get(AUDIT)
    assert refused.status_code == 403
    assert refused.json() == problem(403, "Forbidden", "You do not have permission to do this")

    assert client.get(AUDIT).status_code == 401


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_nobody_can_write_the_log(admin_client: TestClient, method: str) -> None:
    assert admin_client.request(method, AUDIT, json={}).status_code == 405


def test_the_admin_reads_who_changed_what_and_when(admin_client: TestClient, staff_client: TestClient) -> None:
    worker = staff_client.post("/api/v1/workers", json={"name": "Worker 1"}).json()
    staff_client.patch(f"/api/v1/workers/{worker['id']}", json={"name": "Worker 2", "phone": "5551234567"})

    page = _read(admin_client)

    assert page["total"] == 2
    updated, created = page["items"]
    assert set(updated) == ENTRY_FIELDS
    assert (updated["action"], updated["entity_type"], updated["entity_id"]) == ("update", "worker", worker["id"])
    assert (updated["user_name"], updated["order_id"], updated["folio_number"]) == ("Staff 1", None, None)
    assert updated["changes"] == {
        "name": {"before": "Worker 1", "after": "Worker 2"},
        "phone": {"before": None, "after": "5551234567"},
    }
    assert created["action"] == "create"
    assert created["changes"]["is_active"] == {"before": None, "after": True}
    assert page["names"] == {updated["user_id"]: "Staff 1", worker["id"]: "Worker 2"}


def test_the_entries_of_an_order_name_everything_they_mention(
    admin_client: TestClient, staff_client: TestClient, session: Session
) -> None:
    customer = store_customer(session)
    vehicle = store_vehicle(session, customer.id, plates="ABC7890")
    bare = store_vehicle(session, customer.id)
    worker = store_worker(session)
    concept = staff_client.get("/api/v1/inventory-concepts").json()["items"][0]
    owner = {"customer_id": str(customer.id)}
    order = staff_client.post(ORDERS, json=owner | {"vehicle_id": str(vehicle.id)}).json()
    other = staff_client.post(ORDERS, json=owner | {"vehicle_id": str(bare.id)}).json()
    path = f"{ORDERS}/{order['id']}"
    work = {"kind": "labor", "description": "Brakes", "quantity": 1, "unit_price_cents": 100}
    assert staff_client.post(f"{path}/work-items", json=work | {"worker_id": str(worker.id)}).status_code == 201
    inventory = {"items": [{"concept_id": concept["id"], "present": True}]}
    assert staff_client.put(f"{path}/inventory", json=inventory).status_code == 200

    page = _read(admin_client, order_id=order["id"])

    assert [entry["entity_type"] for entry in page["items"]] == ["order_inventory", "order_work_item", "service_order"]
    assert {entry["folio_number"] for entry in page["items"]} == {order["folio_number"]}
    assert page["items"][0]["changes"] == {f"{concept['id']}.present": {"before": None, "after": True}}
    assert page["names"] == {
        order["advisor_id"]: "Staff 1",
        str(customer.id): "Customer 1",
        str(vehicle.id): "Nissan Versa (ABC7890)",
        str(worker.id): "Worker 1",
        concept["id"]: concept["name"],
    }
    assert _read(admin_client, order_id=other["id"])["names"][str(bare.id)] == "Nissan Versa"


def test_a_password_is_never_shown(admin_client: TestClient) -> None:
    body = {"name": "Guest 1", "email": "guest1@example.com", "password": PASSWORD, "role": "staff"}
    assert admin_client.post("/api/v1/users", json=body).status_code == 201

    [entry] = _read(admin_client)["items"]

    assert entry["changes"]["password"] == {"before": "***", "after": "***"}


def test_the_newest_entries_come_first_in_pages(admin_client: TestClient, admin: User, session: Session) -> None:
    oldest, newest, middle = (str(_store_entry(session, admin, minutes)) for minutes in (0, 9, 5))

    assert _ids(_read(admin_client)) == [newest, middle, oldest]
    page = _read(admin_client, limit=1, cursor=newest)
    assert (_ids(page), page["total"]) == ([middle], 3)


def test_entries_of_the_same_instant_never_repeat_between_pages(
    admin_client: TestClient, admin: User, session: Session
) -> None:
    stored = {str(_store_entry(session, admin)) for _ in range(6)}

    first = _read(admin_client, limit=2)
    second = _read(admin_client, limit=2, cursor=first["next_cursor"])
    third = _read(admin_client, limit=2, cursor=second["next_cursor"])

    assert {entry for page in (first, second, third) for entry in _ids(page)} == stored


def test_the_log_is_filtered_by_user_action_and_kind_of_record(
    admin_client: TestClient, admin: User, staff: User, session: Session
) -> None:
    by_admin = str(_store_entry(session, admin, 1))
    update = str(_store_entry(session, staff, 2, action=AuditAction.UPDATE.value))
    customer = str(_store_entry(session, staff, 3, entity_type="customer"))

    assert _ids(_read(admin_client, user_id=admin.id)) == [by_admin]
    assert _ids(_read(admin_client, action="update")) == [update]
    assert _ids(_read(admin_client, entity_type="customer")) == [customer]
    assert _ids(_read(admin_client, user_id=staff.id, entity_type="worker")) == [update]
    assert _read(admin_client, user_id=uuid4()) == {"items": [], "total": 0, "next_cursor": None, "names": {}}


@pytest.mark.parametrize(
    "query", [{"action": "erase"}, {"user_id": "1"}, {"order_id": "x"}, {"entity_type": ""}, {"limit": 101}]
)
def test_an_unknown_filter_value_is_refused(admin_client: TestClient, query: dict[str, object]) -> None:
    assert admin_client.get(AUDIT, params=query).status_code == 422
