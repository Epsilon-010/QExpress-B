from collections.abc import Collection
from typing import Protocol
from uuid import UUID

from app.modules.customers.domain.customer import Customer, CustomerSearch
from app.shared.domain.pagination import Page


class CustomerRepository(Protocol):
    def add(self, customer: Customer) -> None: ...

    def update(self, customer: Customer) -> None:
        """Save every field of an existing customer."""

    def get(self, customer_id: UUID) -> Customer | None: ...

    def get_for_update(self, customer_id: UUID) -> Customer | None:
        """Read the customer and lock its row until the transaction ends."""

    def get_many(self, customer_ids: Collection[UUID]) -> list[Customer]:
        """The customers that exist among those ids, in no particular order."""

    def ids_named(self, text: str) -> list[UUID]:
        """The customers whose name contains the text, ignoring case."""

    def search(self, criteria: CustomerSearch | None, limit: int, after: UUID | None) -> Page[Customer]:
        """One page of the matching customers ordered by name; `total` counts every match.

        The page starts after the row with the id `after`; without it, at the first one.
        """
