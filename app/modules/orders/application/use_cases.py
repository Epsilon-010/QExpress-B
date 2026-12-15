"""Use cases of the service order: reception, inventory, damage diagram, requested work, status,
notices to the customer and payments.

Admin and staff reach all of them.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditAction
from app.modules.orders.application.parties import PartiesLookup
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
    NotificationNotFoundError,
    OrderNotFoundError,
    PaymentNotFoundError,
    VehicleAlreadyReceivedError,
    VehicleOfAnotherCustomerError,
    WorkItemNotFoundError,
)
from app.modules.orders.domain.inventory import (
    INVENTORY_AUDIT_ENTITY,
    InventoryAnswer,
    InventoryConcept,
    InventoryItem,
    build_inventory,
    inventory_snapshot,
)
from app.modules.orders.domain.notification import (
    NOTIFICATION_AUDIT_ENTITY,
    NotificationChannel,
    OrderNotification,
    StorageCharge,
    ensure_room_for_another_notice,
    first_notice_date,
    normalize_notified_at,
    storage_charge,
    storage_end,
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
    status_note,
)
from app.modules.orders.domain.parties import CustomerRecord, VehicleRecord
from app.modules.orders.domain.payment import (
    PAYMENT_AUDIT_ENTITY,
    Balance,
    Payment,
    PaymentMethod,
    ensure_room_for_another_payment,
    ensure_within_debt,
    normalize_amount,
    normalize_paid_at,
    normalize_payment_method,
)
from app.modules.orders.domain.ports import (
    CustomerDirectory,
    InventoryCatalog,
    OrderRepository,
    UserDirectory,
    VehicleDirectory,
    WorkerDirectory,
)
from app.modules.orders.domain.reception import ensure_reception_fits
from app.modules.orders.domain.tracking import SharedLink, TrackingLink, new_tracking_token
from app.modules.orders.domain.work import (
    WORK_ITEM_AUDIT_ENTITY,
    WorkItem,
    WorkKind,
    WorkStatus,
    WorkTotals,
    ensure_room_for_another_work_item,
    ensure_work_is_over,
    normalize_quantity,
    normalize_unit_price,
    normalize_work_description,
)
from app.modules.vehicles.domain.errors import VehicleNotFoundError
from app.modules.vehicles.domain.vehicle import VehicleSearch
from app.shared.application.fields import changed, given
from app.shared.application.unit_of_work import UnitOfWork
from app.shared.domain.clock import Clock, utc_now
from app.shared.domain.pagination import Page
from app.shared.domain.phone import normalize_optional_phone, normalize_phone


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
    payment_method: str | None = None


@dataclass(frozen=True)
class UpdateOrderCommand:
    """`None` leaves a field as it is; blank text clears the fuel level, the payment method and the text fields."""

    received_at: datetime | None = None
    promised_at: datetime | None = None
    odometer_km: int | None = None
    fuel_level: str | None = None
    tower: str | None = None
    color_tag: str | None = None
    notify_phone: str | None = None
    notes: str | None = None
    payment_method: str | None = None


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


class Unchanged(Enum):
    """The value of an update field that was not sent, where `None` already means "clear it"."""

    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class AddWorkItemCommand:
    kind: WorkKind
    description: str
    unit_price_cents: int
    quantity: int = 1
    worker_id: UUID | None = None


@dataclass(frozen=True)
class UpdateWorkItemCommand:
    """`None` leaves a field as it is, except for the worker: `None` takes the worker off the item."""

    kind: WorkKind | None = None
    description: str | None = None
    quantity: int | None = None
    unit_price_cents: int | None = None
    worker_id: UUID | Unchanged | None = Unchanged.UNCHANGED


@dataclass(frozen=True)
class RecordNotificationCommand:
    """The phone is the one of the order, or the customer's, when it is not given; the date is now."""

    channel: NotificationChannel
    phone: str | None = None
    notified_at: datetime | None = None


@dataclass(frozen=True)
class AddPaymentCommand:
    """The date is now when it is not given. `request_id` makes it safe to send the same payment again."""

    method: PaymentMethod
    amount_cents: int
    paid_at: datetime | None = None
    request_id: UUID | None = None


@dataclass(frozen=True)
class WorkLine:
    """A work item with the name of who does it."""

    item: WorkItem
    worker_name: str | None


@dataclass(frozen=True)
class OrderSummary:
    """A row of the listing."""

    order: ServiceOrder
    customer: CustomerRecord
    vehicle: VehicleRecord


@dataclass(frozen=True)
class TimelineStep:
    change: StatusChange
    changed_by_name: str


@dataclass(frozen=True)
class NotificationLine:
    notification: OrderNotification
    notified_by_name: str


@dataclass(frozen=True)
class PaymentLine:
    payment: Payment
    received_by_name: str


@dataclass(frozen=True)
class OrderDetail:
    """An order with everything its screen shows."""

    order: ServiceOrder
    customer: CustomerRecord
    vehicle: VehicleRecord
    advisor_name: str
    inventory: list[InventoryItem]
    damage_marks: list[DamageMark]
    work_items: list[WorkLine]
    totals: WorkTotals
    history: list[TimelineStep]
    notifications: list[NotificationLine]
    storage: StorageCharge
    payments: list[PaymentLine]
    balance: Balance
    tracking_link: SharedLink | None


def _work_lines(workers: WorkerDirectory, items: Sequence[WorkItem]) -> list[WorkLine]:
    """The items with the name of their worker, who may have been deactivated since it was assigned."""
    assigned = {item.worker_id for item in items if item.worker_id is not None}
    names = {worker.id: worker.name for worker in workers.find_many(assigned)}
    return [WorkLine(item, None if item.worker_id is None else names[item.worker_id]) for item in items]


class OrderDetails:
    """Completes an order with its customer, vehicle, advisor, inventory, damage marks, work, timeline,
    notices, payments, what is owed and the link of the customer, which starts with `public_url`.
    The storage of a vehicle still in the workshop counts up to now.
    """

    def __init__(  # noqa: PLR0913, PLR0917 - one collaborator per thing an order shows
        self,
        orders: OrderRepository,
        customers: CustomerDirectory,
        vehicles: VehicleDirectory,
        users: UserDirectory,
        workers: WorkerDirectory,
        clock: Clock = utc_now,
        *,
        public_url: str,
    ) -> None:
        self._orders = orders
        self._parties = PartiesLookup(customers, vehicles)
        self._users = users
        self._workers = workers
        self._clock = clock
        self._public_url = public_url

    def _user_name(self, user_id: UUID) -> str:
        user = self._users.find_by_id(user_id)
        assert user is not None, "a user that acted on an order cannot be deleted"
        return user.name

    def _storage(
        self, order: ServiceOrder, notices: Sequence[OrderNotification], history: Sequence[StatusChange]
    ) -> StorageCharge:
        return storage_charge(first_notice_date(notices), storage_end(order, history, self._clock()))

    @staticmethod
    def _balance(
        order: ServiceOrder, totals: WorkTotals, storage: StorageCharge, payments: Sequence[Payment]
    ) -> Balance:
        if not order.is_charged:
            return Balance.of(0, 0, payments)
        return Balance.of(totals.total_cents, storage.fee_cents, payments)

    def closed(self, order: ServiceOrder) -> ServiceOrder:
        """The order just closed, keeping the customer and the vehicle it shows today."""
        return replace(order, closed_with=self._parties.of(order))

    def balance(self, order: ServiceOrder) -> Balance:
        """What the order costs and what was paid, as its detail shows it."""
        storage = self._storage(order, self._orders.notifications(order.id), self._orders.status_history(order.id))
        totals = WorkTotals.of(self._orders.work_items(order.id))
        return self._balance(order, totals, storage, self._orders.payments(order.id))

    def __call__(self, order: ServiceOrder) -> OrderDetail:
        parties = self._parties.of(order)
        vehicle = parties.vehicle
        history = self._orders.status_history(order.id)
        work = self._orders.work_items(order.id)
        notices = self._orders.notifications(order.id)
        payments = self._orders.payments(order.id)
        acted = {
            order.advisor_id,
            *(change.changed_by for change in history),
            *(notice.notified_by for notice in notices),
            *(payment.received_by for payment in payments),
        }
        names = {user_id: self._user_name(user_id) for user_id in acted}
        totals = WorkTotals.of(work)
        storage = self._storage(order, notices, history)
        return OrderDetail(
            order=order,
            customer=parties.customer,
            vehicle=vehicle,
            advisor_name=names[order.advisor_id],
            inventory=self._orders.inventory(order.id),
            damage_marks=self._orders.damage_marks(order.id),
            work_items=_work_lines(self._workers, work),
            totals=totals,
            history=[TimelineStep(change, names[change.changed_by]) for change in history],
            notifications=[NotificationLine(notice, names[notice.notified_by]) for notice in notices],
            storage=storage,
            payments=[PaymentLine(payment, names[payment.received_by]) for payment in payments],
            balance=self._balance(order, totals, storage, payments),
            tracking_link=given(
                order.tracking,
                lambda link: SharedLink.of(link, self._public_url, f"{vehicle.brand} {vehicle.model}"),
            ),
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

    def _ensure_can_be_received(self, customer_id: UUID, vehicle_id: UUID) -> None:
        """The vehicle is the customer's and is not in the workshop already.

        Its row stays locked until the order is stored, so a change of owner and another order for it
        wait and then see this one. The vehicle is always locked before the folio, and nobody who
        holds the folio or a customer asks for a vehicle: no two requests can wait for each other.
        """
        self._customers.ensure_exists(customer_id)
        vehicle = self._vehicles.find_for_update(vehicle_id)
        if vehicle is None:
            raise VehicleNotFoundError
        if vehicle.customer_id != customer_id:
            raise VehicleOfAnotherCustomerError
        if self._orders.has_open_order(vehicle_id):
            raise VehicleAlreadyReceivedError

    def __call__(self, actor_id: UUID, command: CreateOrderCommand) -> OrderDetail:
        """Receive a vehicle: the signed-in user is the advisor and the order starts as received."""
        now = self._clock()
        received_at = now if command.received_at is None else normalize_received_at(command.received_at, now)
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
            payment_method=given(command.payment_method, normalize_payment_method),
            created_at=now,
        )
        with self._uow:
            self._ensure_can_be_received(draft.customer_id, draft.vehicle_id)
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
        self._parties = PartiesLookup(customers, vehicles)

    def _match(self, search: OrderSearch | None) -> OrderMatch | None:
        if search is None:
            return None
        written = VehicleSearch.parse(search.text)
        return OrderMatch(
            folio_number=search.folio_number,
            customer_ids=frozenset(self._customers.ids_named(search.text)),
            vehicle_ids=frozenset(self._vehicles.ids_with_plates(search.text)),
            name=search.text,
            plates=written.code if written else None,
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
        """`q` is a folio, part of the customer's name or part of the plates, as the listing shows them."""
        query = OrderQuery(
            status=status, customer_id=customer_id, vehicle_id=vehicle_id, match=self._match(OrderSearch.parse(q))
        )
        page = self._orders.search(query, limit, offset)
        parties = self._parties.of_many(page.items)
        items = [OrderSummary(order, parties[order.id].customer, parties[order.id].vehicle) for order in page.items]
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


def _order_for_update(orders: OrderRepository, order_id: UUID) -> ServiceOrder:
    """The order, locked until the transaction ends, whatever its status.

    The lock makes two changes to one order (its status, its notices, its payments and its detail)
    wait for each other.
    """
    order = orders.get_for_update(order_id)
    if order is None:
        raise OrderNotFoundError
    return order


def _open_order_for_update(orders: OrderRepository, order_id: UUID) -> ServiceOrder:
    """The order, locked until the transaction ends, once it is known that it can still be edited."""
    order = _order_for_update(orders, order_id)
    order.ensure_editable()
    return order


class UpdateOrder:
    """Changes the reception fields. The status, the customer, the vehicle and the folio are not edited here."""

    def __init__(
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        details: OrderDetails,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._details = details
        self._audit = audit
        self._clock = clock

    def _received_at(self, current: ServiceOrder, moment: datetime | None) -> datetime:
        """The reception date of the order once updated; the one it has is not questioned when it comes back."""
        if moment is None or moment == current.received_at:
            return current.received_at
        received_at = normalize_received_at(moment, self._clock())
        ensure_reception_fits(
            received_at,
            self._orders.status_history(current.id),
            self._orders.notifications(current.id),
            self._orders.payments(current.id),
        )
        return received_at

    def __call__(self, actor_id: UUID, order_id: UUID, command: UpdateOrderCommand) -> OrderDetail:
        with self._uow:
            current = _open_order_for_update(self._orders, order_id)
            received_at = self._received_at(current, command.received_at)
            promised_at = current.promised_at if command.promised_at is None else command.promised_at
            updated = replace(
                current,
                received_at=received_at,
                # Checked again when only the reception moves: the promise already made has to stay after it.
                promised_at=given(promised_at, lambda moment: normalize_promised_at(moment, received_at)),
                odometer_km=changed(command.odometer_km, current.odometer_km, normalize_odometer),
                fuel_level=changed(command.fuel_level, current.fuel_level, normalize_fuel_level),
                tower=changed(command.tower, current.tower, normalize_tower),
                color_tag=changed(command.color_tag, current.color_tag, normalize_color_tag),
                notify_phone=changed(command.notify_phone, current.notify_phone, normalize_optional_phone),
                notes=changed(command.notes, current.notes, normalize_notes),
                payment_method=changed(command.payment_method, current.payment_method, normalize_payment_method),
            )
            if updated != current:
                self._orders.update(updated)
                if updated.received_at != current.received_at:
                    self._orders.redate_reception_step(updated)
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
    """Stores the whole inventory of an order at once: what is not sent is no longer part of it.

    The answers about concepts out of use stay as they are: nobody can send them nor see them to say so.
    """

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
            active = self._catalog.list_active()
            stored = self._orders.inventory(order_id)
            in_use = {concept.id for concept in active}
            items = build_inventory(order_id, answers, active)
            items += [item for item in stored if item.concept_id not in in_use]
            before = inventory_snapshot(stored)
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


def _work_item_of(orders: OrderRepository, order_id: UUID, item_id: UUID) -> WorkItem:
    item = orders.get_work_item(order_id, item_id)
    if item is None:
        raise WorkItemNotFoundError
    return item


class AddWorkItem:
    """Adds a line to the requested work of an order: labor, a part or work done in another workshop."""

    def __init__(
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        workers: WorkerDirectory,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._workers = workers
        self._audit = audit
        self._clock = clock

    def __call__(self, actor_id: UUID, order_id: UUID, command: AddWorkItemCommand) -> WorkLine:
        draft = WorkItem(
            id=uuid4(),
            order_id=order_id,
            kind=command.kind,
            description=normalize_work_description(command.description),
            quantity=normalize_quantity(command.quantity),
            unit_price_cents=normalize_unit_price(command.unit_price_cents),
            status=WorkStatus.PENDING,
            worker_id=command.worker_id,
            position=0,
            cancel_reason=None,
            created_at=self._clock(),
        )
        with self._uow:
            _open_order_for_update(self._orders, order_id)
            # Counted under the lock: two items added at the same time cannot both take the last
            # place nor the same position. Items are never deleted, so the count is the last position.
            held = self._orders.count_work_items(order_id)
            ensure_room_for_another_work_item(held)
            if draft.worker_id is not None:
                self._workers.assignable(draft.worker_id)
            item = replace(draft, position=held + 1)
            self._orders.add_work_item(item)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CREATE,
                entity_type=WORK_ITEM_AUDIT_ENTITY,
                entity_id=item.id,
                after=item.audit_snapshot(),
                order_id=order_id,
            )
            self._uow.commit()
        [line] = _work_lines(self._workers, [item])
        return line


class UpdateWorkItem:
    """Corrects a work item that is not finished nor cancelled, or changes who does it.

    Its status is not edited here. A change of worker alone is audited as an assignment.
    """

    def __init__(self, uow: UnitOfWork, orders: OrderRepository, workers: WorkerDirectory, audit: AuditTrail) -> None:
        self._uow = uow
        self._orders = orders
        self._workers = workers
        self._audit = audit

    def __call__(self, actor_id: UUID, order_id: UUID, item_id: UUID, command: UpdateWorkItemCommand) -> WorkLine:
        with self._uow:
            _open_order_for_update(self._orders, order_id)
            current = _work_item_of(self._orders, order_id, item_id)
            current.ensure_editable()
            edited = replace(
                current,
                kind=command.kind or current.kind,
                description=changed(command.description, current.description, normalize_work_description),
                quantity=changed(command.quantity, current.quantity, normalize_quantity),
                unit_price_cents=changed(command.unit_price_cents, current.unit_price_cents, normalize_unit_price),
            )
            worker_id = current.worker_id if command.worker_id is Unchanged.UNCHANGED else command.worker_id
            updated = replace(edited, worker_id=worker_id)
            if updated != current:
                # A worker deactivated after being assigned stays: only a new one has to be active.
                if updated.worker_id is not None and updated.worker_id != current.worker_id:
                    self._workers.assignable(updated.worker_id)
                self._orders.update_work_item(updated)
                self._audit.record(
                    actor_id=actor_id,
                    action=AuditAction.ASSIGN if edited == current else AuditAction.UPDATE,
                    entity_type=WORK_ITEM_AUDIT_ENTITY,
                    entity_id=item_id,
                    before=current.audit_snapshot(),
                    after=updated.audit_snapshot(),
                    order_id=order_id,
                )
                self._uow.commit()
        [line] = _work_lines(self._workers, [updated])
        return line


class ChangeWorkItemStatus:
    """Moves a work item forward, reopens a finished one, or cancels it with a reason. Nothing is deleted."""

    def __init__(self, uow: UnitOfWork, orders: OrderRepository, workers: WorkerDirectory, audit: AuditTrail) -> None:
        self._uow = uow
        self._orders = orders
        self._workers = workers
        self._audit = audit

    def __call__(
        self, actor_id: UUID, order_id: UUID, item_id: UUID, status: WorkStatus, reason: str | None = None
    ) -> WorkLine:
        with self._uow:
            _open_order_for_update(self._orders, order_id)
            current = _work_item_of(self._orders, order_id, item_id)
            moved = current.moved_to(status, reason)
            self._orders.update_work_item(moved)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CANCEL if moved.status is WorkStatus.CANCELLED else AuditAction.STATUS_CHANGE,
                entity_type=WORK_ITEM_AUDIT_ENTITY,
                entity_id=item_id,
                before=current.audit_snapshot(),
                after=moved.audit_snapshot(),
                order_id=order_id,
            )
            self._uow.commit()
        [line] = _work_lines(self._workers, [moved])
        return line


def _store_move(  # noqa: PLR0913 - keyword-only description of one step of the timeline
    orders: OrderRepository,
    audit: AuditTrail,
    *,
    actor_id: UUID,
    current: ServiceOrder,
    moved: ServiceOrder,
    at: datetime,
    note: str | None = None,
) -> None:
    """Save the new status of an order with its step of the timeline and its audit entry."""
    orders.update_status(moved)
    orders.add_status_change(
        StatusChange(
            id=uuid4(),
            order_id=moved.id,
            from_status=current.status,
            to_status=moved.status,
            changed_by=actor_id,
            changed_at=at,
            note=note,
        )
    )
    audit.record(
        actor_id=actor_id,
        action=AuditAction.CANCEL if moved.status is OrderStatus.CANCELLED else AuditAction.STATUS_CHANGE,
        entity_type=AUDIT_ENTITY,
        entity_id=moved.id,
        before=current.audit_snapshot(),
        # The note lives in the timeline, not in the order; the trail keeps it next to the move.
        after=moved.audit_snapshot() | {"note": note},
        order_id=moved.id,
    )


class ChangeOrderStatus:
    """Moves an order between the statuses of the workshop, delivers it or cancels it with a reason.

    `notified` is not reached here: recording a notice takes a finished order there. An order that is
    closed keeps its customer and its vehicle as they are at that moment.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        details: OrderDetails,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._details = details
        self._audit = audit
        self._clock = clock

    def __call__(self, actor_id: UUID, order_id: UUID, status: OrderStatus, note: str | None = None) -> OrderDetail:
        with self._uow:
            # Read under the lock: of two moves asked at the same time, the second sees the first.
            current = _order_for_update(self._orders, order_id)
            now = self._clock()
            moved = current.moved_to(status, now)
            if moved.status is OrderStatus.DELIVERED:
                ensure_work_is_over(self._orders.work_items(order_id))
            if moved.is_closed:
                moved = self._details.closed(moved)
            _store_move(
                self._orders,
                self._audit,
                actor_id=actor_id,
                current=current,
                moved=moved,
                at=now,
                note=status_note(status, note),
            )
            self._uow.commit()
        return self._details(moved)


class RecordNotification:
    """Writes down that the customer was told the vehicle is ready. The first notice of a finished
    order takes it to `notified` and starts the free days of storage.
    """

    def __init__(  # noqa: PLR0913, PLR0917 - one collaborator per thing a notice touches
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        customers: CustomerDirectory,
        details: OrderDetails,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._customers = customers
        self._details = details
        self._audit = audit
        self._clock = clock

    def _phone(self, order: ServiceOrder, given_phone: str | None) -> str:
        if given_phone is not None:
            return normalize_phone(given_phone)
        if order.notify_phone is not None:
            return order.notify_phone
        [customer] = self._customers.find_many([order.customer_id])
        return customer.phone

    def __call__(self, actor_id: UUID, order_id: UUID, command: RecordNotificationCommand) -> OrderDetail:
        with self._uow:
            current = _order_for_update(self._orders, order_id)
            notified = current.notified()
            now = self._clock()
            notified_at = normalize_notified_at(command.notified_at or now, current.received_at, now)
            # Counted under the lock: two notices recorded at the same time cannot both take the last place.
            ensure_room_for_another_notice(self._orders.count_notifications(order_id))
            notification = OrderNotification(
                id=uuid4(),
                order_id=order_id,
                channel=command.channel,
                phone=self._phone(current, command.phone),
                notified_at=notified_at,
                notified_by=actor_id,
                created_at=now,
            )
            self._orders.add_notification(notification)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CREATE,
                entity_type=NOTIFICATION_AUDIT_ENTITY,
                entity_id=notification.id,
                after=notification.audit_snapshot(),
                order_id=order_id,
            )
            if notified != current:
                _store_move(self._orders, self._audit, actor_id=actor_id, current=current, moved=notified, at=now)
            self._uow.commit()
        return self._details(notified)


def _notification_of(orders: OrderRepository, order_id: UUID, notification_id: UUID) -> OrderNotification:
    notification = orders.get_notification(order_id, notification_id)
    if notification is None:
        raise NotificationNotFoundError
    return notification


class CancelNotification:
    """Cancels a notice written down by mistake, in any status of its order. Nothing is deleted.

    Without any other notice a notified order is only finished again, and no storage is charged.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        details: OrderDetails,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._details = details
        self._audit = audit
        self._clock = clock

    def __call__(self, actor_id: UUID, order_id: UUID, notification_id: UUID, reason: str) -> OrderDetail:
        with self._uow:
            # Read under the lock: of two cancellations asked at the same time, the second sees the first.
            order = _order_for_update(self._orders, order_id)
            current = _notification_of(self._orders, order_id, notification_id)
            now = self._clock()
            cancelled = current.cancelled(reason, now)
            self._orders.update_notification(cancelled)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CANCEL,
                entity_type=NOTIFICATION_AUDIT_ENTITY,
                entity_id=notification_id,
                before=current.audit_snapshot(),
                after=cancelled.audit_snapshot(),
                order_id=order_id,
            )
            told = first_notice_date(self._orders.notifications(order_id)) is not None
            moved = order if told else order.without_notices()
            if moved != order:
                _store_move(self._orders, self._audit, actor_id=actor_id, current=order, moved=moved, at=now)
            self._uow.commit()
        return self._details(moved)


def _payment_of(orders: OrderRepository, order_id: UUID, payment_id: UUID) -> Payment:
    payment = orders.get_payment(order_id, payment_id)
    if payment is None:
        raise PaymentNotFoundError
    return payment


class AddPayment:
    """Receives money for an order that is not cancelled, delivered ones included.

    Once the work is finished it takes no more than what is owed; before that, an advance of any amount.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        details: OrderDetails,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._details = details
        self._audit = audit
        self._clock = clock

    def _was_taken(self, order_id: UUID, command: AddPaymentCommand) -> bool:
        """Whether that same request already made its payment. Asked under the lock of the order."""
        taken = given(command.request_id, self._orders.find_payment_by_request)
        if taken is None:
            return False
        taken.ensure_same_request(order_id, command.method, command.amount_cents, command.paid_at)
        return True

    def __call__(self, actor_id: UUID, order_id: UUID, command: AddPaymentCommand) -> OrderDetail:
        amount_cents = normalize_amount(command.amount_cents)
        with self._uow:
            order = _order_for_update(self._orders, order_id)
            # Before anything about the order: a repeated request succeeds even if paying is over by now.
            if self._was_taken(order_id, command):
                return self._details(order)
            order.ensure_takes_payments()
            now = self._clock()
            paid_at = normalize_paid_at(command.paid_at or now, order.received_at, now)
            if order.has_final_price:
                ensure_within_debt(amount_cents, self._details.balance(order).due_cents)
            # Counted under the lock: two payments taken at the same time cannot both take the last place.
            ensure_room_for_another_payment(self._orders.count_payments(order_id))
            payment = Payment(
                id=uuid4(),
                order_id=order_id,
                method=command.method,
                amount_cents=amount_cents,
                paid_at=paid_at,
                received_by=actor_id,
                cancelled_at=None,
                cancel_reason=None,
                created_at=now,
                request_id=command.request_id,
            )
            self._orders.add_payment(payment)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CREATE,
                entity_type=PAYMENT_AUDIT_ENTITY,
                entity_id=payment.id,
                after=payment.audit_snapshot(),
                order_id=order_id,
            )
            self._uow.commit()
        return self._details(order)


class CancelPayment:
    """Cancels a payment written down by mistake, in any status of its order. Nothing is deleted."""

    def __init__(
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        details: OrderDetails,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._details = details
        self._audit = audit
        self._clock = clock

    def __call__(self, actor_id: UUID, order_id: UUID, payment_id: UUID, reason: str) -> OrderDetail:
        with self._uow:
            # Read under the lock: of two cancellations asked at the same time, the second sees the first.
            order = _order_for_update(self._orders, order_id)
            current = _payment_of(self._orders, order_id, payment_id)
            cancelled = current.cancelled(reason, self._clock())
            self._orders.update_payment(cancelled)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CANCEL,
                entity_type=PAYMENT_AUDIT_ENTITY,
                entity_id=payment_id,
                before=current.audit_snapshot(),
                after=cancelled.audit_snapshot(),
                order_id=order_id,
            )
            self._uow.commit()
        return self._details(order)


class ListInventoryConcepts:
    def __init__(self, catalog: InventoryCatalog) -> None:
        self._catalog = catalog

    def __call__(self) -> list[InventoryConcept]:
        return self._catalog.list_active()


class OrderLookup:
    """Read access other modules use to refer to an order and to its inventory (the audit module, for names)."""

    def __init__(self, orders: OrderRepository, catalog: InventoryCatalog) -> None:
        self._orders = orders
        self._catalog = catalog

    def folio_numbers(self, order_ids: Collection[UUID]) -> Mapping[UUID, int]:
        return self._orders.folio_numbers(order_ids)

    def concept_names(self, concept_ids: Collection[UUID]) -> Mapping[UUID, str]:
        return self._catalog.names(concept_ids)


class GenerateTrackingLink:
    """Gives the order a new private link; the one it had stops working.

    Any order takes one, also a closed one: replacing the link is how a shared one is withdrawn.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        orders: OrderRepository,
        details: OrderDetails,
        audit: AuditTrail,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._orders = orders
        self._details = details
        self._audit = audit
        self._clock = clock

    def __call__(self, actor_id: UUID, order_id: UUID) -> OrderDetail:
        with self._uow:
            current = _order_for_update(self._orders, order_id)
            updated = replace(current, tracking=TrackingLink(token=new_tracking_token(), created_at=self._clock()))
            self._orders.save_tracking_link(updated)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.UPDATE,
                entity_type=AUDIT_ENTITY,
                entity_id=order_id,
                before=current.tracking_snapshot(),
                after=updated.tracking_snapshot(),
                order_id=order_id,
            )
            self._uow.commit()
        return self._details(updated)
