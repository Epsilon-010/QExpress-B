"""Use cases of the service order: receiving a vehicle and its inventory. Admin and staff reach all of them."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditAction
from app.modules.customers.domain.customer import Customer
from app.modules.orders.domain.damage import (
    DAMAGE_MARK_AUDIT_ENTITY,
    DamageMark,
    DamageType,
    DamageView,
    ensure_room_for_another_mark,
    normalize_coordinate,
    normalize_damage_note,
)
from app.modules.orders.domain.errors import (
    DamageMarkNotFoundError,
    OrderNotFoundError,
    VehicleOfAnotherCustomerError,
)
from app.modules.orders.domain.inventory import (
    INVENTORY_AUDIT_ENTITY,
    InventoryAnswer,
    InventoryConcept,
    InventoryItem,
    build_inventory,
    inventory_snapshot,
)
from app.modules.orders.domain.order import (
    AUDIT_ENTITY,
    OrderMatch,
    OrderQuery,
    OrderSearch,
    OrderStatus,
    ServiceOrder,
    StatusChange,
    normalize_color_tag,
    normalize_fuel_level,
    normalize_notes,
    normalize_odometer,
    normalize_promised_at,
    normalize_received_at,
    normalize_tower,
)
from app.modules.orders.domain.ports import (
    CustomerDirectory,
    InventoryCatalog,
    OrderRepository,
    UserDirectory,
    VehicleDirectory,
)
from app.modules.vehicles.domain.errors import VehicleNotFoundError
from app.modules.vehicles.domain.vehicle import Vehicle
from app.shared.application.fields import changed, given
from app.shared.application.unit_of_work import UnitOfWork
from app.shared.domain.clock import Clock, utc_now
from app.shared.domain.pagination import Page
from app.shared.domain.phone import normalize_optional_phone


@dataclass(frozen=True)
class CreateOrderCommand:
    """The reception date is now when it is not given."""

    customer_id: UUID
    vehicle_id: UUID
    received_at: datetime | None = None
    promised_at: datetime | None = None
    odometer_km: int | None = None
    fuel_level: str | None = None
    tower: str | None = None
    color_tag: str | None = None
    notify_phone: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class UpdateOrderCommand:
    """`None` leaves a field as it is; blank text clears the fuel level and the text fields."""

    promised_at: datetime | None = None
    odometer_km: int | None = None
    fuel_level: str | None = None
    tower: str | None = None
    color_tag: str | None = None
    notify_phone: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class AddDamageMarkCommand:
    view: DamageView
    x: float
    y: float
    damage_type: DamageType
    note: str | None = None


@dataclass(frozen=True)
class UpdateDamageMarkCommand:
    """`None` leaves a field as it is; blank text clears the note."""

    damage_type: DamageType | None = None
    note: str | None = None


@dataclass(frozen=True)
class OrderSummary:
    """A row of the listing."""

    order: ServiceOrder
    customer: Customer
    vehicle: Vehicle


@dataclass(frozen=True)
class TimelineStep:
    change: StatusChange
    changed_by_name: str


@dataclass(frozen=True)
class OrderDetail:
    """An order with everything its screen shows."""

    order: ServiceOrder
    customer: Customer
    vehicle: Vehicle
    advisor_name: str
    inventory: list[InventoryItem]
    damage_marks: list[DamageMark]
    history: list[TimelineStep]


class OrderDetails:
    """Completes an order with its customer, vehicle, advisor, inventory, damage marks and timeline."""

    def __init__(
        self, orders: OrderRepository, customers: CustomerDirectory, vehicles: VehicleDirectory, users: UserDirectory
    ) -> None:
        self._orders = orders
        self._customers = customers
        self._vehicles = vehicles
        self._users = users

    def _user_name(self, user_id: UUID) -> str:
        user = self._users.find_by_id(user_id)
        assert user is not None, "a user that acted on an order cannot be deleted"
        return user.name

    def __call__(self, order: ServiceOrder) -> OrderDetail:
        [customer] = self._customers.find_many([order.customer_id])
        [vehicle] = self._vehicles.find_many([order.vehicle_id])
        history = self._orders.status_history(order.id)
        names = {user_id: self._user_name(user_id) for user_id in {order.advisor_id, *(c.changed_by for c in history)}}
        return OrderDetail(
            order=order,
            customer=customer,
            vehicle=vehicle,
            advisor_name=names[order.advisor_id],
            inventory=self._orders.inventory(order.id),
            damage_marks=self._orders.damage_marks(order.id),
            history=[TimelineStep(change, names[change.changed_by]) for change in history],
        )


class CreateOrder:
    def __init__(  # noqa: PLR0913, PLR0917 - one collaborator per thing an order touches
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        customers: CustomerDirectory,
        vehicles: VehicleDirectory,
        details: OrderDetails,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._customers = customers
        self._vehicles = vehicles
        self._details = details
        self._audit = audit
        self._clock = clock

    def _ensure_vehicle_of(self, customer_id: UUID, vehicle_id: UUID) -> None:
        self._customers.ensure_exists(customer_id)
        vehicle = self._vehicles.find(vehicle_id)
        if vehicle is None:
            raise VehicleNotFoundError
        if vehicle.customer_id != customer_id:
            raise VehicleOfAnotherCustomerError

    def __call__(self, actor_id: UUID, command: CreateOrderCommand) -> OrderDetail:
        """Receive a vehicle: the signed-in user is the advisor and the order starts as received."""
        now = self._clock()
        received_at = now if command.received_at is None else normalize_received_at(command.received_at)
        draft = ServiceOrder(
            id=uuid4(),
            folio_number=0,
            customer_id=command.customer_id,
            vehicle_id=command.vehicle_id,
            advisor_id=actor_id,
            status=OrderStatus.RECEIVED,
            received_at=received_at,
            promised_at=given(command.promised_at, lambda moment: normalize_promised_at(moment, received_at)),
            delivered_at=None,
            odometer_km=given(command.odometer_km, normalize_odometer),
            fuel_level=given(command.fuel_level, normalize_fuel_level),
            tower=given(command.tower, normalize_tower),
            color_tag=given(command.color_tag, normalize_color_tag),
            notify_phone=given(command.notify_phone, normalize_optional_phone),
            notes=given(command.notes, normalize_notes),
            created_at=now,
        )
        with self._uow:
            self._ensure_vehicle_of(draft.customer_id, draft.vehicle_id)
            # Asked last: from here to the commit no other order can be created.
            order = replace(draft, folio_number=self._orders.next_folio_number())
            self._orders.add(order)
            self._orders.add_status_change(
                StatusChange(
                    id=uuid4(),
                    order_id=order.id,
                    from_status=None,
                    to_status=order.status,
                    changed_by=actor_id,
                    changed_at=order.received_at,
                    note=None,
                )
            )
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CREATE,
                entity_type=AUDIT_ENTITY,
                entity_id=order.id,
                after=order.audit_snapshot(),
                order_id=order.id,
            )
            self._uow.commit()
        return self._details(order)


class ListOrders:
    def __init__(self, orders: OrderRepository, customers: CustomerDirectory, vehicles: VehicleDirectory) -> None:
        self._orders = orders
        self._customers = customers
        self._vehicles = vehicles

    def _match(self, search: OrderSearch | None) -> OrderMatch | None:
        if search is None:
            return None
        return OrderMatch(
            folio_number=search.folio_number,
            customer_ids=frozenset(self._customers.ids_named(search.text)),
            vehicle_ids=frozenset(self._vehicles.ids_with_plates(search.text)),
        )

    def __call__(  # noqa: PLR0913 - the filters of the listing, all by keyword
        self,
        *,
        q: str | None,
        status: OrderStatus | None,
        customer_id: UUID | None,
        vehicle_id: UUID | None,
        limit: int,
        offset: int,
    ) -> Page[OrderSummary]:
        """`q` is a folio number, part of the customer's name or part of the plates."""
        query = OrderQuery(
            status=status, customer_id=customer_id, vehicle_id=vehicle_id, match=self._match(OrderSearch.parse(q))
        )
        page = self._orders.search(query, limit, offset)
        customers = {c.id: c for c in self._customers.find_many({order.customer_id for order in page.items})}
        vehicles = {v.id: v for v in self._vehicles.find_many({order.vehicle_id for order in page.items})}
        items = [OrderSummary(order, customers[order.customer_id], vehicles[order.vehicle_id]) for order in page.items]
        return Page(items=items, total=page.total)


class GetOrder:
    def __init__(self, orders: OrderRepository, details: OrderDetails) -> None:
        self._orders = orders
        self._details = details

    def __call__(self, order_id: UUID) -> OrderDetail:
        order = self._orders.get(order_id)
        if order is None:
            raise OrderNotFoundError
        return self._details(order)


def _open_order_for_update(orders: OrderRepository, order_id: UUID) -> ServiceOrder:
    """The order, locked until the transaction ends, once it is known that it can still be edited.

    The lock makes two changes to the detail of one order (its inventory, its damage marks) wait
    for each other.
    """
    order = orders.get_for_update(order_id)
    if order is None:
        raise OrderNotFoundError
    order.ensure_editable()
    return order


class UpdateOrder:
    """Changes the reception fields. The status, the customer, the vehicle and the folio are not edited here."""

    def __init__(self, uow: UnitOfWork, orders: OrderRepository, details: OrderDetails, audit: AuditTrail) -> None:
        self._uow = uow
        self._orders = orders
        self._details = details
        self._audit = audit

    def __call__(self, actor_id: UUID, order_id: UUID, command: UpdateOrderCommand) -> OrderDetail:
        with self._uow:
            current = _open_order_for_update(self._orders, order_id)
            received_at = current.received_at
            updated = replace(
                current,
                promised_at=changed(
                    command.promised_at, current.promised_at, lambda moment: normalize_promised_at(moment, received_at)
                ),
                odometer_km=changed(command.odometer_km, current.odometer_km, normalize_odometer),
                fuel_level=changed(command.fuel_level, current.fuel_level, normalize_fuel_level),
                tower=changed(command.tower, current.tower, normalize_tower),
                color_tag=changed(command.color_tag, current.color_tag, normalize_color_tag),
                notify_phone=changed(command.notify_phone, current.notify_phone, normalize_optional_phone),
                notes=changed(command.notes, current.notes, normalize_notes),
            )
            if updated != current:
                self._orders.update(updated)
                self._audit.record(
                    actor_id=actor_id,
                    action=AuditAction.UPDATE,
                    entity_type=AUDIT_ENTITY,
                    entity_id=order_id,
                    before=current.audit_snapshot(),
                    after=updated.audit_snapshot(),
                    order_id=order_id,
                )
                self._uow.commit()
        return self._details(updated)


class ReplaceInventory:
    """Stores the whole inventory of an order at once: what is not sent is no longer part of it."""

    def __init__(
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        catalog: InventoryCatalog,
        details: OrderDetails,
        audit: AuditTrail,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._catalog = catalog
        self._details = details
        self._audit = audit

    def __call__(self, actor_id: UUID, order_id: UUID, answers: Sequence[InventoryAnswer]) -> OrderDetail:
        with self._uow:
            order = _open_order_for_update(self._orders, order_id)
            items = build_inventory(order_id, answers, self._catalog.list_active())
            before = inventory_snapshot(self._orders.inventory(order_id))
            after = inventory_snapshot(items)
            if after != before:
                self._orders.replace_inventory(order_id, items)
                self._audit.record(
                    actor_id=actor_id,
                    action=AuditAction.UPDATE,
                    entity_type=INVENTORY_AUDIT_ENTITY,
                    entity_id=order_id,
                    before=before,
                    after=after,
                    order_id=order_id,
                )
                self._uow.commit()
        return self._details(order)


def _mark_of(orders: OrderRepository, order_id: UUID, mark_id: UUID) -> DamageMark:
    mark = orders.get_damage_mark(order_id, mark_id)
    if mark is None:
        raise DamageMarkNotFoundError
    return mark


class AddDamageMark:
    """Marks on the diagram a damage the vehicle already has."""

    def __init__(self, uow: UnitOfWork, orders: OrderRepository, audit: AuditTrail, clock: Clock = utc_now) -> None:
        self._uow = uow
        self._orders = orders
        self._audit = audit
        self._clock = clock

    def __call__(self, actor_id: UUID, order_id: UUID, command: AddDamageMarkCommand) -> DamageMark:
        mark = DamageMark(
            id=uuid4(),
            order_id=order_id,
            view=command.view,
            x=normalize_coordinate(command.x),
            y=normalize_coordinate(command.y),
            damage_type=command.damage_type,
            note=given(command.note, normalize_damage_note),
            created_at=self._clock(),
        )
        with self._uow:
            _open_order_for_update(self._orders, order_id)
            # Counted under the lock: two marks added at the same time cannot both take the last place.
            ensure_room_for_another_mark(self._orders.count_damage_marks(order_id))
            self._orders.add_damage_mark(mark)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CREATE,
                entity_type=DAMAGE_MARK_AUDIT_ENTITY,
                entity_id=mark.id,
                after=mark.audit_snapshot(),
                order_id=order_id,
            )
            self._uow.commit()
        return mark


class UpdateDamageMark:
    """Corrects the kind of damage or the note of a mark. Its view and its position are not edited."""

    def __init__(self, uow: UnitOfWork, orders: OrderRepository, audit: AuditTrail) -> None:
        self._uow = uow
        self._orders = orders
        self._audit = audit

    def __call__(self, actor_id: UUID, order_id: UUID, mark_id: UUID, command: UpdateDamageMarkCommand) -> DamageMark:
        with self._uow:
            _open_order_for_update(self._orders, order_id)
            current = _mark_of(self._orders, order_id, mark_id)
            updated = replace(
                current,
                damage_type=command.damage_type or current.damage_type,
                note=changed(command.note, current.note, normalize_damage_note),
            )
            if updated != current:
                self._orders.update_damage_mark(updated)
                self._audit.record(
                    actor_id=actor_id,
                    action=AuditAction.UPDATE,
                    entity_type=DAMAGE_MARK_AUDIT_ENTITY,
                    entity_id=mark_id,
                    before=current.audit_snapshot(),
                    after=updated.audit_snapshot(),
                    order_id=order_id,
                )
                self._uow.commit()
        return updated


class RemoveDamageMark:
    """Takes a mark off the diagram. What it was stays in the audit trail."""

    def __init__(self, uow: UnitOfWork, orders: OrderRepository, audit: AuditTrail) -> None:
        self._uow = uow
        self._orders = orders
        self._audit = audit

    def __call__(self, actor_id: UUID, order_id: UUID, mark_id: UUID) -> None:
        with self._uow:
            _open_order_for_update(self._orders, order_id)
            mark = _mark_of(self._orders, order_id, mark_id)
            self._orders.remove_damage_mark(mark_id)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.DELETE,
                entity_type=DAMAGE_MARK_AUDIT_ENTITY,
                entity_id=mark_id,
                before=mark.audit_snapshot(),
                order_id=order_id,
            )
            self._uow.commit()


class ListInventoryConcepts:
    def __init__(self, catalog: InventoryCatalog) -> None:
        self._catalog = catalog

    def __call__(self) -> list[InventoryConcept]:
        return self._catalog.list_active()
