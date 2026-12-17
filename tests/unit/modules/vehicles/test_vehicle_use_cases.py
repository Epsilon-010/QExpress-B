from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.customers.domain.customer import Customer
from app.modules.customers.domain.errors import CustomerNotFoundError
from app.modules.vehicles.application.use_cases import (
    CreateVehicle,
    CreateVehicleCommand,
    GetVehicle,
    ListVehicles,
    UpdateVehicle,
    UpdateVehicleCommand,
    VehicleLookup,
)
from app.modules.vehicles.domain.errors import (
    OwnerOfReceivedVehicleError,
    VehicleNotFoundError,
    VinAlreadyRegisteredError,
)
from app.modules.vehicles.domain.vehicle import Vehicle
from app.shared.domain.errors import InvalidValueError
from tests.unit.modules.fakes import (
    FakeUnitOfWork,
    FixedClock,
    InMemoryAuditLog,
    InMemoryCustomers,
    InMemoryVehicles,
    audit_trail,
)

ACTOR = uuid4()
VIN = "3N1CN7AD5KL812345"


@dataclass
class FakeOpenOrders:
    """The vehicles that are in the workshop, as the orders module would tell."""

    received: set[UUID] = field(default_factory=set)

    def has_open_order(self, vehicle_id: UUID) -> bool:
        return vehicle_id in self.received


@dataclass
class World:
    uow: FakeUnitOfWork = field(default_factory=FakeUnitOfWork)
    vehicles: InMemoryVehicles = field(default_factory=InMemoryVehicles)
    customers: InMemoryCustomers = field(default_factory=InMemoryCustomers)
    orders: FakeOpenOrders = field(default_factory=FakeOpenOrders)
    log: InMemoryAuditLog = field(default_factory=InMemoryAuditLog)
    clock: FixedClock = field(default_factory=FixedClock)

    def customer(self, name: str = "Customer 1") -> Customer:
        customer = Customer(
            id=uuid4(),
            name=name,
            phone="5551234567",
            address=None,
            postal_code=None,
            rfc=None,
            created_at=datetime(2026, 12, 14, tzinfo=UTC),
        )
        self.customers.add(customer)
        return customer

    def create(self, customer_id: UUID, **overrides: object) -> Vehicle:
        values: dict[str, object] = {"customer_id": customer_id, "brand": "Nissan", "model": "Versa"} | overrides
        command = CreateVehicleCommand(**values)  # type: ignore[arg-type]  # test helper forwards known fields
        return CreateVehicle(self.uow, self.vehicles, self.customers, audit_trail(self.log, self.clock), self.clock)(
            ACTOR, command
        )

    def update(self, vehicle_id: UUID, **changes: object) -> Vehicle:
        command = UpdateVehicleCommand(**changes)  # type: ignore[arg-type]  # test helper forwards known fields
        audit = audit_trail(self.log, self.clock)
        return UpdateVehicle(self.uow, self.vehicles, self.customers, self.orders, audit)(ACTOR, vehicle_id, command)

    def stored(self, customer_id: UUID, **overrides: object) -> Vehicle:
        """A vehicle that already exists, with a clean audit log and commit count."""
        vehicle = self.create(customer_id, **overrides)
        self.log.entries.clear()
        self.uow.commits = 0
        return vehicle


def test_creating_a_vehicle_normalizes_it_and_audits_in_one_commit() -> None:
    world = World()
    customer = world.customer()

    vehicle = world.create(
        customer.id,
        brand=" Nissan ",
        model=" Versa ",
        type=" sedan ",
        color=" red ",
        plates=" abc-12 34 ",
        vin=f" {VIN.lower()} ",
        engine_number=" HR16-123456 ",
    )

    assert world.vehicles.rows[vehicle.id] == vehicle
    assert vehicle.id.version == 4
    assert vehicle.customer_id == customer.id
    assert (vehicle.brand, vehicle.model, vehicle.type, vehicle.color) == ("Nissan", "Versa", "sedan", "red")
    assert (vehicle.plates, vehicle.vin, vehicle.engine_number) == ("ABC1234", VIN, "HR16-123456")
    assert vehicle.created_at == world.clock.now
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (
        ACTOR,
        AuditAction.CREATE,
        "vehicle",
        vehicle.id,
    )
    assert entry.changes == {
        "customer_id": {"before": None, "after": str(customer.id)},
        "brand": {"before": None, "after": "Nissan"},
        "model": {"before": None, "after": "Versa"},
        "type": {"before": None, "after": "sedan"},
        "color": {"before": None, "after": "red"},
        "plates": {"before": None, "after": "ABC1234"},
        "vin": {"before": None, "after": VIN},
        "engine_number": {"before": None, "after": "HR16-123456"},
    }


def test_a_vehicle_is_created_without_the_optional_fields_when_they_are_missing_or_blank() -> None:
    world = World()
    customer = world.customer()

    missing = world.create(customer.id)
    blank = world.create(customer.id, type="", color=" ", plates="", vin="  ", engine_number="")

    for vehicle in (missing, blank):
        assert (vehicle.type, vehicle.color, vehicle.plates, vehicle.vin, vehicle.engine_number) == (
            None,
            None,
            None,
            None,
            None,
        )
    assert len(world.vehicles.rows) == 2


def test_a_vehicle_cannot_be_created_for_an_unknown_customer() -> None:
    world = World()

    with pytest.raises(CustomerNotFoundError, match="Customer not found"):
        world.create(uuid4())

    assert world.vehicles.rows == {}
    assert world.log.entries == []
    assert world.uow.commits == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"brand": " "},
        {"model": ""},
        {"type": "x" * 61},
        {"color": "x" * 41},
        {"plates": "A" * 16},
        {"vin": "ABC"},
        {"engine_number": "x" * 41},
    ],
    ids=["brand", "model", "type", "color", "plates", "vin", "engine_number"],
)
def test_an_invalid_vehicle_is_not_created(overrides: dict[str, object]) -> None:
    world = World()
    customer = world.customer()

    with pytest.raises(InvalidValueError):
        world.create(customer.id, **overrides)

    assert world.vehicles.rows == {}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_a_second_vehicle_with_the_same_vin_is_not_created() -> None:
    world = World()
    customer = world.customer()
    world.stored(customer.id, vin=VIN)

    with pytest.raises(VinAlreadyRegisteredError, match="That serial number is already registered"):
        world.create(customer.id, vin=VIN.lower())

    assert len(world.vehicles.rows) == 1
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_updating_a_vehicle_locks_it_changes_only_the_given_fields_and_audits_before_and_after() -> None:
    world = World()
    customer = world.customer()
    vehicle = world.stored(customer.id, color="red", plates="ABC1234")

    changed = world.update(vehicle.id, model=" Sentra ", plates="xyz-99", vin=VIN.lower())

    assert world.vehicles.locked == [vehicle.id]
    assert world.vehicles.rows[vehicle.id] == changed
    assert (changed.brand, changed.model, changed.color, changed.plates, changed.vin) == (
        "Nissan",
        "Sentra",
        "red",
        "XYZ99",
        VIN,
    )
    assert (changed.id, changed.customer_id, changed.created_at) == (vehicle.id, customer.id, vehicle.created_at)
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (
        ACTOR,
        AuditAction.UPDATE,
        "vehicle",
        vehicle.id,
    )
    assert entry.changes == {
        "model": {"before": "Versa", "after": "Sentra"},
        "plates": {"before": "ABC1234", "after": "XYZ99"},
        "vin": {"before": None, "after": VIN},
    }


def test_a_vehicle_moves_to_another_existing_customer_but_not_to_an_unknown_one() -> None:
    world = World()
    first, second = world.customer(), world.customer("Customer 2")
    vehicle = world.stored(first.id)

    moved = world.update(vehicle.id, customer_id=second.id)
    with pytest.raises(CustomerNotFoundError, match="Customer not found"):
        world.update(vehicle.id, customer_id=uuid4(), brand="Other")

    assert moved.customer_id == second.id
    assert world.vehicles.rows[vehicle.id] == moved
    [entry] = world.log.entries
    assert entry.changes == {"customer_id": {"before": str(first.id), "after": str(second.id)}}
    assert world.uow.commits == 1


def test_a_vehicle_in_the_workshop_keeps_its_owner_and_can_still_be_corrected() -> None:
    world = World()
    first, second = world.customer(), world.customer("Customer 2")
    vehicle = world.stored(first.id)
    world.orders.received.add(vehicle.id)

    with pytest.raises(OwnerOfReceivedVehicleError, match="The owner of a vehicle with an open order cannot change"):
        world.update(vehicle.id, customer_id=second.id, brand="Other")
    assert world.vehicles.rows[vehicle.id] == vehicle
    assert (world.log.entries, world.uow.commits) == ([], 0)

    assert world.update(vehicle.id, customer_id=first.id, color="blue").color == "blue"


def test_an_empty_string_clears_an_optional_field_of_a_vehicle() -> None:
    world = World()
    customer = world.customer()
    vehicle = world.stored(
        customer.id, type="sedan", color="red", plates="ABC1234", vin=VIN, engine_number="HR16-123456"
    )

    changed = world.update(vehicle.id, type="", color=" ", plates="", vin="", engine_number="")

    assert (changed.type, changed.color, changed.plates, changed.vin, changed.engine_number) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert world.vehicles.rows[vehicle.id] == changed


def test_a_vehicle_cannot_take_the_vin_of_another_one() -> None:
    world = World()
    customer = world.customer()
    world.stored(customer.id, vin=VIN)
    other = world.stored(customer.id, model="Sentra")

    with pytest.raises(VinAlreadyRegisteredError, match="That serial number is already registered"):
        world.update(other.id, vin=VIN, color="blue")

    assert world.vehicles.rows[other.id] == other
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_update_that_changes_nothing_writes_no_audit_entry_and_commits_nothing() -> None:
    world = World()
    customer = world.customer()
    vehicle = world.stored(customer.id, plates="ABC1234", vin=VIN)

    same = world.update(vehicle.id, customer_id=customer.id, brand="Nissan", plates="abc 1234", vin=VIN.lower())
    empty = world.update(vehicle.id)

    assert same == empty == vehicle
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_invalid_change_leaves_the_vehicle_as_it_was() -> None:
    world = World()
    customer = world.customer()
    vehicle = world.stored(customer.id)

    for changes in [{"brand": ""}, {"model": " "}, {"plates": "A_1"}, {"vin": "AB"}, {"color": "bad\x00"}]:
        with pytest.raises(InvalidValueError):
            world.update(vehicle.id, **changes)

    assert world.vehicles.rows[vehicle.id] == vehicle
    assert world.log.entries == []


def test_an_unknown_vehicle_cannot_be_read_or_updated() -> None:
    world = World()

    with pytest.raises(VehicleNotFoundError, match="Vehicle not found"):
        GetVehicle(world.vehicles)(uuid4())
    with pytest.raises(VehicleNotFoundError, match="Vehicle not found"):
        world.update(uuid4(), brand="Other")

    assert world.log.entries == []
    assert world.uow.commits == 0


def test_vehicles_are_listed_in_pages_by_customer_and_search_with_the_total_of_all_matches() -> None:
    world = World()
    first, second = world.customer(), world.customer("Customer 2")
    versa = world.create(first.id, plates="ABC1234")
    sentra = world.create(first.id, model="Sentra", vin=VIN)
    ranger = world.create(second.id, brand="Ford", model="Ranger")
    listing = ListVehicles(world.vehicles)

    everything = listing(customer_id=None, q=None, limit=25, after=None)
    of_first = listing(customer_id=first.id, q=None, limit=1, after=sentra.id)
    by_text = listing(customer_id=None, q="nissan", limit=1, after=None)
    by_plates = listing(customer_id=None, q="abc-1234", limit=25, after=None)
    other_customer = listing(customer_id=second.id, q="nissan", limit=25, after=None)

    assert GetVehicle(world.vehicles)(ranger.id) == ranger
    assert (everything.items, everything.total) == ([ranger, sentra, versa], 3)
    assert (of_first.items, of_first.total) == ([versa], 2)
    assert (by_text.items, by_text.total) == ([sentra], 2)
    assert (by_plates.items, by_plates.total) == ([versa], 1)
    assert (other_customer.items, other_customer.total) == ([], 0)


def test_other_modules_read_vehicles_and_find_them_by_plates() -> None:
    world = World()
    customer = world.customer()
    versa = world.create(customer.id, plates="ABC1234", vin=VIN)
    sentra = world.create(customer.id, model="Sentra", plates="XYZ99")
    bare = world.create(customer.id, model="March")
    lookup = VehicleLookup(world.vehicles)

    assert lookup.find_for_update(versa.id) == versa
    assert lookup.find_for_update(uuid4()) is None
    assert world.vehicles.locked[-2] == versa.id
    assert {vehicle.id for vehicle in lookup.find_many([versa.id, bare.id, uuid4()])} == {versa.id, bare.id}
    assert lookup.find_many([]) == []
    assert lookup.ids_with_plates(" abc-12 ") == [versa.id]
    assert lookup.ids_with_plates("xyz 99") == [sentra.id]
    assert lookup.ids_with_plates("nothing") == []
    assert lookup.ids_with_plates(" - ") == []
    # Only the plates count: neither the brand nor the serial number.
    assert lookup.ids_with_plates("nissan") == []
    assert lookup.ids_with_plates("KL812") == []
