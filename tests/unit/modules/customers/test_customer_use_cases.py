from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.customers.application.use_cases import (
    CreateCustomer,
    CreateCustomerCommand,
    CustomerLookup,
    GetCustomer,
    ListCustomers,
    UpdateCustomer,
    UpdateCustomerCommand,
)
from app.modules.customers.domain.customer import Customer
from app.modules.customers.domain.errors import CustomerNotFoundError
from app.shared.domain.errors import InvalidValueError
from tests.unit.modules.fakes import FakeUnitOfWork, FixedClock, InMemoryAuditLog, InMemoryCustomers, audit_trail

ACTOR = uuid4()


@dataclass
class World:
    uow: FakeUnitOfWork = field(default_factory=FakeUnitOfWork)
    customers: InMemoryCustomers = field(default_factory=InMemoryCustomers)
    log: InMemoryAuditLog = field(default_factory=InMemoryAuditLog)
    clock: FixedClock = field(default_factory=FixedClock)

    def create(self, **overrides: object) -> Customer:
        values: dict[str, object] = {"name": "Customer 1", "phone": "5551234567"} | overrides
        command = CreateCustomerCommand(**values)  # type: ignore[arg-type]  # test helper forwards known fields
        return CreateCustomer(self.uow, self.customers, audit_trail(self.log, self.clock), self.clock)(ACTOR, command)

    def update(self, customer_id: UUID, **changes: object) -> Customer:
        command = UpdateCustomerCommand(**changes)  # type: ignore[arg-type]  # test helper forwards known fields
        return UpdateCustomer(self.uow, self.customers, audit_trail(self.log, self.clock))(ACTOR, customer_id, command)

    def stored(self, **overrides: object) -> Customer:
        """A customer that already exists, with a clean audit log and commit count."""
        customer = self.create(**overrides)
        self.log.entries.clear()
        self.uow.commits = 0
        return customer


def test_creating_a_customer_normalizes_it_and_audits_in_one_commit() -> None:
    world = World()

    customer = world.create(
        name="  Customer 1 ",
        phone=" (555) 123-4567 ",
        address=" 1 Main Street ",
        postal_code=" 01000 ",
        rfc=" xaxx010101000 ",
    )

    assert world.customers.rows[customer.id] == customer
    assert customer.id.version == 4
    assert (customer.name, customer.phone, customer.address, customer.postal_code, customer.rfc) == (
        "Customer 1",
        "(555) 123-4567",
        "1 Main Street",
        "01000",
        "XAXX010101000",
    )
    assert customer.created_at == world.clock.now
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (
        ACTOR,
        AuditAction.CREATE,
        "customer",
        customer.id,
    )
    assert entry.changes == {
        "name": {"before": None, "after": "Customer 1"},
        "phone": {"before": None, "after": "(555) 123-4567"},
        "address": {"before": None, "after": "1 Main Street"},
        "postal_code": {"before": None, "after": "01000"},
        "rfc": {"before": None, "after": "XAXX010101000"},
    }


def test_a_customer_is_created_without_the_optional_fields_when_they_are_missing_or_blank() -> None:
    world = World()

    missing = world.create()
    blank = world.create(address=" ", postal_code="", rfc="  ")

    assert (missing.address, missing.postal_code, missing.rfc) == (None, None, None)
    assert (blank.address, blank.postal_code, blank.rfc) == (None, None, None)


@pytest.mark.parametrize("phone", [None, "", "  "])
def test_a_customer_is_created_with_only_a_name(phone: str | None) -> None:
    world = World()

    customer = world.create(phone=phone)

    assert (customer.name, customer.phone, customer.rfc) == ("Customer 1", None, None)
    assert world.customers.rows[customer.id] == customer


def test_two_customers_may_share_name_and_phone() -> None:
    world = World()

    first = world.create()
    second = world.create()

    assert first.id != second.id
    assert len(world.customers.rows) == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": " "},
        {"phone": "12345"},
        {"address": "x" * 301},
        {"postal_code": "1234"},
        {"rfc": "SHORT"},
    ],
    ids=["name", "phone", "address", "postal_code", "rfc"],
)
def test_an_invalid_customer_is_not_created(overrides: dict[str, object]) -> None:
    world = World()

    with pytest.raises(InvalidValueError):
        world.create(**overrides)

    assert world.customers.rows == {}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_updating_a_customer_locks_it_changes_only_the_given_fields_and_audits_before_and_after() -> None:
    world = World()
    customer = world.stored(address="1 Main Street", rfc="XAXX010101000")

    changed = world.update(customer.id, name=" Customer 9 ", phone="555 999 0000", postal_code="01000")

    assert world.customers.locked == [customer.id]
    assert world.customers.rows[customer.id] == changed
    assert (changed.name, changed.phone, changed.address, changed.postal_code, changed.rfc) == (
        "Customer 9",
        "555 999 0000",
        "1 Main Street",
        "01000",
        "XAXX010101000",
    )
    assert (changed.id, changed.created_at) == (customer.id, customer.created_at)
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (
        ACTOR,
        AuditAction.UPDATE,
        "customer",
        customer.id,
    )
    assert entry.changes == {
        "name": {"before": "Customer 1", "after": "Customer 9"},
        "phone": {"before": "5551234567", "after": "555 999 0000"},
        "postal_code": {"before": None, "after": "01000"},
    }


def test_an_empty_string_clears_an_optional_field_of_a_customer() -> None:
    world = World()
    customer = world.stored(address="1 Main Street", postal_code="01000", rfc="XAXX010101000")

    changed = world.update(customer.id, phone=" ", address="", postal_code=" ", rfc="")

    assert (changed.phone, changed.address, changed.postal_code, changed.rfc) == (None, None, None, None)
    assert world.customers.rows[customer.id] == changed
    assert len(world.log.entries) == 1


def test_an_update_that_changes_nothing_writes_no_audit_entry_and_commits_nothing() -> None:
    world = World()
    customer = world.stored(rfc="XAXX010101000")

    same = world.update(customer.id, name="Customer 1", rfc="xaxx010101000")
    empty = world.update(customer.id)

    assert same == empty == customer
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_invalid_change_leaves_the_customer_as_it_was() -> None:
    world = World()
    customer = world.stored()

    for changes in [{"name": ""}, {"phone": "abc"}, {"postal_code": "123"}, {"rfc": "X"}, {"address": "bad\x00"}]:
        with pytest.raises(InvalidValueError):
            world.update(customer.id, **changes)

    assert world.customers.rows[customer.id] == customer
    assert world.log.entries == []


def test_an_unknown_customer_cannot_be_read_updated_or_referenced() -> None:
    world = World()

    with pytest.raises(CustomerNotFoundError, match="Customer not found"):
        GetCustomer(world.customers)(uuid4())
    with pytest.raises(CustomerNotFoundError, match="Customer not found"):
        world.update(uuid4(), name="Customer 9")
    with pytest.raises(CustomerNotFoundError, match="Customer not found"):
        CustomerLookup(world.customers).ensure_exists(uuid4())

    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_existing_customer_is_read_and_can_be_referenced() -> None:
    world = World()
    customer = world.create()

    CustomerLookup(world.customers).ensure_exists(customer.id)  # does not raise

    assert GetCustomer(world.customers)(customer.id) == customer


def test_customers_are_listed_by_name_in_pages_with_the_total_of_all_matches() -> None:
    world = World()
    third = world.create(name="Customer 3")
    first = world.create(name="customer 1")
    second = world.create(name="Customer 2", phone="555 000 1111")
    world.create(name="Other")
    listing = ListCustomers(world.customers)

    everything = listing(q=None, limit=25, after=None)
    page = listing(q="customer", limit=2, after=first.id)
    by_phone = listing(q="0001111", limit=25, after=None)
    nothing = listing(q="nobody", limit=25, after=None)

    assert (everything.total, len(everything.items)) == (4, 4)
    assert (page.items, page.total) == ([second, third], 3)
    assert listing(q="  ", limit=1, after=None).items == [first]
    assert (by_phone.items, by_phone.total) == ([second], 1)
    assert (nothing.items, nothing.total) == ([], 0)


def test_other_modules_read_several_customers_and_find_them_by_name() -> None:
    world = World()
    first = world.create(name="Customer 1", phone="555 000 1111", rfc="XAXX010101000")
    second = world.create(name="customer 2")
    other = world.create(name="Other")
    lookup = CustomerLookup(world.customers)

    assert {customer.id for customer in lookup.find_many([first.id, other.id, uuid4()])} == {first.id, other.id}
    assert lookup.find_many([]) == []
    assert set(lookup.ids_named(" CUSTOMER ")) == {first.id, second.id}
    assert lookup.ids_named("nobody") == []
    assert lookup.ids_named("  ") == []
    # Only the name counts: neither the phone nor the RFC of the first customer.
    assert lookup.ids_named("0001111") == []
    assert lookup.ids_named("XAXX") == []
