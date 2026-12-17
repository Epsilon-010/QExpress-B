from collections.abc import Collection, Mapping, Sequence
from typing import Protocol
from uuid import UUID

from app.modules.customers.domain.customer import Customer
from app.modules.orders.domain.damage import DamageMark
from app.modules.orders.domain.inventory import InventoryConcept, InventoryItem
from app.modules.orders.domain.notification import OrderNotification
from app.modules.orders.domain.order import OrderQuery, ServiceOrder, StatusChange
from app.modules.orders.domain.payment import Payment
from app.modules.orders.domain.work import WorkItem
from app.modules.users.domain.user import User
from app.modules.vehicles.domain.vehicle import Vehicle
from app.modules.workers.domain.worker import Worker
from app.shared.domain.pagination import Page


class OrderRepository(Protocol):
    def next_folio_number(self) -> int:
        """The folio of the order being created: one more than the highest one.

        Whoever asks holds the folio until its transaction ends, so two orders created at the same
        time get consecutive numbers instead of the same one.
        """

    def add(self, order: ServiceOrder) -> None:
        """Insert the order.

        Raises `FolioAlreadyTakenError` when another order has its folio and `ReceptionRequestReusedError`
        when another one has its request id.
        """

    def find_by_request(self, request_id: UUID) -> ServiceOrder | None:
        """The order that request created.

        Whoever asks holds the request until its transaction ends, so of two equal requests sent at the
        same time the second one finds the order of the first.
        """

    def update(self, order: ServiceOrder) -> None:
        """Save the reception fields of an existing order."""

    def update_status(self, order: ServiceOrder) -> None:
        """Save the status of an existing order, the date it was delivered and what it keeps once closed."""

    def save_tracking_link(self, order: ServiceOrder) -> None:
        """Save the link of an existing order in place of the one it had."""

    def find_by_tracking_token(self, token: str) -> ServiceOrder | None:
        """The order whose current link has that token."""

    def get(self, order_id: UUID) -> ServiceOrder | None: ...

    def get_for_update(self, order_id: UUID) -> ServiceOrder | None:
        """Read the order and lock its row until the transaction ends."""

    def has_open_order(self, vehicle_id: UUID) -> bool:
        """Whether the vehicle has an order that is neither delivered nor cancelled."""

    def search(self, query: OrderQuery, limit: int, after: UUID | None) -> Page[ServiceOrder]:
        """One page of the matching orders, the most recently received first; `total` counts every match.

        The page starts after the row with the id `after`; without it, at the first one.
        """

    def folio_numbers(self, order_ids: Collection[UUID]) -> Mapping[UUID, int]:
        """The folio of the orders that exist among those ids."""

    def add_status_change(self, change: StatusChange) -> None: ...

    def redate_reception_step(self, order: ServiceOrder) -> None:
        """Date the first step of the timeline of an existing order with its reception."""

    def status_history(self, order_id: UUID) -> list[StatusChange]:
        """The timeline of the order, oldest first."""

    def inventory(self, order_id: UUID) -> list[InventoryItem]:
        """The inventory of the order, in the order of the catalog."""

    def replace_inventory(self, order_id: UUID, items: Sequence[InventoryItem]) -> None:
        """Make `items` the whole inventory of the order."""

    def damage_marks(self, order_id: UUID) -> list[DamageMark]:
        """The marks of the order on the damage diagram, oldest first."""

    def count_damage_marks(self, order_id: UUID) -> int: ...

    def get_damage_mark(self, order_id: UUID, mark_id: UUID) -> DamageMark | None:
        """The mark, only when it belongs to that order."""

    def add_damage_mark(self, mark: DamageMark) -> None: ...

    def update_damage_mark(self, mark: DamageMark) -> None:
        """Save the kind of damage and the note of an existing mark; its place on the diagram stays."""

    def remove_damage_mark(self, mark_id: UUID) -> None: ...

    def work_items(self, order_id: UUID) -> list[WorkItem]:
        """The requested work of the order, by position."""

    def count_work_items(self, order_id: UUID) -> int:
        """How many work items the order has, cancelled ones included."""

    def get_work_item(self, order_id: UUID, item_id: UUID) -> WorkItem | None:
        """The work item, only when it belongs to that order."""

    def add_work_item(self, item: WorkItem) -> None: ...

    def update_work_item(self, item: WorkItem) -> None:
        """Save what can change in an existing work item; its order and its position stay."""

    def notifications(self, order_id: UUID) -> list[OrderNotification]:
        """The notices given to the customer of the order, cancelled ones included, oldest first."""

    def count_notifications(self, order_id: UUID) -> int:
        """How many notices the order has, cancelled ones included."""

    def get_notification(self, order_id: UUID, notification_id: UUID) -> OrderNotification | None:
        """The notice, only when it belongs to that order."""

    def add_notification(self, notification: OrderNotification) -> None: ...

    def update_notification(self, notification: OrderNotification) -> None:
        """Save the cancellation of an existing notice; nothing else of it changes."""

    def payments(self, order_id: UUID) -> list[Payment]:
        """The payments of the order, cancelled ones included, oldest first."""

    def count_payments(self, order_id: UUID) -> int:
        """How many payments the order has, cancelled ones included."""

    def get_payment(self, order_id: UUID, payment_id: UUID) -> Payment | None:
        """The payment, only when it belongs to that order."""

    def find_payment_by_request(self, request_id: UUID) -> Payment | None:
        """The payment that request made, whatever its order."""

    def add_payment(self, payment: Payment) -> None:
        """Insert the payment. Raises `PaymentRequestReusedError` when another one has its request id."""

    def update_payment(self, payment: Payment) -> None:
        """Save the cancellation of an existing payment; nothing else of it changes."""


class InventoryCatalog(Protocol):
    def list_active(self) -> list[InventoryConcept]:
        """The concepts in use, by section and position."""

    def names(self, concept_ids: Collection[UUID]) -> Mapping[UUID, str]:
        """The names of the concepts that exist among those ids, in use or not."""


class CustomerDirectory(Protocol):
    """What the orders module needs from the customers module."""

    def ensure_exists(self, customer_id: UUID) -> None:
        """Raise the customers module's not-found error when there is no such customer."""

    def find_many(self, customer_ids: Collection[UUID]) -> list[Customer]: ...

    def ids_named(self, text: str) -> list[UUID]: ...


class VehicleDirectory(Protocol):
    """What the orders module needs from the vehicles module."""

    def find_for_update(self, vehicle_id: UUID) -> Vehicle | None:
        """The vehicle, locked until the transaction ends."""

    def find_many(self, vehicle_ids: Collection[UUID]) -> list[Vehicle]: ...

    def ids_with_plates(self, text: str) -> list[UUID]: ...


class UserDirectory(Protocol):
    """What the orders module needs from the users module: the name of whoever acted on an order."""

    def find_by_id(self, user_id: UUID) -> User | None: ...


class WorkerDirectory(Protocol):
    """What the orders module needs from the workers module: who can do a work item and their names."""

    def assignable(self, worker_id: UUID) -> Worker:
        """The worker; raise the workers module's errors when there is none or it is inactive."""

    def find_many(self, worker_ids: Collection[UUID]) -> list[Worker]: ...
