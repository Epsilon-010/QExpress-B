from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pytest

from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.orders.application.tracking import TrackedOrderLookup
from app.modules.orders.application.use_cases import GenerateTrackingLink
from app.modules.orders.domain.order import OrderStatus, ServiceOrder, StatusChange
from app.modules.orders.domain.tracking import new_tracking_token
from app.modules.tracking.application.view_order import ViewTrackedOrder
from app.modules.tracking.domain.errors import TooManyLookupsError, TrackedOrderNotFoundError
from app.modules.tracking.domain.policy import LOOKUP_WINDOW, MAX_FAILED_LOOKUPS
from app.modules.vehicles.application.use_cases import VehicleLookup
from app.shared.domain.errors import DomainError
from tests.unit.modules.fakes import FakeUnitOfWork, audit_trail
from tests.unit.modules.orders.test_order_use_cases import World

IP = "203.0.113.1"
OTHER_IP = "203.0.113.2"


@dataclass
class InMemoryFailedLookups:
    rows: list[tuple[str, datetime]] = field(default_factory=list)
    locked: list[str] = field(default_factory=list)

    def lock(self, client_ip: str) -> None:
        self.locked.append(client_ip)

    def add(self, client_ip: str, at: datetime) -> None:
        self.rows.append((client_ip, at))

    def delete_older_than(self, moment: datetime) -> None:
        self.rows = [row for row in self.rows if row[1] >= moment]

    def count_since(self, client_ip: str, since: datetime) -> int:
        return sum(ip == client_ip and at >= since for ip, at in self.rows)


class Page:
    """The public page over an order that already has its link."""

    def __init__(self) -> None:
        self.world = World()
        self.failures = InMemoryFailedLookups()
        self.uow = FakeUnitOfWork()
        self.order = self.world.stored()
        self.token = self.new_link(self.order)

    def new_link(self, order: ServiceOrder) -> str:
        world = self.world
        audit = audit_trail(world.log, world.clock)
        GenerateTrackingLink(world.uow, world.orders, world.details, audit, world.clock)(world.advisor.id, order.id)
        link = world.orders.rows[order.id].tracking
        assert link is not None
        return link.token

    @property
    def view(self) -> ViewTrackedOrder:
        lookup = TrackedOrderLookup(
            self.world.orders, CustomerLookup(self.world.customers), VehicleLookup(self.world.vehicles)
        )
        return ViewTrackedOrder(self.uow, lookup, self.failures, self.world.clock)

    def refusal(self, token: str, client_ip: str = IP) -> tuple[type[DomainError], str]:
        with pytest.raises(DomainError) as caught:
            self.view(token, client_ip)
        return type(caught.value), str(caught.value)


NOT_FOUND = (TrackedOrderNotFoundError, "This link is not valid")
TOO_MANY = (TooManyLookupsError, "Too many attempts; try again later")


def test_the_link_shows_its_order() -> None:
    page = Page()

    order = page.view(page.token, IP)

    assert (order.folio_number, order.status, order.received_at) == (
        page.order.folio_number,
        OrderStatus.RECEIVED,
        page.order.received_at,
    )
    assert (order.vehicle.brand, order.vehicle.model, order.vehicle.plates) == ("Nissan", "Versa", "ABC7890")
    assert [(step.status, step.changed_at) for step in order.timeline] == [
        (OrderStatus.RECEIVED, page.order.received_at)
    ]
    assert (order.work, order.damage) == ([], [])
    assert (page.failures.rows, page.uow.commits) == ([], 0)


def test_the_timeline_leaves_out_the_notes_of_the_staff() -> None:
    page = Page()
    page.world.orders.add_status_change(
        StatusChange(
            id=page.order.id,
            order_id=page.order.id,
            from_status=OrderStatus.RECEIVED,
            to_status=OrderStatus.DIAGNOSING,
            changed_by=page.world.advisor.id,
            changed_at=page.world.clock(),
            note="Owes money",
        )
    )

    order = page.view(page.token, IP)

    assert [step.status for step in order.timeline] == [OrderStatus.RECEIVED, OrderStatus.DIAGNOSING]
    assert "Owes money" not in repr(order)
    assert page.world.advisor.name not in repr(order)


def test_a_replaced_an_unknown_and_a_malformed_token_get_the_same_answer_and_are_counted() -> None:
    page = Page()
    old = page.token
    page.new_link(page.order)

    answers = [page.refusal(token) for token in (old, new_tracking_token(), "abc", "\x00", "")]

    assert answers == [NOT_FOUND] * 5
    assert page.failures.rows == [(IP, page.world.clock())] * 5
    assert page.uow.commits == 5
    assert set(page.failures.locked) == {IP}


def test_after_the_last_allowed_failure_that_address_waits_even_with_a_good_link() -> None:
    page = Page()

    answers = [page.refusal("wrong") for _ in range(MAX_FAILED_LOOKUPS)]

    assert answers == [NOT_FOUND] * MAX_FAILED_LOOKUPS
    assert page.refusal("wrong") == TOO_MANY
    assert page.refusal(page.token) == TOO_MANY
    assert len(page.failures.rows) == MAX_FAILED_LOOKUPS
    assert page.view(page.token, OTHER_IP).folio_number == page.order.folio_number


def test_the_wait_ends_with_the_window_and_old_failures_are_forgotten() -> None:
    page = Page()
    for _ in range(MAX_FAILED_LOOKUPS):
        page.refusal("wrong")
    page.world.clock.advance(LOOKUP_WINDOW)
    assert page.refusal(page.token) == TOO_MANY

    page.world.clock.advance(timedelta(microseconds=1))

    assert page.view(page.token, IP).folio_number == page.order.folio_number
    page.refusal("wrong", OTHER_IP)
    assert page.failures.rows == [(OTHER_IP, page.world.clock())]


def test_opening_a_good_link_many_times_never_blocks_it() -> None:
    page = Page()

    for _ in range(MAX_FAILED_LOOKUPS + 5):
        page.view(page.token, IP)

    assert page.failures.rows == []
