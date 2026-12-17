from collections.abc import Callable
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.auth.infrastructure.models import RefreshTokenModel
from app.modules.users.domain.user import Role, User
from app.modules.users.infrastructure.models import UserModel
from tests.integration.modules.support import (
    ADMIN_EMAIL,
    PASSWORD,
    STAFF_EMAIL,
    USER_FIELDS,
    audit_rows,
    count,
    login,
    problem,
    store_user,
)

USERS = "/api/v1/users"
NEW_USER = {"name": "Staff 2", "email": "staff2@example.com", "password": PASSWORD, "role": "staff"}
ROUTES = [
    ("GET", USERS, None),
    ("POST", USERS, NEW_USER),
    ("GET", f"{USERS}/{uuid4()}", None),
    ("PATCH", f"{USERS}/{uuid4()}", {"name": "Staff 3"}),
    ("DELETE", f"{USERS}/{uuid4()}", None),
]
ROUTE_IDS = ["list", "create", "get", "update", "delete"]


def _row(session: Session, user_id: UUID | str) -> UserModel | None:
    statement = select(UserModel).where(UserModel.id == UUID(str(user_id)))
    return session.scalars(statement.execution_options(populate_existing=True)).one_or_none()


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=ROUTE_IDS)
def test_an_anonymous_caller_cannot_use_any_users_route(
    client: TestClient, admin: User, method: str, path: str, body: dict[str, str] | None
) -> None:
    response = client.request(method, path, json=body)

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(401, "Unauthorized", "Not authenticated")


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=ROUTE_IDS)
def test_staff_cannot_use_any_users_route(
    staff_client: TestClient, session: Session, method: str, path: str, body: dict[str, str] | None
) -> None:
    response = staff_client.request(method, path, json=body)

    assert response.status_code == 403
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(403, "Forbidden", "You do not have permission to do this")
    assert count(session, UserModel) == 1
    assert audit_rows(session) == []


def test_staff_cannot_act_on_an_existing_user_either(staff_client: TestClient, admin: User, session: Session) -> None:
    assert staff_client.get(f"{USERS}/{admin.id}").status_code == 403
    assert staff_client.patch(f"{USERS}/{admin.id}", json={"name": "Changed"}).status_code == 403
    assert staff_client.delete(f"{USERS}/{admin.id}").status_code == 403

    row = _row(session, admin.id)
    assert row is not None
    assert row.name == "Admin 1"


def test_an_admin_creates_a_user_with_a_hashed_password_and_an_audit_entry(
    admin_client: TestClient, admin: User, session: Session, new_client: Callable[..., TestClient]
) -> None:
    response = admin_client.post(USERS, json=NEW_USER | {"name": "  Staff 2 ", "email": " Staff2@Example.COM "})

    body = response.json()
    assert response.status_code == 201
    assert set(body) == USER_FIELDS
    assert UUID(body["id"]).version == 4
    assert {key: body[key] for key in ("name", "email", "role", "is_active")} == {
        "name": "Staff 2",
        "email": "staff2@example.com",
        "role": "staff",
        "is_active": True,
    }
    row = _row(session, body["id"])
    assert row is not None
    assert (row.name, row.email, row.role, row.is_active, row.session_version) == (
        "Staff 2",
        "staff2@example.com",
        "staff",
        True,
        1,
    )
    assert row.password_hash.startswith("$argon2id$")
    [entry] = audit_rows(session)
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        admin.id,
        "create",
        "user",
        row.id,
        None,
    )
    assert entry.changes == {
        "name": {"before": None, "after": "Staff 2"},
        "email": {"before": None, "after": "staff2@example.com"},
        "role": {"before": None, "after": "staff"},
        "is_active": {"before": None, "after": True},
        "password": {"before": "***", "after": "***"},
    }
    for leak in (PASSWORD, row.password_hash):
        assert leak not in response.text
        assert leak not in str(entry.changes)
    assert login(new_client(), "staff2@example.com").status_code == 200


def test_a_duplicate_email_is_a_409_and_stores_nothing(admin_client: TestClient, session: Session) -> None:
    response = admin_client.post(USERS, json=NEW_USER | {"email": "ADMIN1@example.com"})

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == problem(409, "Conflict", "That email is already in use")
    assert count(session, UserModel) == 1
    assert audit_rows(session) == []
    assert admin_client.get(USERS).status_code == 200


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"password": "too-short"}, "password"),
        ({"email": "not-an-email"}, "email"),
        ({"name": "   "}, "name"),
        ({"role": "owner"}, "role"),
        ({"is_active": "yes"}, "is_active"),
        ({"session_version": 9}, "session_version"),
    ],
)
def test_invalid_input_is_a_422_that_names_the_field_and_stores_nothing(
    admin_client: TestClient, session: Session, change: dict[str, object], field: str
) -> None:
    response = admin_client.post(USERS, json=NEW_USER | change)

    assert response.status_code == 422
    assert response.json()["detail"] == f"Invalid fields: {field}"
    assert "too-short" not in response.text
    assert count(session, UserModel) == 1


def test_an_admin_lists_and_reads_users_without_secrets(admin_client: TestClient, admin: User, staff: User) -> None:
    listing = admin_client.get(USERS)
    one = admin_client.get(f"{USERS}/{staff.id}")

    assert listing.status_code == 200
    assert [user["email"] for user in listing.json()["items"]] == [ADMIN_EMAIL, STAFF_EMAIL]
    assert all(set(user) == USER_FIELDS for user in listing.json()["items"])
    assert one.status_code == 200
    assert one.json() == listing.json()["items"][1]
    assert one.json()["id"] == str(staff.id)
    assert "argon2" not in listing.text


@pytest.mark.parametrize("method", ["GET", "PATCH", "DELETE"])
def test_an_unknown_user_is_a_404(admin_client: TestClient, method: str) -> None:
    response = admin_client.request(
        method, f"{USERS}/{uuid4()}", json={"name": "Nobody"} if method == "PATCH" else None
    )

    assert response.status_code == 404
    assert response.json() == problem(404, "Not Found", "User not found")


def test_an_update_stores_the_change_and_audits_before_and_after(
    admin_client: TestClient, admin: User, staff: User, session: Session
) -> None:
    response = admin_client.patch(f"{USERS}/{staff.id}", json={"name": "Staff 9", "email": "STAFF9@example.com"})

    assert response.status_code == 200
    assert set(response.json()) == USER_FIELDS
    assert (response.json()["name"], response.json()["email"]) == ("Staff 9", "staff9@example.com")
    row = _row(session, staff.id)
    assert row is not None
    assert (row.name, row.email, row.session_version) == ("Staff 9", "staff9@example.com", 1)
    [entry] = audit_rows(session)
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (admin.id, "update", "user", staff.id)
    assert entry.changes == {
        "name": {"before": "Staff 1", "after": "Staff 9"},
        "email": {"before": STAFF_EMAIL, "after": "staff9@example.com"},
    }


def test_an_update_that_changes_nothing_writes_no_audit_entry(
    admin_client: TestClient, staff: User, session: Session
) -> None:
    response = admin_client.patch(f"{USERS}/{staff.id}", json={"name": "Staff 1", "role": "staff"})

    assert response.status_code == 200
    assert response.json()["name"] == "Staff 1"
    assert audit_rows(session) == []


def test_an_update_to_an_email_in_use_is_a_409(admin_client: TestClient, staff: User, session: Session) -> None:
    response = admin_client.patch(f"{USERS}/{staff.id}", json={"email": ADMIN_EMAIL, "name": "Changed"})

    assert response.status_code == 409
    assert response.json() == problem(409, "Conflict", "That email is already in use")
    row = _row(session, staff.id)
    assert row is not None
    assert (row.name, row.email) == ("Staff 1", STAFF_EMAIL)
    assert audit_rows(session) == []


def test_a_new_password_replaces_the_old_one_and_is_audited_masked(
    admin_client: TestClient, staff: User, session: Session, new_client: Callable[..., TestClient]
) -> None:
    response = admin_client.patch(f"{USERS}/{staff.id}", json={"password": "another-password-2"})

    assert response.status_code == 200
    assert "another-password-2" not in response.text
    row = _row(session, staff.id)
    assert row is not None
    assert row.session_version == 2
    [entry] = audit_rows(session)
    assert entry.changes == {"password": {"before": "***", "after": "***"}}
    assert login(new_client(), STAFF_EMAIL, PASSWORD).status_code == 401
    assert login(new_client(), STAFF_EMAIL, "another-password-2").status_code == 200


@pytest.mark.parametrize(
    "change", [{"is_active": False}, {"role": "admin"}, {"password": "another-password-2"}], ids=str
)
def test_deactivating_or_changing_role_or_password_closes_the_sessions_of_that_user(
    admin_client: TestClient, staff_client: TestClient, staff: User, change: dict[str, object]
) -> None:
    assert staff_client.get("/api/v1/auth/me").status_code == 200

    assert admin_client.patch(f"{USERS}/{staff.id}", json=change).status_code == 200

    me = staff_client.get("/api/v1/auth/me")
    assert me.status_code == 401
    assert me.json() == problem(401, "Unauthorized", "Not authenticated")
    refreshed = staff_client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 401
    assert refreshed.json() == problem(401, "Unauthorized", "Session expired")


@pytest.mark.parametrize("change", [{"is_active": False}, {"role": "staff"}], ids=["deactivate", "demote"])
def test_the_last_active_admin_cannot_be_deactivated_or_demoted(
    admin_client: TestClient, admin: User, session: Session, change: dict[str, object]
) -> None:
    store_user(session, "admin2@example.com", Role.ADMIN, name="Admin 2", is_active=False)

    response = admin_client.patch(f"{USERS}/{admin.id}", json=change)

    assert response.status_code == 409
    assert response.json() == problem(409, "Conflict", "There must be at least one active admin")
    row = _row(session, admin.id)
    assert row is not None
    assert (row.role, row.is_active, row.session_version) == ("admin", True, 1)
    assert audit_rows(session) == []
    assert admin_client.get("/api/v1/auth/me").status_code == 200


def test_an_admin_can_be_demoted_while_another_active_admin_remains(
    admin_client: TestClient, admin: User, session: Session
) -> None:
    second = store_user(session, "admin2@example.com", Role.ADMIN, name="Admin 2")

    response = admin_client.patch(f"{USERS}/{second.id}", json={"role": "staff"})

    assert response.status_code == 200
    assert response.json()["role"] == "staff"


def test_the_last_active_admin_cannot_be_deleted(admin_client: TestClient, admin: User, session: Session) -> None:
    response = admin_client.delete(f"{USERS}/{admin.id}")

    assert response.status_code == 409
    assert response.json() == problem(409, "Conflict", "There must be at least one active admin")
    assert _row(session, admin.id) is not None


def test_a_user_without_activity_is_deleted_with_its_sessions_and_the_deletion_is_audited(
    admin_client: TestClient, staff_client: TestClient, admin: User, staff: User, session: Session
) -> None:
    assert count(session, RefreshTokenModel) == 2

    response = admin_client.delete(f"{USERS}/{staff.id}")

    assert response.status_code == 204
    assert response.content == b""
    assert _row(session, staff.id) is None
    assert count(session, RefreshTokenModel) == 1
    [entry] = audit_rows(session)
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (admin.id, "delete", "user", staff.id)
    assert entry.changes["email"] == {"before": STAFF_EMAIL, "after": None}
    assert entry.changes["password"] == {"before": "***", "after": "***"}
    assert staff_client.get("/api/v1/auth/me").status_code == 401


def test_a_user_with_recorded_activity_cannot_be_deleted(
    admin_client: TestClient, app: FastAPI, admin: User, session: Session, new_client: Callable[..., TestClient]
) -> None:
    created = admin_client.post(USERS, json=NEW_USER | {"email": "admin2@example.com", "role": "admin"})
    second = new_client()
    assert login(second, "admin2@example.com").status_code == 200
    assert second.post(USERS, json=NEW_USER).status_code == 201

    response = admin_client.delete(f"{USERS}/{created.json()['id']}")

    assert response.status_code == 409
    assert response.json() == problem(409, "Conflict", "This user has recorded activity; deactivate it instead")
    assert _row(session, created.json()["id"]) is not None
    assert len(audit_rows(session)) == 2


def test_every_users_route_documents_its_error_answers(app: FastAPI) -> None:
    paths = app.openapi()["paths"]
    expected = {
        ("get", USERS): {"200", "401", "403", "404"},
        ("post", USERS): {"201", "401", "403", "409"},
        ("get", f"{USERS}/{{user_id}}"): {"200", "401", "403", "404"},
        ("patch", f"{USERS}/{{user_id}}"): {"200", "401", "403", "404", "409"},
        ("delete", f"{USERS}/{{user_id}}"): {"204", "401", "403", "404", "409"},
    }

    for (method, path), statuses in expected.items():
        assert set(paths[path][method]["responses"]) == statuses | {"422", "4XX"}, (method, path)
    create_schema = app.openapi()["components"]["schemas"]["UserCreate"]
    assert create_schema["additionalProperties"] is False
    assert app.openapi()["components"]["schemas"]["UserUpdate"]["additionalProperties"] is False
    assert set(app.openapi()["components"]["schemas"]["UserOut"]["properties"]) == USER_FIELDS
