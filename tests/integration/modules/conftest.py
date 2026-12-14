from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.users.domain.user import Role, User
from tests.integration.modules.support import ADMIN_EMAIL, STAFF_EMAIL, login, store_user


@pytest.fixture
def admin(session: Session) -> User:
    return store_user(session, ADMIN_EMAIL, Role.ADMIN, name="Admin 1")


@pytest.fixture
def staff(session: Session) -> User:
    return store_user(session, STAFF_EMAIL, Role.STAFF, name="Staff 1")


@pytest.fixture
def admin_client(client: TestClient, admin: User) -> TestClient:
    assert login(client, admin.email).status_code == 200
    return client


@pytest.fixture
def staff_client(new_client: Callable[..., TestClient], staff: User) -> TestClient:
    client = new_client()
    assert login(client, staff.email).status_code == 200
    return client
