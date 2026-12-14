"""Helpers for the integration tests: users stored directly and sessions opened over HTTP."""

from http.cookies import Morsel, SimpleCookie
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.users.domain.user import Role, User
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.shared.domain.clock import utc_now
from app.shared.infrastructure.security.passwords import get_password_hasher

PASSWORD = "correct-horse-1"
ADMIN_EMAIL = "admin1@example.com"
STAFF_EMAIL = "staff1@example.com"
USER_FIELDS = {"id", "name", "email", "role", "is_active", "created_at"}


def store_user(
    session: Session, email: str, role: Role = Role.STAFF, *, name: str = "Staff 1", is_active: bool = True
) -> User:
    user = User(
        id=uuid4(),
        name=name,
        email=email,
        password_hash=get_password_hasher().hash(PASSWORD),
        role=role,
        is_active=is_active,
        session_version=1,
        created_at=utc_now(),
    )
    SqlAlchemyUserRepository(session).add(user)
    session.commit()
    return user


def login(client: TestClient, email: str, password: str = PASSWORD) -> Response:
    response: Response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return response


def set_cookies(response: Response) -> dict[str, Morsel[str]]:
    """The cookies a response sets, by name, with their attributes."""
    cookies: dict[str, Morsel[str]] = {}
    for header in response.headers.get_list("set-cookie"):
        cookies.update(SimpleCookie(header))
    return cookies


def problem(status: int, title: str, detail: str) -> dict[str, object]:
    return {"type": "about:blank", "title": title, "status": status, "detail": detail}


def audit_rows(session: Session) -> list[AuditLogModel]:
    return list(session.scalars(select(AuditLogModel).order_by(AuditLogModel.created_at, AuditLogModel.id)))


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0
