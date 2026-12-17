"""In-memory doubles for the ports, shared by the unit tests."""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditEntry, AuditQuery
from app.modules.auth.domain.session import AccessClaims, RefreshToken
from app.modules.customers.domain.customer import Customer, CustomerSearch
from app.modules.customers.domain.errors import CustomerNotFoundError
from app.modules.orders.domain.damage import DamageMark
from app.modules.orders.domain.errors import FolioAlreadyTakenError
from app.modules.orders.domain.inventory import InventoryConcept, InventoryItem
from app.modules.orders.domain.notification import OrderNotification
from app.modules.orders.domain.order import CLOSED_STATUSES, OrderQuery, ServiceOrder, StatusChange
from app.modules.orders.domain.payment import Payment
from app.modules.orders.domain.work import WorkItem
from app.modules.users.domain.errors import EmailAlreadyInUseError
from app.modules.users.domain.user import Role, User
from app.modules.vehicles.domain.errors import VinAlreadyRegisteredError
from app.modules.vehicles.domain.vehicle import Vehicle, VehicleSearch
from app.modules.workers.domain.worker import Worker
from app.shared.domain.pagination import Page


class _Row(Protocol):
    @property
    def id(self) -> UUID: ...


def page_of[T: _Row](found: list[T], limit: int, after: UUID | None) -> Page[T]:
    """The page that follows the row `after`, which every in-memory listing answers with."""
    ids = [row.id for row in found]
    start = 0 if after is None else ids.index(after) + 1
    items = found[start : start + limit]
    return Page(items, len(found), items[-1].id if start + limit < len(found) else None)


class FixedClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class FakeUnitOfWork:
    def __init__(self) -> None:
        self.commits = 0

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, tb: TracebackType | None) -> None:
        return None

    def commit(self) -> None:
        self.commits += 1


class InMemoryUsers:
    def __init__(self) -> None:
        self.rows: dict[UUID, User] = {}

    def _ensure_email_is_free(self, user: User) -> None:
        if any(other.email == user.email and other.id != user.id for other in self.rows.values()):
            raise EmailAlreadyInUseError

    def add(self, user: User) -> None:
        self._ensure_email_is_free(user)
        self.rows[user.id] = user

    def update(self, user: User) -> None:
        self._ensure_email_is_free(user)
        self.rows[user.id] = user

    def get(self, user_id: UUID) -> User | None:
        return self.rows.get(user_id)

    def get_for_update(self, user_id: UUID) -> User | None:
        return self.rows.get(user_id)

    def get_by_email(self, email: str) -> User | None:
        return next((user for user in self.rows.values() if user.email == email), None)

    def get_many(self, user_ids: Collection[UUID]) -> list[User]:
        return [user for user in self.rows.values() if user.id in user_ids]

    def search(self, limit: int, after: UUID | None) -> Page[User]:
        return page_of(list(self.rows.values()), limit, after)

    def delete(self, user_id: UUID) -> None:
        del self.rows[user_id]

    serialized = 0

    def serialize_changes(self) -> None:
        self.serialized += 1

    def count_other_active_admins(self, user_id: UUID) -> int:
        return sum(
            1 for user in self.rows.values() if user.id != user_id and user.is_active and user.role is Role.ADMIN
        )


class FakeHasher:
    """Readable stand-in for Argon2: every hash is different, like a salted one."""

    def __init__(self) -> None:
        self._count = 0
        self.verified: list[str | None] = []

    def hash(self, password: str) -> str:
        self._count += 1
        return f"hashed:{self._count}:{password}"

    def verify(self, password_hash: str | None, password: str) -> bool:
        self.verified.append(password_hash)
        return password_hash is not None and password_hash.split(":", 2)[2] == password


class InMemoryAuditLog:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)

    def has_activity(self, user_id: UUID) -> bool:
        return any(entry.user_id == user_id for entry in self.entries)

    def search(self, query: AuditQuery, limit: int, after: UUID | None) -> Page[AuditEntry]:
        wanted = {name: value for name, value in vars(query).items() if value is not None}
        found = [
            entry
            for entry in reversed(self.entries)
            if all(getattr(entry, name) == value for name, value in wanted.items())
        ]
        return page_of(found, limit, after)


def audit_trail(log: InMemoryAuditLog, clock: FixedClock | None = None) -> AuditTrail:
    return AuditTrail(log, log, clock or FixedClock())


class InMemoryRefreshTokens:
    def __init__(self) -> None:
        self.rows: dict[UUID, RefreshToken] = {}

    def add(self, token: RefreshToken) -> None:
        self.rows[token.id] = token

    def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        return next((token for token in self.rows.values() if token.token_hash == token_hash), None)

    def mark_rotated(self, token_id: UUID, at: datetime) -> None:
        self.rows[token_id] = replace(self.rows[token_id], rotated_at=at)

    def revoke_family(self, family_id: UUID, at: datetime) -> None:
        for token in self.rows.values():
            if token.family_id == family_id and token.revoked_at is None:
                self.rows[token.id] = replace(token, revoked_at=at)

    def is_family_open(self, family_id: UUID) -> bool:
        return any(token.family_id == family_id and token.revoked_at is None for token in self.rows.values())

    def delete_expired(self, now: datetime) -> None:
        self.rows = {key: token for key, token in self.rows.items() if token.expires_at > now}


class InMemoryLoginAttempts:
    def __init__(self) -> None:
        self.rows: list[tuple[str, datetime]] = []

    def add(self, key: str, at: datetime) -> None:
        self.rows.append((key, at))

    def lock(self, keys: Iterable[str]) -> None:
        self.locked = [*getattr(self, "locked", []), sorted(keys)]

    def delete_older_than(self, moment: datetime) -> None:
        self.rows = [(key, at) for key, at in self.rows if at >= moment]

    def count_since(self, key: str, since: datetime) -> int:
        return sum(1 for row_key, at in self.rows if row_key == key and at >= since)


class FakeCodec:
    def __init__(self) -> None:
        self.issued: dict[str, tuple[AccessClaims, datetime]] = {}

    def encode(self, claims: AccessClaims, expires_at: datetime) -> str:
        token = f"access-{len(self.issued) + 1}"
        self.issued[token] = (claims, expires_at)
        return token

    def decode(self, token: str) -> AccessClaims | None:
        issued = self.issued.get(token)
        return issued[0] if issued else None


class InMemoryWorkers:
    def __init__(self) -> None:
        self.rows: dict[UUID, Worker] = {}
        self.locked: list[UUID] = []

    def add(self, worker: Worker) -> None:
        self.rows[worker.id] = worker

    def update(self, worker: Worker) -> None:
        self.rows[worker.id] = worker

    def get(self, worker_id: UUID) -> Worker | None:
        return self.rows.get(worker_id)

    def get_for_update(self, worker_id: UUID) -> Worker | None:
        self.locked.append(worker_id)
        return self.rows.get(worker_id)

    def get_many(self, worker_ids: Collection[UUID]) -> list[Worker]:
        return [self.rows[worker_id] for worker_id in set(worker_ids) if worker_id in self.rows]

    def search(self, active: bool | None, limit: int, after: UUID | None) -> Page[Worker]:
        workers = [worker for worker in self.rows.values() if active is None or worker.is_active is active]
        workers.sort(key=lambda worker: worker.name.lower())
        return page_of(workers, limit, after)


class InMemoryCustomers:
    def __init__(self) -> None:
        self.rows: dict[UUID, Customer] = {}
        self.locked: list[UUID] = []

    def add(self, customer: Customer) -> None:
        self.rows[customer.id] = customer

    def update(self, customer: Customer) -> None:
        self.rows[customer.id] = customer

    def get(self, customer_id: UUID) -> Customer | None:
        return self.rows.get(customer_id)

    def get_for_update(self, customer_id: UUID) -> Customer | None:
        self.locked.append(customer_id)
        return self.rows.get(customer_id)

    def search(self, criteria: CustomerSearch | None, limit: int, after: UUID | None) -> Page[Customer]:
        found = [customer for customer in self.rows.values() if criteria is None or criteria.matches(customer)]
        found.sort(key=lambda customer: customer.name.lower())
        return page_of(found, limit, after)

    def get_many(self, customer_ids: Collection[UUID]) -> list[Customer]:
        return [customer for customer in self.rows.values() if customer.id in customer_ids]

    def ids_named(self, text: str) -> list[UUID]:
        return [customer.id for customer in self.rows.values() if text.lower() in customer.name.lower()]

    def ensure_exists(self, customer_id: UUID) -> None:
        """Stands in for the customers module when the vehicles use cases ask about a customer."""
        if customer_id not in self.rows:
            raise CustomerNotFoundError


class InMemoryVehicles:
    def __init__(self) -> None:
        self.rows: dict[UUID, Vehicle] = {}
        self.locked: list[UUID] = []

    def _ensure_vin_is_free(self, vehicle: Vehicle) -> None:
        if vehicle.vin is not None and any(
            other.vin == vehicle.vin and other.id != vehicle.id for other in self.rows.values()
        ):
            raise VinAlreadyRegisteredError

    def add(self, vehicle: Vehicle) -> None:
        self._ensure_vin_is_free(vehicle)
        self.rows[vehicle.id] = vehicle

    def update(self, vehicle: Vehicle) -> None:
        self._ensure_vin_is_free(vehicle)
        self.rows[vehicle.id] = vehicle

    def get(self, vehicle_id: UUID) -> Vehicle | None:
        return self.rows.get(vehicle_id)

    def get_for_update(self, vehicle_id: UUID) -> Vehicle | None:
        self.locked.append(vehicle_id)
        return self.rows.get(vehicle_id)

    def get_many(self, vehicle_ids: Collection[UUID]) -> list[Vehicle]:
        return [vehicle for vehicle in self.rows.values() if vehicle.id in vehicle_ids]

    def ids_with_plates(self, code: str) -> list[UUID]:
        return [vehicle.id for vehicle in self.rows.values() if code in (vehicle.plates or "")]

    def search(
        self, customer_id: UUID | None, criteria: VehicleSearch | None, limit: int, after: UUID | None
    ) -> Page[Vehicle]:
        found = [
            vehicle
            for vehicle in self.rows.values()
            if (customer_id is None or vehicle.customer_id == customer_id)
            and (criteria is None or criteria.matches(vehicle))
        ]
        found.sort(key=lambda vehicle: (vehicle.brand.lower(), vehicle.model.lower()))
        return page_of(found, limit, after)


class InMemoryOrders:
    def __init__(self) -> None:
        self.rows: dict[UUID, ServiceOrder] = {}
        self.history: list[StatusChange] = []
        self.inventories: dict[UUID, list[InventoryItem]] = {}
        self.marks: dict[UUID, DamageMark] = {}
        self.work: dict[UUID, WorkItem] = {}
        self.notices: dict[UUID, OrderNotification] = {}
        self.paid: dict[UUID, Payment] = {}
        self.locked: list[UUID] = []
        self.folio_requests = 0

    def next_folio_number(self) -> int:
        self.folio_requests += 1
        return max((order.folio_number for order in self.rows.values()), default=0) + 1

    def add(self, order: ServiceOrder) -> None:
        if any(other.folio_number == order.folio_number for other in self.rows.values()):
            raise FolioAlreadyTakenError
        self.rows[order.id] = order

    def find_by_request(self, request_id: UUID) -> ServiceOrder | None:
        return next((order for order in self.rows.values() if order.request and order.request.id == request_id), None)

    def update(self, order: ServiceOrder) -> None:
        self.rows[order.id] = order

    def update_status(self, order: ServiceOrder) -> None:
        self.rows[order.id] = replace(
            self.rows[order.id],
            status=order.status,
            delivered_at=order.delivered_at,
            closed_with=order.closed_with,
        )

    def save_tracking_link(self, order: ServiceOrder) -> None:
        self.rows[order.id] = replace(self.rows[order.id], tracking=order.tracking)

    def find_by_tracking_token(self, token: str) -> ServiceOrder | None:
        return next((order for order in self.rows.values() if order.tracking and order.tracking.token == token), None)

    def get(self, order_id: UUID) -> ServiceOrder | None:
        return self.rows.get(order_id)

    def get_for_update(self, order_id: UUID) -> ServiceOrder | None:
        self.locked.append(order_id)
        return self.rows.get(order_id)

    def has_open_order(self, vehicle_id: UUID) -> bool:
        return any(
            order.vehicle_id == vehicle_id and order.status not in CLOSED_STATUSES for order in self.rows.values()
        )

    def search(self, query: OrderQuery, limit: int, after: UUID | None) -> Page[ServiceOrder]:
        found = [order for order in self.rows.values() if query.accepts(order)]
        found.sort(key=lambda order: (order.received_at, order.folio_number), reverse=True)
        return page_of(found, limit, after)

    def folio_numbers(self, order_ids: Collection[UUID]) -> Mapping[UUID, int]:
        return {order.id: order.folio_number for order in self.rows.values() if order.id in order_ids}

    def add_status_change(self, change: StatusChange) -> None:
        self.history.append(change)

    def redate_reception_step(self, order: ServiceOrder) -> None:
        self.history = [
            replace(change, changed_at=order.received_at)
            if change.order_id == order.id and change.from_status is None
            else change
            for change in self.history
        ]

    def status_history(self, order_id: UUID) -> list[StatusChange]:
        return [change for change in self.history if change.order_id == order_id]

    def inventory(self, order_id: UUID) -> list[InventoryItem]:
        return list(self.inventories.get(order_id, []))

    def replace_inventory(self, order_id: UUID, items: Sequence[InventoryItem]) -> None:
        self.inventories[order_id] = list(items)

    def damage_marks(self, order_id: UUID) -> list[DamageMark]:
        marks = [mark for mark in self.marks.values() if mark.order_id == order_id]
        return sorted(marks, key=lambda mark: (mark.created_at, mark.id))

    def count_damage_marks(self, order_id: UUID) -> int:
        return len(self.damage_marks(order_id))

    def get_damage_mark(self, order_id: UUID, mark_id: UUID) -> DamageMark | None:
        mark = self.marks.get(mark_id)
        return mark if mark is not None and mark.order_id == order_id else None

    def add_damage_mark(self, mark: DamageMark) -> None:
        self.marks[mark.id] = mark

    def update_damage_mark(self, mark: DamageMark) -> None:
        self.marks[mark.id] = mark

    def remove_damage_mark(self, mark_id: UUID) -> None:
        del self.marks[mark_id]

    def work_items(self, order_id: UUID) -> list[WorkItem]:
        items = [item for item in self.work.values() if item.order_id == order_id]
        return sorted(items, key=lambda item: item.position)

    def count_work_items(self, order_id: UUID) -> int:
        return len(self.work_items(order_id))

    def get_work_item(self, order_id: UUID, item_id: UUID) -> WorkItem | None:
        item = self.work.get(item_id)
        return item if item is not None and item.order_id == order_id else None

    def add_work_item(self, item: WorkItem) -> None:
        self.work[item.id] = item

    def update_work_item(self, item: WorkItem) -> None:
        self.work[item.id] = item

    def notifications(self, order_id: UUID) -> list[OrderNotification]:
        notices = [notice for notice in self.notices.values() if notice.order_id == order_id]
        return sorted(notices, key=lambda notice: (notice.notified_at, notice.created_at))

    def count_notifications(self, order_id: UUID) -> int:
        return len(self.notifications(order_id))

    def get_notification(self, order_id: UUID, notification_id: UUID) -> OrderNotification | None:
        notice = self.notices.get(notification_id)
        return notice if notice is not None and notice.order_id == order_id else None

    def add_notification(self, notification: OrderNotification) -> None:
        self.notices[notification.id] = notification

    def update_notification(self, notification: OrderNotification) -> None:
        self.notices[notification.id] = notification

    def payments(self, order_id: UUID) -> list[Payment]:
        payments = [payment for payment in self.paid.values() if payment.order_id == order_id]
        return sorted(payments, key=lambda payment: (payment.paid_at, payment.created_at))

    def count_payments(self, order_id: UUID) -> int:
        return len(self.payments(order_id))

    def get_payment(self, order_id: UUID, payment_id: UUID) -> Payment | None:
        payment = self.paid.get(payment_id)
        return payment if payment is not None and payment.order_id == order_id else None

    def find_payment_by_request(self, request_id: UUID) -> Payment | None:
        return next((payment for payment in self.paid.values() if payment.request_id == request_id), None)

    def add_payment(self, payment: Payment) -> None:
        self.paid[payment.id] = payment

    def update_payment(self, payment: Payment) -> None:
        self.paid[payment.id] = payment


class InMemoryInventoryCatalog:
    def __init__(self, concepts: Iterable[InventoryConcept] = ()) -> None:
        self.concepts = list(concepts)

    def list_active(self) -> list[InventoryConcept]:
        return [concept for concept in self.concepts if concept.is_active]

    def names(self, concept_ids: Collection[UUID]) -> Mapping[UUID, str]:
        return {concept.id: concept.name for concept in self.concepts if concept.id in concept_ids}
