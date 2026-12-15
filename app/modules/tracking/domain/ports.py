from datetime import datetime
from typing import Protocol

from app.modules.orders.domain.tracked_order import TrackedOrder


class OrderTracker(Protocol):
    """What the tracking module needs from the orders module."""

    def find(self, token: str) -> TrackedOrder | None:
        """The order whose current link has that token, with only what its holder may see."""


class FailedLookupRepository(Protocol):
    def lock(self, client_ip: str) -> None:
        """Make the lookups of one address wait for each other until the transaction ends.

        Counting and recording a failure must be one step, or parallel lookups all pass the count.
        """

    def add(self, client_ip: str, at: datetime) -> None: ...

    def delete_older_than(self, moment: datetime) -> None:
        """Forget failures that fell out of the window, so the table does not grow forever."""

    def count_since(self, client_ip: str, since: datetime) -> int: ...
