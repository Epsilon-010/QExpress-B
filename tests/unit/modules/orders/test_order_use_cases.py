from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.customers.domain.customer import Customer
from app.modules.customers.domain.errors import CustomerNotFoundError
from app.modules.orders.application.opening import OrderOpening
from app.modules.orders.application.use_cases import (
    CreateOrder,
    CreateOrderCommand,
    GetOrder,
    ListInventoryConcepts,
    ListOrders,
    OrderDetail,
    OrderDetails,
    ReplaceInventory,
    UpdateOrder,
    UpdateOrderCommand,
)
from app.modules.orders.domain.errors import (
    FolioAlreadyTakenError,
    OrderClosedError,
    OrderNotFoundError,
    PromisedBeforeReceptionError,
    UnknownInventoryConceptError,
    VehicleAlreadyReceivedError,
    VehicleOfAnotherCustomerError,
)
from app.modules.orders.domain.inventory import InventoryAnswer, InventoryConcept, Section, ValueType
from app.modules.orders.domain.order import CLOSED_STATUSES, FuelLevel, OrderStatus, ServiceOrder
from app.modules.orders.domain.parties import CustomerRecord, VehicleRecord
from app.modules.users.application.use_cases import UserLookup
from app.modules.users.domain.user import Role, User
from app.modules.vehicles.application.use_cases import VehicleLookup
from app.modules.vehicles.domain.errors import VehicleNotFoundError
from app.modules.vehicles.domain.vehicle import Vehicle
from app.modules.workers.application.use_cases import WorkerLookup
from app.modules.workers.domain.worker import Worker
from app.shared.domain.errors import InvalidValueError
from tests.unit.modules.fakes import (
    FakeUnitOfWork,
    FixedClock,
    InMemoryAuditLog,
    InMemoryCustomers,
    InMemoryInventoryCatalog,
    InMemoryOrders,
    InMemoryUsers,
    InMemoryVehicles,
    InMemoryWorkers,
    audit_trail,
)

CREATED = datetime(2026, 12, 1, tzinfo=UTC)


def _concept(name: str, value_type: ValueType = ValueType.YES_NO, *, is_active: bool = True) -> InventoryConcept:
    return InventoryConcept(
        id=uuid4(),
        section=Section.EXTERIOR,
        subsection=None,
        name=name,
        value_type=value_type,
        position=1,
        is_active=is_active,
    )


PUBLIC_URL = "https://example.com"


@dataclass
class World:
    uow: FakeUnitOfWork = field(default_factory=FakeUnitOfWork)
    orders: InMemoryOrders = field(default_factory=InMemoryOrders)
    customers: InMemoryCustomers = field(default_factory=InMemoryCustomers)
    vehicles: InMemoryVehicles = field(default_factory=InMemoryVehicles)
    users: InMemoryUsers = field(default_factory=InMemoryUsers)
    workers: InMemoryWorkers = field(default_factory=InMemoryWorkers)
    catalog: InMemoryInventoryCatalog = field(default_factory=InMemoryInventoryCatalog)
    log: InMemoryAuditLog = field(default_factory=InMemoryAuditLog)
    clock: FixedClock = field(default_factory=FixedClock)

    def __post_init__(self) -> None:
        self.advisor = self.user("Staff 1")
        self.customer = self.new_customer()
        self.vehicle = self.new_vehicle(self.customer.id, plates="ABC7890")

    def user(self, name: str) -> User:
        user = User(
            id=uuid4(),
            name=name,
            email=f"{name.lower().replace(' ', '')}@example.com",
            password_hash="hashed",
            role=Role.STAFF,
            is_active=True,
            session_version=1,
            created_at=CREATED,
        )
        self.users.add(user)
        return user

    def new_customer(self, name: str = "Customer 1") -> Customer:
        customer = Customer(
            id=uuid4(), name=name, phone="5551234567", address=None, postal_code=None, rfc=None, created_at=CREATED
        )
        self.customers.add(customer)
        return customer

    def new_vehicle(self, customer_id: UUID, *, plates: str | None = None) -> Vehicle:
        vehicle = Vehicle(
            id=uuid4(),
            customer_id=customer_id,
            brand="Nissan",
            model="Versa",
            type=None,
            color=None,
            plates=plates,
            vin=None,
            engine_number=None,
            created_at=CREATED,
        )
        self.vehicles.add(vehicle)
        return vehicle

    def new_worker(self, name: str = "Worker 1", *, is_active: bool = True) -> Worker:
        worker = Worker(id=uuid4(), name=name, phone=None, specialty=None, is_active=is_active, created_at=CREATED)
        self.workers.add(worker)
        return worker

    @property
    def details(self) -> OrderDetails:
        return OrderDetails(
            self.orders,
            CustomerLookup(self.customers),
            VehicleLookup(self.vehicles),
            UserLookup(self.users),
            WorkerLookup(self.workers),
            self.clock,
            public_url=PUBLIC_URL,
        )

    @property
    def opening(self) -> OrderOpening:
        return OrderOpening(
            self.orders,
            CustomerLookup(self.customers),
            VehicleLookup(self.vehicles),
            audit_trail(self.log, self.clock),
            self.clock,
        )

    def free_vehicle(self) -> Vehicle:
        """The vehicle of the customer, or one like it while that one has an open order."""
        if not self.orders.has_open_order(self.vehicle.id):
            return self.vehicle
        return self.new_vehicle(self.customer.id, plates=self.vehicle.plates)

    def create(self, **overrides: object) -> OrderDetail:
        values: dict[str, object] = {"customer_id": self.customer.id, "vehicle_id": self.free_vehicle().id} | overrides
        command = CreateOrderCommand(**values)  # type: ignore[arg-type]  # test helper forwards known fields
        return CreateOrder(self.uow, self.opening, self.details)(self.advisor.id, command)

    def update(self, order_id: UUID, actor_id: UUID | None = None, **changes: object) -> OrderDetail:
        command = UpdateOrderCommand(**changes)  # type: ignore[arg-type]  # test helper forwards known fields
        return UpdateOrder(self.uow, self.orders, self.details, audit_trail(self.log, self.clock))(
            actor_id or self.advisor.id, order_id, command
        )

    def replace_inventory(self, order_id: UUID, answers: list[InventoryAnswer]) -> OrderDetail:
        return ReplaceInventory(self.uow, self.orders, self.catalog, self.details, audit_trail(self.log, self.clock))(
            self.advisor.id, order_id, answers
        )

    def stored(self, **overrides: object) -> ServiceOrder:
        """An order that already exists, with a clean audit log and commit count."""
        order = self.create(**overrides).order
        self.log.entries.clear()
        self.uow.commits = 0
        return order

    def with_status(self, order: ServiceOrder, status: OrderStatus) -> ServiceOrder:
        changed = replace(order, status=status)
        self.orders.update(changed)
        return changed

    def list(self, **filters: object) -> tuple[list[int], int]:
        values: dict[str, object] = {
            "q": None,
            "status": None,
            "customer_id": None,
            "vehicle_id": None,
            "limit": 25,
            "offset": 0,
        } | filters
        page = ListOrders(self.orders, CustomerLookup(self.customers), VehicleLookup(self.vehicles))(**values)  # type: ignore[arg-type]
        return [summary.order.folio_number for summary in page.items], page.total


def test_receiving_a_vehicle_creates_the_order_its_timeline_and_its_audit_entry_in_one_commit() -> None:
    world = World()
    promised = world.clock.now + timedelta(days=2)

    detail = world.create(
        promised_at=promised.astimezone(timezone(timedelta(hours=-6))),
        odometer_km=85_000,
        fuel_level=" 1/2 ",
        tower=" 3 ",
        color_tag=" blue ",
        notify_phone=" 555 000 1111 ",
        notes=" noisy brakes ",
    )

    order = detail.order
    assert world.orders.rows[order.id] == order
    assert order.id.version == 4
    assert (order.folio_number, order.status) == (1, OrderStatus.RECEIVED)
    assert (order.customer_id, order.vehicle_id, order.advisor_id) == (
        world.customer.id,
        world.vehicle.id,
        world.advisor.id,
    )
    assert (order.received_at, order.promised_at, order.delivered_at) == (world.clock.now, promised, None)
    assert order.promised_at is not None
    assert order.promised_at.tzinfo is UTC
    assert (order.odometer_km, order.fuel_level, order.tower, order.color_tag) == (85_000, FuelLevel.HALF, "3", "blue")
    assert (order.notify_phone, order.notes, order.created_at) == ("555 000 1111", "noisy brakes", world.clock.now)
    assert world.uow.commits == 1

    [change] = world.orders.history
    assert change.id.version == 4
    assert (change.order_id, change.from_status, change.to_status) == (order.id, None, OrderStatus.RECEIVED)
    assert (change.changed_by, change.changed_at, change.note) == (world.advisor.id, order.received_at, None)

    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        world.advisor.id,
        AuditAction.CREATE,
        "service_order",
        order.id,
        order.id,
    )
    assert entry.changes == {
        name: {"before": None, "after": value} for name, value in order.audit_snapshot().items() if value is not None
    }
    assert entry.changes["folio_number"] == {"before": None, "after": 1}
    assert entry.changes["fuel_level"] == {"before": None, "after": "1/2"}

    assert detail.customer == CustomerRecord.of(world.customer)
    assert detail.vehicle == VehicleRecord.of(world.vehicle)
    assert detail.advisor_name == "Staff 1"
    assert detail.inventory == []
    assert [(step.change, step.changed_by_name) for step in detail.history] == [(change, "Staff 1")]


def test_an_order_is_created_with_only_the_customer_and_the_vehicle() -> None:
    world = World()

    missing = world.create().order
    blank = world.create(fuel_level="", tower=" ", color_tag="", notify_phone=" ", notes="").order

    for order in (missing, blank):
        assert (order.promised_at, order.odometer_km, order.fuel_level) == (None, None, None)
        assert (order.tower, order.color_tag, order.notify_phone, order.notes) == (None, None, None, None)
        assert order.received_at == world.clock.now


def test_the_reception_date_can_be_given_and_dates_the_first_step_of_the_timeline() -> None:
    world = World()
    yesterday = world.clock.now - timedelta(days=1)

    order = world.create(received_at=yesterday.astimezone(timezone(timedelta(hours=-6)))).order

    assert order.received_at == yesterday
    assert order.received_at.tzinfo is UTC
    assert order.created_at == world.clock.now
    assert world.orders.history[0].changed_at == yesterday


def test_folios_are_consecutive() -> None:
    world = World()

    assert [world.create().order.folio_number for _ in range(3)] == [1, 2, 3]
    assert world.orders.folio_requests == 3


def test_a_folio_taken_by_another_order_is_a_conflict_and_nothing_is_recorded() -> None:
    world = World()
    world.stored()
    world.orders.next_folio_number = lambda: 1  # type: ignore[method-assign]  # another request won the number

    with pytest.raises(FolioAlreadyTakenError, match="That folio number was just taken; try again"):
        world.create()

    assert len(world.orders.rows) == 1
    assert len(world.orders.history) == 1
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_order_needs_an_existing_customer_and_an_existing_vehicle_of_that_customer() -> None:
    world = World()
    stranger = world.new_customer("Customer 2")
    foreign = world.new_vehicle(stranger.id)

    with pytest.raises(CustomerNotFoundError, match="Customer not found"):
        world.create(customer_id=uuid4())
    with pytest.raises(VehicleNotFoundError, match="Vehicle not found"):
        world.create(vehicle_id=uuid4())
    with pytest.raises(VehicleOfAnotherCustomerError, match="The vehicle does not belong to that customer"):
        world.create(vehicle_id=foreign.id)
    # The owner is read with the vehicle locked, so that it cannot change before the order is stored.
    assert world.vehicles.locked[-1] == foreign.id

    assert world.orders.rows == {}
    assert world.orders.history == []
    assert world.orders.folio_requests == 0
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_a_vehicle_has_one_open_order_at_a_time() -> None:
    world = World()
    order = world.stored(vehicle_id=world.vehicle.id)

    for status in OrderStatus:
        world.with_status(order, status)
        if status in CLOSED_STATUSES:
            continue
        with pytest.raises(VehicleAlreadyReceivedError, match="That vehicle already has an open order"):
            world.create(vehicle_id=world.vehicle.id)
    assert world.orders.rows == {order.id: replace(order, status=OrderStatus.CANCELLED)}
    assert (world.orders.folio_requests, world.uow.commits) == (1, 0)

    assert world.create(vehicle_id=world.vehicle.id).order.folio_number == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"received_at": datetime(2026, 12, 14, 9, 0)},  # noqa: DTZ001 - the invalid value under test
        {"promised_at": datetime(2026, 12, 15, 9, 0)},  # noqa: DTZ001 - the invalid value under test
        {"odometer_km": -1},
        {"fuel_level": "2/4"},
        {"tower": "t" * 21},
        {"color_tag": "c" * 21},
        {"notify_phone": "123"},
        {"notes": "n" * 2001},
    ],
    ids=[
        "naive reception",
        "naive promise",
        "odometer",
        "fuel",
        "tower",
        "color",
        "phone",
        "notes",
    ],
)
def test_an_order_with_an_invalid_field_is_not_created(overrides: dict[str, object]) -> None:
    world = World()

    with pytest.raises(InvalidValueError):
        world.create(**overrides)

    assert world.orders.rows == {}
    assert world.orders.folio_requests == 0
    assert world.log.entries == []
    assert world.uow.commits == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"promised_at": datetime(2026, 12, 14, 8, 59, tzinfo=UTC)},
        {"received_at": datetime(2026, 12, 10, tzinfo=UTC), "promised_at": datetime(2026, 12, 9, tzinfo=UTC)},
    ],
    ids=["before now", "before the given reception"],
)
def test_an_order_promised_before_its_reception_is_not_created(overrides: dict[str, object]) -> None:
    world = World()

    with pytest.raises(PromisedBeforeReceptionError, match="The promised date cannot be before the reception"):
        world.create(**overrides)

    assert world.orders.rows == {}
    assert world.orders.folio_requests == 0
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_updating_changes_only_the_given_reception_fields_and_audits_the_difference() -> None:
    world = World()
    admin = world.user("Admin 1")
    order = world.stored(odometer_km=85_000, tower="3", notes="noisy brakes")
    promised = world.clock.now + timedelta(days=1)

    detail = world.update(
        order.id, admin.id, promised_at=promised, odometer_km=85_010, fuel_level="3/4", notify_phone=" 555 000 1111 "
    )

    updated = detail.order
    assert updated == replace(
        order,
        promised_at=promised,
        odometer_km=85_010,
        fuel_level=FuelLevel.THREE_QUARTERS,
        notify_phone="555 000 1111",
    )
    assert world.orders.rows[order.id] == updated
    assert world.orders.locked == [order.id]
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        admin.id,
        AuditAction.UPDATE,
        "service_order",
        order.id,
        order.id,
    )
    assert entry.changes == {
        "promised_at": {"before": None, "after": promised.isoformat()},
        "odometer_km": {"before": 85_000, "after": 85_010},
        "fuel_level": {"before": None, "after": "3/4"},
        "notify_phone": {"before": None, "after": "555 000 1111"},
    }
    # The advisor is still who received the vehicle, not who edited the order.
    assert (updated.advisor_id, detail.advisor_name) == (world.advisor.id, "Staff 1")
    assert len(world.orders.history) == 1


def test_blank_text_clears_the_optional_fields_of_an_order() -> None:
    world = World()
    order = world.stored(fuel_level="1/4", tower="3", color_tag="blue", notify_phone="5550001111", notes="noisy")

    updated = world.update(order.id, fuel_level="", tower=" ", color_tag="", notify_phone="", notes=" ").order

    assert (updated.fuel_level, updated.tower, updated.color_tag, updated.notify_phone, updated.notes) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert world.log.entries[0].changes["fuel_level"] == {"before": "1/4", "after": None}


def test_an_update_that_changes_nothing_records_nothing() -> None:
    world = World()
    order = world.stored(tower="3")

    detail = world.update(order.id, tower=" 3 ")

    assert detail.order == order
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_the_promised_date_of_an_update_is_checked_against_the_reception() -> None:
    world = World()
    order = world.stored()

    with pytest.raises(PromisedBeforeReceptionError):
        world.update(order.id, promised_at=order.received_at - timedelta(minutes=1))

    assert world.orders.rows[order.id] == order
    assert world.log.entries == []
    assert world.uow.commits == 0


@pytest.mark.parametrize("status", [OrderStatus.DELIVERED, OrderStatus.CANCELLED])
def test_a_closed_order_cannot_be_updated_nor_get_another_inventory(status: OrderStatus) -> None:
    world = World()
    concept = _concept("Antena")
    world.catalog.concepts.append(concept)
    order = world.with_status(world.stored(), status)

    with pytest.raises(OrderClosedError, match="A cancelled or delivered order cannot be edited"):
        world.update(order.id, tower="3")
    with pytest.raises(OrderClosedError, match="A cancelled or delivered order cannot be edited"):
        world.replace_inventory(order.id, [InventoryAnswer(concept.id, present=True, note=None)])

    assert world.orders.rows[order.id] == order
    assert world.orders.inventories == {}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_unknown_order_cannot_be_read_updated_nor_get_an_inventory() -> None:
    world = World()

    with pytest.raises(OrderNotFoundError, match="Order not found"):
        GetOrder(world.orders, world.details)(uuid4())
    with pytest.raises(OrderNotFoundError, match="Order not found"):
        world.update(uuid4(), tower="3")
    with pytest.raises(OrderNotFoundError, match="Order not found"):
        world.replace_inventory(uuid4(), [])

    assert world.uow.commits == 0


def test_replacing_the_inventory_swaps_all_its_items_and_audits_the_difference() -> None:
    world = World()
    antenna, glass, others = _concept("Antena"), _concept("Cristales"), _concept("Otras", ValueType.TEXT)
    world.catalog.concepts.extend([antenna, glass, others])
    order = world.stored()

    first = world.replace_inventory(
        order.id,
        [
            InventoryAnswer(antenna.id, present=True, note=None),
            InventoryAnswer(glass.id, present=False, note=" cracked "),
        ],
    )
    second = world.replace_inventory(
        order.id,
        [
            InventoryAnswer(antenna.id, present=False, note=None),
            InventoryAnswer(others.id, present=None, note="roof rack"),
        ],
    )

    assert [(item.concept_id, item.present, item.note) for item in first.inventory] == [
        (antenna.id, True, None),
        (glass.id, False, "cracked"),
    ]
    assert [(item.order_id, item.concept_id, item.present, item.note) for item in second.inventory] == [
        (order.id, antenna.id, False, None),
        (order.id, others.id, None, "roof rack"),
    ]
    assert world.orders.inventories[order.id] == second.inventory
    assert world.orders.locked == [order.id, order.id]
    assert world.uow.commits == 2
    created, replaced = world.log.entries
    assert (created.user_id, created.action, created.entity_type, created.entity_id, created.order_id) == (
        world.advisor.id,
        AuditAction.UPDATE,
        "order_inventory",
        order.id,
        order.id,
    )
    assert created.changes == {
        f"{antenna.id}.present": {"before": None, "after": True},
        f"{glass.id}.present": {"before": None, "after": False},
        f"{glass.id}.note": {"before": None, "after": "cracked"},
    }
    assert replaced.changes == {
        f"{antenna.id}.present": {"before": True, "after": False},
        f"{glass.id}.present": {"before": False, "after": None},
        f"{glass.id}.note": {"before": "cracked", "after": None},
        f"{others.id}.note": {"before": None, "after": "roof rack"},
    }
    assert second.order == order


def test_sending_the_same_inventory_again_records_nothing() -> None:
    world = World()
    antenna = _concept("Antena")
    world.catalog.concepts.append(antenna)
    order = world.stored()
    answers = [InventoryAnswer(antenna.id, present=True, note=None)]
    stored = world.replace_inventory(order.id, answers).inventory

    again = world.replace_inventory(order.id, answers)

    assert again.inventory == stored
    assert len(world.log.entries) == 1
    assert world.uow.commits == 1


def test_an_inventory_with_an_invalid_answer_leaves_the_stored_one_as_it_was() -> None:
    world = World()
    antenna, retired = _concept("Antena"), _concept("Casetera", is_active=False)
    world.catalog.concepts.extend([antenna, retired])
    order = world.stored()
    stored = world.replace_inventory(order.id, [InventoryAnswer(antenna.id, present=True, note=None)]).inventory

    for concept_id in (retired.id, uuid4()):
        with pytest.raises(UnknownInventoryConceptError, match="Unknown inventory concept"):
            world.replace_inventory(
                order.id,
                [
                    InventoryAnswer(antenna.id, present=False, note=None),
                    InventoryAnswer(concept_id, present=True, note=None),
                ],
            )

    assert world.orders.inventories[order.id] == stored
    assert len(world.log.entries) == 1
    assert world.uow.commits == 1


def test_the_catalog_lists_only_the_active_concepts() -> None:
    antenna, retired = _concept("Antena"), _concept("Casetera", is_active=False)

    assert ListInventoryConcepts(InMemoryInventoryCatalog([antenna, retired]))() == [antenna]


def test_an_order_is_read_with_its_customer_vehicle_advisor_inventory_and_timeline() -> None:
    world = World()
    antenna = _concept("Antena")
    world.catalog.concepts.append(antenna)
    order = world.stored()
    world.replace_inventory(order.id, [InventoryAnswer(antenna.id, present=True, note=None)])

    detail = GetOrder(world.orders, world.details)(order.id)

    assert (detail.order, detail.customer, detail.vehicle, detail.advisor_name) == (
        order,
        CustomerRecord.of(world.customer),
        VehicleRecord.of(world.vehicle),
        "Staff 1",
    )
    assert detail.inventory == world.orders.inventories[order.id]
    assert [(step.change.to_status, step.changed_by_name) for step in detail.history] == [
        (OrderStatus.RECEIVED, "Staff 1")
    ]


def test_orders_are_listed_newest_first_in_pages_with_their_customer_and_vehicle() -> None:
    world = World()
    second_customer = world.new_customer("Customer 2")
    truck = world.new_vehicle(second_customer.id, plates="XYZ99")
    oldest = world.create(received_at=world.clock.now - timedelta(days=2)).order
    newest = world.create().order
    middle = world.create(
        customer_id=second_customer.id, vehicle_id=truck.id, received_at=world.clock.now - timedelta(days=1)
    ).order
    world.with_status(middle, OrderStatus.FINISHED)
    listing = ListOrders(world.orders, CustomerLookup(world.customers), VehicleLookup(world.vehicles))

    page = listing(q=None, status=None, customer_id=None, vehicle_id=None, limit=2, offset=1)

    assert [(s.order.id, s.customer, s.vehicle) for s in page.items] == [
        (middle.id, CustomerRecord.of(second_customer), VehicleRecord.of(truck)),
        (oldest.id, CustomerRecord.of(world.customer), VehicleRecord.of(world.vehicle)),
    ]
    assert page.total == 3
    assert world.list() == ([newest.folio_number, middle.folio_number, oldest.folio_number], 3)
    assert world.list(q="  ") == ([2, 3, 1], 3)
    assert world.list(status=OrderStatus.FINISHED) == ([3], 1)
    assert world.list(customer_id=world.customer.id) == ([2, 1], 2)
    assert world.list(vehicle_id=truck.id) == ([3], 1)
    assert world.list(customer_id=world.customer.id, vehicle_id=truck.id) == ([], 0)


def test_orders_are_searched_by_folio_customer_name_or_plates() -> None:
    world = World()
    second_customer = world.new_customer("Customer 2")
    truck = world.new_vehicle(second_customer.id, plates="XYZ99")
    world.create(received_at=world.clock.now - timedelta(days=2))
    world.create(customer_id=second_customer.id, vehicle_id=truck.id, received_at=world.clock.now - timedelta(days=1))
    world.create()

    assert world.list(q="2") == ([2], 1)
    assert world.list(q=" customer 1 ") == ([3, 1], 2)
    assert world.list(q="customer") == ([3, 2, 1], 3)
    assert world.list(q="xyz-99") == ([2], 1)
    assert world.list(q="abc 78") == ([3, 1], 2)
    assert world.list(q="nothing") == ([], 0)
    assert world.list(q="customer", status=OrderStatus.RECEIVED, customer_id=second_customer.id) == ([2], 1)
    # "1" is folio 1 and the name "Customer 1", whose second order is folio 3.
    assert world.list(q="1") == ([3, 1], 2)
