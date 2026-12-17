from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditEntry
from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.orders.application.opening import OrderOpening
from app.modules.orders.application.use_cases import (
    AddDamageMark,
    AddDamageMarkCommand,
    AddWorkItem,
    AddWorkItemCommand,
    ChangeWorkItemStatus,
    CreateOrder,
    CreateOrderCommand,
    OrderDetails,
    RemoveDamageMark,
    UpdateWorkItem,
    UpdateWorkItemCommand,
)
from app.modules.orders.domain.damage import DamageMark, DamageType, DamageView
from app.modules.orders.domain.errors import FolioAlreadyTakenError
from app.modules.orders.domain.inventory import InventoryItem
from app.modules.orders.domain.order import (
    FuelLevel,
    OrderMatch,
    OrderQuery,
    OrderStatus,
    ServiceOrder,
    StatusChange,
)
from app.modules.orders.domain.work import WorkItem, WorkKind, WorkStatus
from app.modules.orders.infrastructure.models import (
    InventoryConceptModel,
    OrderDamageMarkModel,
    OrderInventoryItemModel,
    OrderStatusHistoryModel,
    OrderWorkItemModel,
    ServiceOrderModel,
)
from app.modules.orders.infrastructure.repository import SqlAlchemyInventoryCatalog, SqlAlchemyOrderRepository
from app.modules.users.application.use_cases import UserLookup
from app.modules.users.domain.user import User
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.modules.vehicles.application.use_cases import VehicleLookup
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from app.modules.workers.application.use_cases import WorkerLookup
from app.modules.workers.infrastructure.repository import SqlAlchemyWorkerRepository
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration.modules.support import count, store_customer, store_vehicle, store_worker, stored_row

RECEIVED = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


class World:
    """An advisor with a customer and its vehicle, and orders stored straight through the repository."""

    def __init__(self, session: Session, advisor: User) -> None:
        self.session = session
        self.advisor = advisor
        self.orders = SqlAlchemyOrderRepository(session)
        self.customer = store_customer(session)
        self.vehicle = store_vehicle(session, self.customer.id)

    def order(self, folio_number: int, **fields: object) -> ServiceOrder:
        values: dict[str, object] = {
            "customer_id": self.customer.id,
            "vehicle_id": self.vehicle.id,
            "advisor_id": self.advisor.id,
            "status": OrderStatus.RECEIVED,
            "received_at": RECEIVED,
            "promised_at": None,
            "delivered_at": None,
            "odometer_km": None,
            "fuel_level": None,
            "tower": None,
            "color_tag": None,
            "notify_phone": None,
            "notes": None,
            "payment_method": None,
            "created_at": RECEIVED,
        } | fields
        return ServiceOrder(id=uuid4(), folio_number=folio_number, **values)  # type: ignore[arg-type]  # known fields

    def stored(self, folio_number: int, **fields: object) -> ServiceOrder:
        order = self.order(folio_number, **fields)
        self.orders.add(order)
        self.session.commit()
        return order

    def concepts(self, *names: str) -> list[UUID]:
        rows = self.session.execute(
            select(InventoryConceptModel.name, InventoryConceptModel.id).where(InventoryConceptModel.name.in_(names))
        )
        ids = {row.name: row.id for row in rows}
        return [ids[name] for name in names]


@pytest.fixture
def world(session: Session, admin: User) -> World:
    return World(session, admin)


def test_a_stored_order_round_trips(world: World) -> None:
    full = world.stored(
        1,
        promised_at=RECEIVED + timedelta(days=1),
        odometer_km=85_000,
        fuel_level=FuelLevel.THREE_QUARTERS,
        tower="3",
        color_tag="blue",
        notify_phone="555 000 1111",
        notes="noisy brakes",
    )
    bare = world.stored(2)

    assert world.orders.get(full.id) == full
    assert world.orders.get_for_update(full.id) == full
    assert world.orders.get(bare.id) == bare
    assert world.orders.get(uuid4()) is None
    assert world.orders.get_for_update(uuid4()) is None
    read = world.orders.get(full.id)
    assert read is not None
    assert read.promised_at is not None
    assert (read.received_at.tzinfo, read.promised_at.tzinfo, read.created_at.tzinfo) == (UTC, UTC, UTC)


def test_an_update_saves_the_reception_fields_and_nothing_else(world: World, session: Session) -> None:
    order = world.stored(1, tower="3", notes="noisy brakes")
    changed = replace(
        order,
        promised_at=RECEIVED + timedelta(hours=5),
        odometer_km=120,
        fuel_level=FuelLevel.FULL,
        tower=None,
        color_tag="red",
        notify_phone="5550001111",
        notes="other",
    )

    world.orders.update(replace(changed, folio_number=99, status=OrderStatus.DELIVERED, customer_id=uuid4()))
    session.commit()

    assert world.orders.get(order.id) == changed
    row = stored_row(session, ServiceOrderModel, order.id)
    assert row is not None
    assert (row.folio_number, row.status, row.customer_id) == (1, "received", world.customer.id)
    assert (row.fuel_level, row.tower) == ("1/1", None)


def test_orders_created_at_the_same_time_get_consecutive_folios(world: World, engine: Engine) -> None:
    world.session.commit()
    simultaneous = 12

    def create(_: int) -> int:
        with Session(engine, expire_on_commit=False) as own_session:
            orders = SqlAlchemyOrderRepository(own_session)
            folio_number = orders.next_folio_number()
            orders.add(world.order(folio_number))
            own_session.commit()
            return folio_number

    with ThreadPoolExecutor(max_workers=simultaneous) as pool:
        folios = list(pool.map(create, range(simultaneous)))

    assert sorted(folios) == list(range(1, simultaneous + 1))


def test_the_next_folio_follows_the_highest_one_and_a_repeated_folio_is_refused(world: World, session: Session) -> None:
    assert world.orders.next_folio_number() == 1
    world.stored(1)
    world.stored(7)

    assert world.orders.next_folio_number() == 8
    with pytest.raises(FolioAlreadyTakenError, match="That folio number was just taken; try again"):
        world.orders.add(world.order(7))
    session.rollback()

    assert count(session, ServiceOrderModel) == 2


def test_the_database_refuses_orders_that_break_its_rules(world: World, session: Session) -> None:
    broken: list[tuple[dict[str, object], str]] = [
        ({"customer_id": uuid4()}, "fk_service_orders_customer_id_customers"),
        ({"vehicle_id": uuid4()}, "fk_service_orders_vehicle_id_vehicles"),
        ({"advisor_id": uuid4()}, "fk_service_orders_advisor_id_users"),
        ({"odometer_km": -1}, "ck_service_orders_odometer_km"),
        ({"promised_at": RECEIVED - timedelta(seconds=1)}, "ck_service_orders_promised_at"),
    ]

    for fields, constraint in broken:
        with pytest.raises(IntegrityError, match=constraint):
            world.orders.add(world.order(1, **fields))
        session.rollback()
    for column, value in (("status", "lost"), ("fuel_level", "2/4"), ("folio_number", 0), ("payment_method", "check")):
        values = {"folio_number": 1, "status": "received", "received_at": RECEIVED} | {column: value}
        session.add(
            ServiceOrderModel(
                customer_id=world.customer.id, vehicle_id=world.vehicle.id, advisor_id=world.advisor.id, **values
            )
        )
        with pytest.raises(IntegrityError, match=f"ck_service_orders_{column}"):
            session.flush()
        session.rollback()

    assert count(session, ServiceOrderModel) == 0


def test_orders_are_searched_newest_first_in_pages(world: World, session: Session) -> None:
    other = store_customer(session, "Customer 2")
    truck = store_vehicle(session, other.id, brand="Ford", model="Ranger")
    oldest = world.stored(1, received_at=RECEIVED - timedelta(days=2))
    middle = world.stored(
        2,
        customer_id=other.id,
        vehicle_id=truck.id,
        received_at=RECEIVED - timedelta(days=1),
        status=OrderStatus.FINISHED,
    )
    newest = world.stored(3)
    same_moment = world.stored(4)

    def found(query: OrderQuery, limit: int = 25, after: UUID | None = None) -> tuple[list[ServiceOrder], int]:
        page = world.orders.search(query, limit, after)
        return page.items, page.total

    def matching(
        folio: int | None = None, customers: set[UUID] | None = None, vehicles: set[UUID] | None = None
    ) -> OrderQuery:
        return OrderQuery(match=OrderMatch(folio, frozenset(customers or ()), frozenset(vehicles or ())))

    assert found(OrderQuery()) == ([same_moment, newest, middle, oldest], 4)
    assert found(OrderQuery(), limit=2, after=same_moment.id) == ([newest, middle], 4)
    assert found(OrderQuery(status=OrderStatus.FINISHED)) == ([middle], 1)
    assert found(OrderQuery(customer_id=world.customer.id)) == ([same_moment, newest, oldest], 3)
    assert found(OrderQuery(vehicle_id=truck.id)) == ([middle], 1)
    assert found(OrderQuery(customer_id=world.customer.id, vehicle_id=truck.id)) == ([], 0)
    assert found(matching()) == ([], 0)
    assert found(matching(folio=3)) == ([newest], 1)
    assert found(matching(folio=1, customers={other.id})) == ([middle, oldest], 2)
    assert found(matching(vehicles={world.vehicle.id}), limit=1) == ([same_moment], 3)
    assert found(replace(matching(folio=2, customers={world.customer.id}), status=OrderStatus.RECEIVED)) == (
        [same_moment, newest, oldest],
        3,
    )


def test_the_timeline_of_an_order_is_read_oldest_first(world: World, session: Session, staff: User) -> None:
    order, other = world.stored(1), world.stored(2)
    first = StatusChange(uuid4(), order.id, None, OrderStatus.RECEIVED, world.advisor.id, RECEIVED, None)
    second = StatusChange(
        uuid4(),
        order.id,
        OrderStatus.RECEIVED,
        OrderStatus.DIAGNOSING,
        staff.id,
        RECEIVED + timedelta(hours=1),
        "started",
    )
    elsewhere = StatusChange(uuid4(), other.id, None, OrderStatus.RECEIVED, world.advisor.id, RECEIVED, None)

    for change in (second, elsewhere, first):
        world.orders.add_status_change(change)
    session.commit()

    assert world.orders.status_history(order.id) == [first, second]
    assert world.orders.status_history(other.id) == [elsewhere]
    assert world.orders.status_history(uuid4()) == []
    assert world.orders.status_history(order.id)[0].changed_at.tzinfo is UTC


def test_the_database_refuses_a_timeline_step_that_breaks_its_rules(world: World, session: Session) -> None:
    order = world.stored(1)
    received = StatusChange(uuid4(), order.id, None, OrderStatus.RECEIVED, world.advisor.id, RECEIVED, None)
    broken = [
        (replace(received, order_id=uuid4()), "fk_order_status_history_order_id_service_orders"),
        (replace(received, changed_by=uuid4()), "fk_order_status_history_changed_by_users"),
    ]

    for change, constraint in broken:
        with pytest.raises(IntegrityError, match=constraint):
            world.orders.add_status_change(change)
        session.rollback()
    for column in ("from_status", "to_status"):
        values = {"from_status": None, "to_status": "received"} | {column: "lost"}
        session.add(
            OrderStatusHistoryModel(order_id=order.id, changed_by=world.advisor.id, changed_at=RECEIVED, **values)
        )
        with pytest.raises(IntegrityError, match=f"ck_order_status_history_{column}"):
            session.flush()
        session.rollback()

    assert count(session, OrderStatusHistoryModel) == 0


def test_an_inventory_is_replaced_as_a_whole_and_read_in_the_order_of_the_catalog(
    world: World, session: Session
) -> None:
    order, other = world.stored(1), world.stored(2)
    antenna, mats, jack, others = world.concepts("Antena", "Plástico alfombra", "Gato", "Otras")
    first = [
        InventoryItem(uuid4(), order.id, others, None, "roof rack"),
        InventoryItem(uuid4(), order.id, jack, True, None),
        InventoryItem(uuid4(), order.id, mats, False, "worn"),
        InventoryItem(uuid4(), order.id, antenna, True, None),
    ]
    untouched = [InventoryItem(uuid4(), other.id, antenna, False, None)]
    second = [InventoryItem(uuid4(), order.id, antenna, False, "broken")]

    world.orders.replace_inventory(order.id, first)
    world.orders.replace_inventory(other.id, untouched)
    session.commit()
    stored_first = world.orders.inventory(order.id)
    world.orders.replace_inventory(order.id, second)
    session.commit()

    assert stored_first == [first[3], first[0], first[2], first[1]]
    assert world.orders.inventory(order.id) == second
    assert world.orders.inventory(other.id) == untouched
    assert world.orders.inventory(uuid4()) == []
    assert count(session, OrderInventoryItemModel) == 2
    world.orders.replace_inventory(order.id, [])
    session.commit()
    assert world.orders.inventory(order.id) == []


def test_the_database_refuses_inventory_items_that_break_its_rules(world: World, session: Session) -> None:
    order = world.stored(1)
    [antenna] = world.concepts("Antena")
    broken = [
        (
            [
                InventoryItem(uuid4(), order.id, antenna, True, None),
                InventoryItem(uuid4(), order.id, antenna, False, None),
            ],
            "uq_order_inventory_items_order_id",
        ),
        ([InventoryItem(uuid4(), order.id, uuid4(), True, None)], "fk_order_inventory_items_concept_id"),
        ([InventoryItem(uuid4(), uuid4(), antenna, True, None)], "fk_order_inventory_items_order_id"),
    ]

    for items, constraint in broken:
        with pytest.raises(IntegrityError, match=constraint):
            world.orders.replace_inventory(items[0].order_id, items)
        session.rollback()

    assert count(session, OrderInventoryItemModel) == 0


def _mark(order_id: UUID, **fields: object) -> DamageMark:
    values: dict[str, object] = {
        "view": DamageView.LEFT,
        "x": 0.25,
        "y": 0.75,
        "damage_type": DamageType.DENT,
        "note": None,
        "created_at": RECEIVED,
    } | fields
    return DamageMark(id=uuid4(), order_id=order_id, **values)  # type: ignore[arg-type]  # known fields


def test_damage_marks_round_trip_and_are_read_oldest_first_for_their_order_only(world: World, session: Session) -> None:
    order, other = world.stored(1), world.stored(2)
    later = _mark(order.id, view=DamageView.REAR, x=0.0, y=1.0, damage_type=DamageType.OTHER, note="bumper loose")
    later = replace(later, created_at=RECEIVED + timedelta(minutes=1))
    twins = sorted((_mark(order.id, x=0.1234567890123456), _mark(order.id, view=DamageView.TOP)), key=lambda m: m.id)
    foreign = _mark(other.id, view=DamageView.FRONT, damage_type=DamageType.CRACK)

    for mark in (later, twins[1], foreign, twins[0]):
        world.orders.add_damage_mark(mark)
    session.commit()

    assert world.orders.damage_marks(order.id) == [twins[0], twins[1], later]
    assert world.orders.damage_marks(other.id) == [foreign]
    assert world.orders.damage_marks(uuid4()) == []
    assert (world.orders.count_damage_marks(order.id), world.orders.count_damage_marks(other.id)) == (3, 1)
    assert world.orders.count_damage_marks(uuid4()) == 0
    assert world.orders.get_damage_mark(order.id, later.id) == later
    assert world.orders.get_damage_mark(other.id, later.id) is None
    assert world.orders.get_damage_mark(order.id, uuid4()) is None
    row = stored_row(session, OrderDamageMarkModel, later.id)
    assert row is not None
    assert (row.order_id, row.view, row.x, row.y, row.damage_type, row.note, row.created_at) == (
        order.id,
        "rear",
        0.0,
        1.0,
        "other",
        "bumper loose",
        RECEIVED + timedelta(minutes=1),
    )


def test_updating_a_mark_saves_its_kind_and_note_only_and_removing_it_deletes_that_row(
    world: World, session: Session
) -> None:
    order = world.stored(1)
    mark, kept = _mark(order.id, note="deep"), _mark(order.id)
    world.orders.add_damage_mark(mark)
    world.orders.add_damage_mark(kept)
    session.commit()

    moved = replace(
        mark,
        view=DamageView.TOP,
        x=0.9,
        y=0.9,
        damage_type=DamageType.SCRATCH,
        note=None,
        created_at=RECEIVED + timedelta(days=1),
    )
    world.orders.update_damage_mark(moved)
    session.commit()

    updated = replace(mark, damage_type=DamageType.SCRATCH, note=None)
    assert world.orders.get_damage_mark(order.id, mark.id) == updated
    assert world.orders.get_damage_mark(order.id, kept.id) == kept

    world.orders.remove_damage_mark(mark.id)
    session.commit()

    assert world.orders.damage_marks(order.id) == [kept]
    assert count(session, OrderDamageMarkModel) == 1


def test_the_database_refuses_damage_marks_that_break_its_rules(world: World, session: Session) -> None:
    order = world.stored(1)
    broken: list[tuple[dict[str, object], str]] = [
        ({"view": "bottom"}, "ck_order_damage_marks_view"),
        ({"damage_type": "rust"}, "ck_order_damage_marks_damage_type"),
        ({"x": -0.001}, "ck_order_damage_marks_x"),
        ({"x": 1.001}, "ck_order_damage_marks_x"),
        ({"x": float("nan")}, "ck_order_damage_marks_x"),
        ({"y": -0.001}, "ck_order_damage_marks_y"),
        ({"y": 1.001}, "ck_order_damage_marks_y"),
        ({"y": float("inf")}, "ck_order_damage_marks_y"),
        ({"order_id": uuid4()}, "fk_order_damage_marks_order_id_service_orders"),
    ]

    for fields, constraint in broken:
        values = {"order_id": order.id, "view": "left", "x": 0.5, "y": 0.5, "damage_type": "dent"} | fields
        session.add(OrderDamageMarkModel(**values))
        with pytest.raises(IntegrityError, match=constraint):
            session.flush()
        session.rollback()

    assert count(session, OrderDamageMarkModel) == 0


def test_the_catalog_reads_only_the_active_concepts_in_order(session: Session) -> None:
    catalog = SqlAlchemyInventoryCatalog(session)
    retired = InventoryConceptModel(
        section="exterior", subsection=None, name="Casetera", value_type="yes_no", position=0, is_active=False
    )
    session.add(retired)
    session.flush()

    concepts = catalog.list_active()
    session.rollback()

    assert retired.id not in {concept.id for concept in concepts}
    assert [concept.name for concept in concepts[:2]] == ["Unidad de luz", "Antena"]
    assert concepts[-1].name == "Rines"
    assert all(concept.is_active for concept in concepts)
    for column, value in (("section", "roof"), ("subsection", "tools"), ("value_type", "number")):
        values = {"section": "exterior", "subsection": None, "value_type": "yes_no"} | {column: value}
        session.add(InventoryConceptModel(name="Casetera", position=0, **values))
        with pytest.raises(IntegrityError, match=f"ck_inventory_concepts_{column}"):
            session.flush()
        session.rollback()


def _create_order(session: Session, audit: AuditTrail | None = None) -> CreateOrder:
    orders = SqlAlchemyOrderRepository(session)
    customers = CustomerLookup(SqlAlchemyCustomerRepository(session))
    vehicles = VehicleLookup(SqlAlchemyVehicleRepository(session))
    users, workers = UserLookup(SqlAlchemyUserRepository(session)), WorkerLookup(SqlAlchemyWorkerRepository(session))
    details = OrderDetails(orders, customers, vehicles, users, workers, public_url="https://example.com")
    opening = OrderOpening(orders, customers, vehicles, audit or build_audit_trail(session))
    return CreateOrder(SqlAlchemyUnitOfWork(session), opening, details)


def test_the_order_is_not_stored_when_its_audit_entry_cannot_be_written(
    session: Session, engine: Engine, admin: User
) -> None:
    class BrokenRecorder:
        def record(self, entry: AuditEntry) -> None:
            raise RuntimeError("audit storage is down")

        def has_activity(self, user_id: object) -> bool:
            return False

    customer = store_customer(session)
    vehicle = store_vehicle(session, customer.id)
    broken = BrokenRecorder()
    create = _create_order(session, AuditTrail(broken, broken))

    with pytest.raises(RuntimeError, match="audit storage is down"):
        create(admin.id, CreateOrderCommand(customer_id=customer.id, vehicle_id=vehicle.id))

    with Session(engine) as another:
        assert count(another, ServiceOrderModel) == 0
        assert count(another, OrderStatusHistoryModel) == 0
        assert count(another, AuditLogModel) == 0


def test_a_damage_mark_change_is_not_stored_when_its_audit_entry_cannot_be_written(
    world: World, session: Session, engine: Engine, admin: User
) -> None:
    class BrokenRecorder:
        def record(self, entry: AuditEntry) -> None:
            raise RuntimeError("audit storage is down")

        def has_activity(self, user_id: object) -> bool:
            return False

    order = world.stored(1)
    kept = _mark(order.id)
    world.orders.add_damage_mark(kept)
    session.commit()
    broken = BrokenRecorder()
    uow, audit = SqlAlchemyUnitOfWork(session), AuditTrail(broken, broken)
    dent = AddDamageMarkCommand(view=DamageView.TOP, x=0.5, y=0.5, damage_type=DamageType.DENT)

    with pytest.raises(RuntimeError, match="audit storage is down"):
        AddDamageMark(uow, world.orders, audit)(admin.id, order.id, dent)
    with pytest.raises(RuntimeError, match="audit storage is down"):
        RemoveDamageMark(uow, world.orders, audit)(admin.id, order.id, kept.id)

    with Session(engine) as another:
        assert [row.id for row in another.scalars(select(OrderDamageMarkModel))] == [kept.id]
        assert count(another, AuditLogModel) == 0


def test_an_order_its_timeline_and_its_audit_entry_reach_the_database_together(
    session: Session, engine: Engine, admin: User
) -> None:
    customer = store_customer(session)
    vehicle = store_vehicle(session, customer.id)
    create = _create_order(session)

    with Session(engine) as another:
        detail = create(admin.id, CreateOrderCommand(customer_id=customer.id, vehicle_id=vehicle.id))
        assert another.get(ServiceOrderModel, detail.order.id) is not None
        assert count(another, OrderStatusHistoryModel) == 1
        [entry] = another.scalars(select(AuditLogModel))
        assert (entry.entity_id, entry.order_id) == (detail.order.id, detail.order.id)


def test_an_audit_entry_can_only_name_an_order_that_exists(session: Session, admin: User) -> None:
    session.add(
        AuditLogModel(
            user_id=admin.id,
            action="update",
            entity_type="service_order",
            entity_id=uuid4(),
            order_id=uuid4(),
            changes={},
        )
    )

    with pytest.raises(IntegrityError, match="fk_audit_log_order_id_service_orders"):
        session.flush()
    session.rollback()


def _work(order_id: UUID, position: int, **fields: object) -> WorkItem:
    values: dict[str, object] = {
        "kind": WorkKind.LABOR,
        "description": "Change the brake pads",
        "quantity": 1,
        "unit_price_cents": 45_000,
        "status": WorkStatus.PENDING,
        "worker_id": None,
        "cancel_reason": None,
        "created_at": RECEIVED,
    } | fields
    return WorkItem(id=uuid4(), order_id=order_id, position=position, **values)  # type: ignore[arg-type]  # known fields


def test_work_items_round_trip_and_are_read_by_position_for_their_order_only(world: World, session: Session) -> None:
    order, other = world.stored(1), world.stored(2)
    worker = store_worker(session)
    third = _work(order.id, 3, kind=WorkKind.OUTSOURCED, quantity=9999, unit_price_cents=99_999_999)
    second = _work(order.id, 2, status=WorkStatus.CANCELLED, cancel_reason="No longer wanted")
    first = _work(order.id, 1, kind=WorkKind.PART, description="Brake pads", quantity=2, worker_id=worker.id)
    first = replace(first, created_at=RECEIVED + timedelta(minutes=5))
    foreign = _work(other.id, 1, unit_price_cents=0)

    for item in (third, foreign, first, second):
        world.orders.add_work_item(item)
    session.commit()

    assert world.orders.work_items(order.id) == [first, second, third]
    assert world.orders.work_items(other.id) == [foreign]
    assert world.orders.work_items(uuid4()) == []
    assert (world.orders.count_work_items(order.id), world.orders.count_work_items(other.id)) == (3, 1)
    assert world.orders.count_work_items(uuid4()) == 0
    assert world.orders.get_work_item(order.id, first.id) == first
    assert world.orders.get_work_item(other.id, first.id) is None
    assert world.orders.get_work_item(order.id, uuid4()) is None
    row = stored_row(session, OrderWorkItemModel, first.id)
    assert row is not None
    assert (row.order_id, row.kind, row.description, row.quantity, row.unit_price_cents) == (
        order.id,
        "part",
        "Brake pads",
        2,
        45_000,
    )
    assert (row.status, row.worker_id, row.position, row.cancel_reason, row.created_at) == (
        "pending",
        worker.id,
        1,
        None,
        RECEIVED + timedelta(minutes=5),
    )


def test_updating_a_work_item_saves_what_can_change_and_leaves_its_order_and_position(
    world: World, session: Session
) -> None:
    order, other = world.stored(1), world.stored(2)
    worker = store_worker(session)
    item, kept = _work(order.id, 1), _work(order.id, 2)
    world.orders.add_work_item(item)
    world.orders.add_work_item(kept)
    session.commit()
    changed = replace(
        item,
        kind=WorkKind.PART,
        description="Brake pads",
        quantity=2,
        unit_price_cents=35_000,
        status=WorkStatus.CANCELLED,
        worker_id=worker.id,
        cancel_reason="No longer wanted",
    )

    world.orders.update_work_item(replace(changed, order_id=other.id, position=9, created_at=RECEIVED + timedelta(1)))
    session.commit()

    assert world.orders.work_items(order.id) == [changed, kept]
    assert world.orders.work_items(other.id) == []


def test_the_database_refuses_work_items_that_break_its_rules(world: World, session: Session) -> None:
    order = world.stored(1)
    world.orders.add_work_item(_work(order.id, 1))
    session.commit()
    broken: list[tuple[dict[str, object], str]] = [
        ({"kind": "paint"}, "ck_order_work_items_kind"),
        ({"status": "paused"}, "ck_order_work_items_status"),
        ({"quantity": 0}, "ck_order_work_items_quantity"),
        ({"quantity": 10_000}, "ck_order_work_items_quantity"),
        ({"unit_price_cents": -1}, "ck_order_work_items_unit_price_cents"),
        ({"unit_price_cents": 100_000_000}, "ck_order_work_items_unit_price_cents"),
        ({"status": "cancelled"}, "ck_order_work_items_cancel_reason"),
        ({"status": "done", "cancel_reason": "No longer wanted"}, "ck_order_work_items_cancel_reason"),
        ({"cancel_reason": "No longer wanted"}, "ck_order_work_items_cancel_reason"),
        ({"position": 1}, "uq_order_work_items_order_id"),
        ({"order_id": uuid4()}, "fk_order_work_items_order_id_service_orders"),
        ({"worker_id": uuid4()}, "fk_order_work_items_worker_id_workers"),
    ]

    for fields, constraint in broken:
        values: dict[str, object] = {
            "order_id": order.id,
            "kind": "labor",
            "description": "Brakes",
            "quantity": 1,
            "unit_price_cents": 100,
            "status": "pending",
            "position": 2,
        } | fields
        session.add(OrderWorkItemModel(**values))
        with pytest.raises(IntegrityError, match=constraint):
            session.flush()
        session.rollback()

    assert count(session, OrderWorkItemModel) == 1


def test_a_work_item_change_is_not_stored_when_its_audit_entry_cannot_be_written(
    world: World, session: Session, engine: Engine, admin: User
) -> None:
    class BrokenRecorder:
        def record(self, entry: AuditEntry) -> None:
            raise RuntimeError("audit storage is down")

        def has_activity(self, user_id: object) -> bool:
            return False

    order = world.stored(1)
    worker = store_worker(session)
    kept = _work(order.id, 1)
    world.orders.add_work_item(kept)
    session.commit()
    broken = BrokenRecorder()
    uow, audit = SqlAlchemyUnitOfWork(session), AuditTrail(broken, broken)
    workers = WorkerLookup(SqlAlchemyWorkerRepository(session))
    labor = AddWorkItemCommand(kind=WorkKind.LABOR, description="Oil change", unit_price_cents=100)

    with pytest.raises(RuntimeError, match="audit storage is down"):
        AddWorkItem(uow, world.orders, workers, audit)(admin.id, order.id, labor)
    with pytest.raises(RuntimeError, match="audit storage is down"):
        UpdateWorkItem(uow, world.orders, workers, audit)(
            admin.id, order.id, kept.id, UpdateWorkItemCommand(quantity=5, worker_id=worker.id)
        )
    with pytest.raises(RuntimeError, match="audit storage is down"):
        ChangeWorkItemStatus(uow, world.orders, workers, audit)(admin.id, order.id, kept.id, WorkStatus.DONE)

    with Session(engine) as another:
        [row] = another.scalars(select(OrderWorkItemModel))
        assert (row.id, row.quantity, row.worker_id, row.status) == (kept.id, 1, None, "pending")
        assert count(another, AuditLogModel) == 0
