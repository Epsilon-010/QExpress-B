from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.users.domain.user import User
from app.modules.workers.infrastructure.models import WorkerModel
from tests.integration.modules.support import (
    audit_rows,
    audit_summary,
    count,
    problem,
    store_worker,
    stored_row,
)

WORKERS = "/api/v1/workers"
WORKER_FIELDS = {"id", "name", "phone", "specialty", "is_active", "created_at"}
NEW_WORKER = {"name": "Worker 1", "phone": "555 123 4567", "specialty": "Brakes"}
ROUTES = [
    ("GET", WORKERS, None),
    ("POST", WORKERS, NEW_WORKER),
    ("GET", f"{WORKERS}/{uuid4()}", None),
    ("PATCH", f"{WORKERS}/{uuid4()}", {"name": "Worker 9"}),
]
ROUTE_IDS = ["list", "create", "get", "update"]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=ROUTE_IDS)
def test_an_anonymous_caller_cannot_use_any_workers_route(
    client: TestClient, session: Session, method: str, path: str, body: dict[str, str] | None
) -> None:
    response = client.request(method, path, json=body)

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(401, "Unauthorized", "Not authenticated")
    assert count(session, WorkerModel) == 0


def test_staff_can_use_every_workers_route(staff_client: TestClient, staff: User, session: Session) -> None:
    created = staff_client.post(WORKERS, json=NEW_WORKER)
    worker_id = created.json()["id"]
    listed = staff_client.get(WORKERS)
    read = staff_client.get(f"{WORKERS}/{worker_id}")
    updated = staff_client.patch(f"{WORKERS}/{worker_id}", json={"is_active": False})

    assert (created.status_code, listed.status_code, read.status_code, updated.status_code) == (201, 200, 200, 200)
    assert listed.json()["items"] == [created.json()] == [read.json()]
    assert updated.json() == created.json() | {"is_active": False}
    assert [audit_summary(entry) for entry in audit_rows(session)] == [
        (staff.id, "create", "worker", UUID(worker_id), None),
        (staff.id, "update", "worker", UUID(worker_id), None),
    ]


def test_an_admin_creates_a_worker_with_a_backend_id_and_an_audit_entry(
    admin_client: TestClient, admin: User, session: Session
) -> None:
    response = admin_client.post(
        WORKERS, json={"name": "  Worker 1 ", "phone": " 555 123 4567 ", "specialty": " Brakes "}
    )

    body = response.json()
    assert response.status_code == 201
    assert set(body) == WORKER_FIELDS
    assert UUID(body["id"]).version == 4
    assert {key: body[key] for key in ("name", "phone", "specialty", "is_active")} == {
        "name": "Worker 1",
        "phone": "555 123 4567",
        "specialty": "Brakes",
        "is_active": True,
    }
    row = stored_row(session, WorkerModel, body["id"])
    assert row is not None
    assert (row.name, row.phone, row.specialty, row.is_active) == ("Worker 1", "555 123 4567", "Brakes", True)
    assert row.created_at.utcoffset() is not None
    [entry] = audit_rows(session)
    assert audit_summary(entry) == (admin.id, "create", "worker", row.id, None)
    assert entry.changes == {
        "name": {"before": None, "after": "Worker 1"},
        "phone": {"before": None, "after": "555 123 4567"},
        "specialty": {"before": None, "after": "Brakes"},
        "is_active": {"before": None, "after": True},
    }


def test_a_worker_needs_only_a_name_and_blank_optional_text_is_stored_as_null(
    admin_client: TestClient, session: Session
) -> None:
    minimal = admin_client.post(WORKERS, json={"name": "Worker 1"})
    blank = admin_client.post(WORKERS, json={"name": "Worker 2", "phone": "  ", "specialty": "", "is_active": False})
    null = admin_client.post(WORKERS, json={"name": "Worker 3", "phone": None, "specialty": None})

    assert (minimal.status_code, blank.status_code, null.status_code) == (201, 201, 201)
    for response in (minimal, blank, null):
        assert (response.json()["phone"], response.json()["specialty"]) == (None, None)
        row = stored_row(session, WorkerModel, response.json()["id"])
        assert row is not None
        assert (row.phone, row.specialty) == (None, None)
    assert (minimal.json()["is_active"], blank.json()["is_active"]) == (True, False)


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"name": "   "}, "name"),
        ({"name": "x" * 121}, "name"),
        ({"name": "bad\u0000name"}, "name"),
        ({"phone": "12345"}, "phone"),
        ({"phone": "555-CALL-9999"}, "phone"),
        ({"phone": "1" * 21}, "phone"),
        ({"specialty": "x" * 121}, "specialty"),
        ({"is_active": "yes"}, "is_active"),
        ({"id": str(uuid4())}, "id"),
        ({"email": "worker1@example.com"}, "email"),
    ],
)
def test_invalid_input_is_a_422_that_names_the_field_and_stores_nothing(
    admin_client: TestClient, session: Session, change: dict[str, object], field: str
) -> None:
    response = admin_client.post(WORKERS, json=NEW_WORKER | change)

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == f"Invalid fields: {field}"
    assert count(session, WorkerModel) == 0
    assert audit_rows(session) == []


def test_workers_are_listed_by_name_and_can_be_filtered_by_the_active_flag(
    admin_client: TestClient, session: Session
) -> None:
    second = store_worker(session, "Worker 2", is_active=False)
    first = store_worker(session, "worker 1")
    third = store_worker(session, "Worker 3", phone="5551234567")

    everyone = admin_client.get(WORKERS)
    active = admin_client.get(WORKERS, params={"active": "true"})
    inactive = admin_client.get(WORKERS, params={"active": "false"})

    assert everyone.status_code == 200
    assert [worker["id"] for worker in everyone.json()["items"]] == [str(first.id), str(second.id), str(third.id)]
    assert all(set(worker) == WORKER_FIELDS for worker in everyone.json()["items"])
    assert [worker["id"] for worker in active.json()["items"]] == [str(first.id), str(third.id)]
    assert [worker["id"] for worker in inactive.json()["items"]] == [str(second.id)]
    assert admin_client.get(f"{WORKERS}/{third.id}").json() == everyone.json()["items"][2]
    assert admin_client.get(WORKERS, params={"active": "maybe"}).status_code == 422


@pytest.mark.parametrize("method", ["GET", "PATCH"])
def test_an_unknown_worker_is_a_404(admin_client: TestClient, session: Session, method: str) -> None:
    response = admin_client.request(
        method, f"{WORKERS}/{uuid4()}", json={"name": "Nobody"} if method == "PATCH" else None
    )

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(404, "Not Found", "Worker not found")
    assert audit_rows(session) == []


def test_an_update_stores_only_the_sent_fields_and_audits_before_and_after(
    admin_client: TestClient, admin: User, session: Session
) -> None:
    worker = store_worker(session, phone="5551234567", specialty="Brakes")

    response = admin_client.patch(
        f"{WORKERS}/{worker.id}", json={"name": " Worker 9 ", "is_active": False, "phone": None}
    )

    assert response.status_code == 200
    assert set(response.json()) == WORKER_FIELDS
    row = stored_row(session, WorkerModel, worker.id)
    assert row is not None
    assert (row.name, row.phone, row.specialty, row.is_active) == ("Worker 9", "5551234567", "Brakes", False)
    assert (response.json()["name"], response.json()["phone"], response.json()["is_active"]) == (
        "Worker 9",
        "5551234567",
        False,
    )
    [entry] = audit_rows(session)
    assert audit_summary(entry) == (admin.id, "update", "worker", worker.id, None)
    assert entry.changes == {
        "name": {"before": "Worker 1", "after": "Worker 9"},
        "is_active": {"before": True, "after": False},
    }


def test_an_empty_string_clears_the_phone_and_the_specialty(admin_client: TestClient, session: Session) -> None:
    worker = store_worker(session, phone="5551234567", specialty="Brakes")

    response = admin_client.patch(f"{WORKERS}/{worker.id}", json={"phone": "", "specialty": "  "})

    assert response.status_code == 200
    assert (response.json()["phone"], response.json()["specialty"]) == (None, None)
    row = stored_row(session, WorkerModel, worker.id)
    assert row is not None
    assert (row.phone, row.specialty) == (None, None)
    [entry] = audit_rows(session)
    assert entry.changes == {
        "phone": {"before": "5551234567", "after": None},
        "specialty": {"before": "Brakes", "after": None},
    }


def test_an_update_that_changes_nothing_writes_no_audit_entry(admin_client: TestClient, session: Session) -> None:
    worker = store_worker(session, phone="5551234567")

    same = admin_client.patch(f"{WORKERS}/{worker.id}", json={"name": "Worker 1", "phone": " 5551234567 "})
    empty = admin_client.patch(f"{WORKERS}/{worker.id}", json={})

    assert (same.status_code, empty.status_code) == (200, 200)
    assert same.json() == empty.json()
    assert same.json()["name"] == "Worker 1"
    assert audit_rows(session) == []


def test_an_invalid_update_is_a_422_and_leaves_the_worker_as_it_was(admin_client: TestClient, session: Session) -> None:
    worker = store_worker(session, phone="5551234567")

    for change, field in [({"name": ""}, "name"), ({"phone": "abc"}, "phone"), ({"id": str(uuid4())}, "id")]:
        response = admin_client.patch(f"{WORKERS}/{worker.id}", json={"specialty": "Brakes"} | change)
        assert response.status_code == 422
        assert response.json()["detail"] == f"Invalid fields: {field}"

    row = stored_row(session, WorkerModel, worker.id)
    assert row is not None
    assert (row.name, row.phone, row.specialty) == ("Worker 1", "5551234567", None)
    assert audit_rows(session) == []


def test_a_worker_cannot_be_deleted(admin_client: TestClient, session: Session) -> None:
    worker = store_worker(session)

    response = admin_client.delete(f"{WORKERS}/{worker.id}")

    assert response.status_code == 405
    assert stored_row(session, WorkerModel, worker.id) is not None


def test_every_workers_route_documents_its_error_answers(app: FastAPI) -> None:
    document = app.openapi()
    expected = {
        ("get", WORKERS): {"200", "401", "403", "404"},
        ("post", WORKERS): {"201", "401", "403"},
        ("get", f"{WORKERS}/{{worker_id}}"): {"200", "401", "403", "404"},
        ("patch", f"{WORKERS}/{{worker_id}}"): {"200", "401", "403", "404"},
    }

    for (method, path), statuses in expected.items():
        assert set(document["paths"][path][method]["responses"]) == statuses | {"422", "4XX"}, (method, path)
    assert set(document["paths"][WORKERS]) == {"get", "post"}
    assert set(document["paths"][f"{WORKERS}/{{worker_id}}"]) == {"get", "patch"}
    assert document["components"]["schemas"]["WorkerCreate"]["additionalProperties"] is False
    assert document["components"]["schemas"]["WorkerUpdate"]["additionalProperties"] is False
    assert set(document["components"]["schemas"]["WorkerOut"]["properties"]) == WORKER_FIELDS
