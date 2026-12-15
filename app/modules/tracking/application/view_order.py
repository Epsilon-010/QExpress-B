"""The one use case of the public page: open a private link."""

from app.modules.orders.domain.tracked_order import TrackedOrder
from app.modules.tracking.domain.errors import TooManyLookupsError, TrackedOrderNotFoundError
from app.modules.tracking.domain.policy import LOOKUP_WINDOW, MAX_FAILED_LOOKUPS
from app.modules.tracking.domain.ports import FailedLookupRepository, OrderTracker
from app.shared.application.unit_of_work import UnitOfWork
from app.shared.domain.clock import Clock


class ViewTrackedOrder:
    def __init__(self, uow: UnitOfWork, orders: OrderTracker, failures: FailedLookupRepository, clock: Clock) -> None:
        self._uow = uow
        self._orders = orders
        self._failures = failures
        self._clock = clock

    def __call__(self, token: str, client_ip: str) -> TrackedOrder:
        now = self._clock()
        since = now - LOOKUP_WINDOW
        with self._uow:
            self._failures.lock(client_ip)
            if self._failures.count_since(client_ip, since) >= MAX_FAILED_LOOKUPS:
                raise TooManyLookupsError
            order = self._orders.find(token)
            if order is None:
                self._failures.delete_older_than(since)
                self._failures.add(client_ip, now)
                self._uow.commit()
                raise TrackedOrderNotFoundError
        return order
