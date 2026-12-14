"""Helpers for the integration tests: users stored directly and sessions opened over HTTP."""

from http.cookies import Morsel, SimpleCookie
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.customers.domain.customer import Customer
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.users.domain.user import Role, User
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.modules.vehicles.domain.vehicle import Vehicle
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from app.modules.workers.domain.worker import Worker
from app.modules.workers.infrastructure.repository import SqlAlchemyWorkerRepository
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


def stored_row[M](session: Session, model: type[M], row_id: UUID | str) -> M | None:
    """The row as it is in the database now, not as this session remembers it."""
    return session.get(model, UUID(str(row_id)), populate_existing=True)


def audit_summary(entry: AuditLogModel) -> tuple[UUID, str, str, UUID, UUID | None]:
    return (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id)


def store_worker(session: Session, name: str = "Worker 1", **fields: object) -> Worker:
    values: dict[str, object] = {"phone": None, "specialty": None, "is_active": True} | fields
    worker = Worker(id=uuid4(), name=name, created_at=utc_now(), **values)  # type: ignore[arg-type]  # known fields
    SqlAlchemyWorkerRepository(session).add(worker)
    session.commit()
    return worker


def store_customer(session: Session, name: str = "Customer 1", **fields: object) -> Customer:
    values: dict[str, object] = {"phone": "5551234567", "address": None, "postal_code": None, "rfc": None} | fields
    customer = Customer(id=uuid4(), name=name, created_at=utc_now(), **values)  # type: ignore[arg-type]  # known fields
    SqlAlchemyCustomerRepository(session).add(customer)
    session.commit()
    return customer


def store_vehicle(session: Session, customer_id: UUID, **fields: object) -> Vehicle:
    values: dict[str, object] = {
        "brand": "Nissan",
        "model": "Versa",
        "type": None,
        "color": None,
        "plates": None,
        "vin": None,
        "engine_number": None,
    } | fields
    vehicle = Vehicle(id=uuid4(), customer_id=customer_id, created_at=utc_now(), **values)  # type: ignore[arg-type]  # known fields
    SqlAlchemyVehicleRepository(session).add(vehicle)
    session.commit()
    return vehicle
