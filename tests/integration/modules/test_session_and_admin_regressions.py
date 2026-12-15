"""Regressions found by independent verification: self-delete, login limit races and admin lock order."""

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from app.main import create_app
from app.modules.auth.infrastructure.models import LoginAttemptModel
from app.modules.users.domain.user import Role, User
from app.modules.users.infrastructure.models import UserModel
from app.shared.infrastructure.config import Settings
from app.shared.infrastructure.database import get_session
from tests.conftest import BASE_URL
from tests.integration.modules.support import audit_rows, count, login, store_user

USERS = "/api/v1/users"
LOGIN = "/api/v1/auth/login"


def test_an_admin_cannot_delete_its_own_account(admin_client: TestClient, admin: User, session: Session) -> None:
    """Two active admins, so the last-admin rule does not apply; the first tries to delete itself."""
    store_user(session, "admin2@example.com", Role.ADMIN, name="Admin 2")

    response = admin_client.delete(f"{USERS}/{admin.id}")

    assert response.status_code == 409, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == "You cannot delete your own account"
    session.rollback()
    assert list(session.scalars(select(UserModel.email).order_by(UserModel.email))) == [
        "admin1@example.com",
        "admin2@example.com",
    ]
    assert audit_rows(session) == []


@pytest.fixture
def concurrent_app(settings: Settings, engine: Engine, clean_database: None) -> FastAPI:
    """The app with one database session per request, as in production, so requests really overlap."""

    def per_request_session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app = create_app(settings)
    app.dependency_overrides[get_session] = per_request_session
    return app


def test_parallel_wrong_passwords_do_not_exceed_the_client_limit(
    concurrent_app: FastAPI, engine: Engine, settings: Settings
) -> None:
    with Session(engine, expire_on_commit=False) as session:
        user = store_user(session, "staff1@example.com")
    attempts = 30
    barrier = Barrier(attempts)

    def wrong_password(_: int) -> int:
        with TestClient(concurrent_app, base_url=BASE_URL, client=("10.0.0.7", 50000)) as client:
            barrier.wait()
            response = client.post(LOGIN, json={"email": user.email, "password": "wrong-password-1"})
            return int(response.status_code)

    with ThreadPoolExecutor(attempts) as pool:
        codes = list(pool.map(wrong_password, range(attempts)))

    limit = settings.login_max_failures_per_client
    assert codes.count(401) <= limit, codes
    assert codes.count(429) == attempts - codes.count(401)
    with Session(engine) as session:
        client_rows = session.scalar(
            select(func.count()).select_from(LoginAttemptModel).where(LoginAttemptModel.key.like("client:%"))
        )
    assert (client_rows or 0) <= limit


def test_the_login_limit_does_not_trust_a_client_supplied_forwarded_header(
    new_client: Callable[..., TestClient], staff: User, session: Session
) -> None:
    """In process there is no proxy middleware, so this passes; the real-server reproduction is in the report."""
    client = new_client("10.0.0.8")
    codes = [
        client.post(
            LOGIN,
            json={"email": staff.email, "password": "wrong-password-1"},
            headers={"X-Forwarded-For": f"203.0.113.{index}"},
        ).status_code
        for index in range(6)
    ]

    assert codes == [401, 401, 401, 401, 401, 429]
    assert login(client, staff.email).status_code == 429
    # Five failures, each counted for the client, the account and the address.
    assert count(session, LoginAttemptModel) == 15


def test_two_admins_demoting_each_other_at_once_never_get_a_server_error(
    concurrent_app: FastAPI, engine: Engine
) -> None:
    with Session(engine, expire_on_commit=False) as session:
        first = store_user(session, "admin1@example.com", Role.ADMIN, name="Admin 1")
        second = store_user(session, "admin2@example.com", Role.ADMIN, name="Admin 2")

    for _ in range(8):
        barrier = Barrier(2)

        def demote_the_other(pair: tuple[User, User], barrier: Barrier = barrier) -> int:
            actor, target = pair
            with TestClient(concurrent_app, base_url=BASE_URL) as client:
                if login(client, actor.email).status_code != 200:
                    return 401  # the other request already demoted this admin in an earlier round
                barrier.wait(timeout=10)
                return int(client.patch(f"{USERS}/{target.id}", json={"role": "staff"}).status_code)

        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(demote_the_other, [(first, second), (second, first)]))

        assert set(codes) <= {200, 409}, codes
        with Session(engine) as session:
            active_admins = session.scalar(
                select(func.count())
                .select_from(UserModel)
                .where(UserModel.role == Role.ADMIN.value, UserModel.is_active)
            )
            assert (active_admins or 0) >= 1
            session.execute(update(UserModel).values(role=Role.ADMIN.value))
            session.commit()
