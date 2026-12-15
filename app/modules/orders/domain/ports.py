from collections.abc import Collection, Sequence
from typing import Protocol
from uuid import UUID

from app.modules.customers.domain.customer import Customer
from app.modules.orders.domain.damage import DamageMark
from app.modules.orders.domain.inventory import InventoryConcept, InventoryItem
from app.modules.orders.domain.order import OrderQuery, ServiceOrder, StatusChange
from app.modules.users.domain.user import User
from app.modules.vehicles.domain.vehicle import Vehicle
from app.shared.domain.pagination import Page


class OrderRepository(Protocol):
    def next_folio_number(self) -> int:
        """The folio of the order being created: one more than the highest one.

        Whoever asks holds the folio until its transaction ends, so two orders created at the same
        time get consecutive numbers instead of the same one.
        """

    def add(self, order: ServiceOrder) -> None:
        """Insert the order. Raises `FolioAlreadyTakenError` when another order has its folio."""

    def update(self, order: ServiceOrder) -> None:
        """Save the reception fields of an existing order."""

    def get(self, order_id: UUID) -> ServiceOrder | None: ...

    def get_for_update(self, order_id: UUID) -> ServiceOrder | None:
        """Read the order and lock its row until the transaction ends."""

    def search(self, query: OrderQuery, limit: int, offset: int) -> Page[ServiceOrder]:
        """One page of the matching orders, the most recently received first; `total` counts every match."""

    def add_status_change(self, change: StatusChange) -> None: ...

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


class InventoryCatalog(Protocol):
    def list_active(self) -> list[InventoryConcept]:
        """The concepts in use, by section, subsection and position."""


class CustomerDirectory(Protocol):
    """What the orders module needs from the customers module."""

    def ensure_exists(self, customer_id: UUID) -> None:
        """Raise the customers module's not-found error when there is no such customer."""

    def find_many(self, customer_ids: Collection[UUID]) -> list[Customer]: ...

    def ids_named(self, text: str) -> list[UUID]: ...


class VehicleDirectory(Protocol):
    """What the orders module needs from the vehicles module."""

    def find(self, vehicle_id: UUID) -> Vehicle | None: ...

    def find_many(self, vehicle_ids: Collection[UUID]) -> list[Vehicle]: ...

    def ids_with_plates(self, text: str) -> list[UUID]: ...


class UserDirectory(Protocol):
    """What the orders module needs from the users module: who the advisor is."""

    def find_by_id(self, user_id: UUID) -> User | None: ...
