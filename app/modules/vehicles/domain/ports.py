from collections.abc import Collection
from typing import Protocol
from uuid import UUID

from app.modules.vehicles.domain.vehicle import Vehicle, VehicleSearch
from app.shared.domain.pagination import Page


class VehicleRepository(Protocol):
    def add(self, vehicle: Vehicle) -> None:
        """Insert the vehicle. Raises `VinAlreadyRegisteredError` when another one has its serial number."""

    def update(self, vehicle: Vehicle) -> None:
        """Save every field of an existing vehicle. Raises `VinAlreadyRegisteredError` like `add`."""

    def get(self, vehicle_id: UUID) -> Vehicle | None: ...

    def get_for_update(self, vehicle_id: UUID) -> Vehicle | None:
        """Read the vehicle and lock its row until the transaction ends."""

    def get_many(self, vehicle_ids: Collection[UUID]) -> list[Vehicle]:
        """The vehicles that exist among those ids, in no particular order."""

    def ids_with_plates(self, code: str) -> list[UUID]:
        """The vehicles whose plates contain the code, written the way plates are stored."""

    def search(
        self, customer_id: UUID | None, criteria: VehicleSearch | None, limit: int, after: UUID | None
    ) -> Page[Vehicle]:
        """One page of the matching vehicles ordered by brand and model; `total` counts every match.

        The page starts after the row with the id `after`; without it, at the first one.
        """


class CustomerDirectory(Protocol):
    """What the vehicles module needs from the customers module."""

    def ensure_exists(self, customer_id: UUID) -> None:
        """Raise the customers module's not-found error when there is no such customer."""


class OpenOrders(Protocol):
    """What the vehicles module needs from the orders module."""

    def has_open_order(self, vehicle_id: UUID) -> bool:
        """Whether the vehicle is in the workshop: it has an order neither delivered nor cancelled."""
