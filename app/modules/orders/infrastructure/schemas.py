"""HTTP shapes of a service order. Customer and vehicle travel as ids in and as summaries out."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, Field, StrictBool

from app.modules.customers.infrastructure.schemas import CustomerCreate
from app.modules.orders.application.opening import Reception
from app.modules.orders.application.receive_vehicle import ReceiveVehicleCommand
from app.modules.orders.application.use_cases import (
    AddDamageMarkCommand,
    AddPaymentCommand,
    AddWorkItemCommand,
    CreateOrderCommand,
    NotificationLine,
    OrderDetail,
    OrderSummary,
    PaymentLine,
    RecordNotificationCommand,
    TimelineStep,
    Unchanged,
    UpdateDamageMarkCommand,
    UpdateOrderCommand,
    UpdateWorkItemCommand,
    WorkLine,
)
from app.modules.orders.domain.damage import MAX_DAMAGE_NOTE_LENGTH, DamageMark, DamageType, DamageView
from app.modules.orders.domain.inventory import (
    MAX_INVENTORY_NOTE_LENGTH,
    InventoryAnswer,
    InventoryConcept,
    InventoryItem,
    Section,
    Subsection,
    ValueType,
)
from app.modules.orders.domain.notification import NotificationChannel, StorageCharge
from app.modules.orders.domain.order import (
    MAX_COLOR_TAG_LENGTH,
    MAX_NOTES_LENGTH,
    MAX_ODOMETER_KM,
    MAX_STATUS_NOTE_LENGTH,
    MAX_TOWER_LENGTH,
    FuelLevel,
    OrderStatus,
)
from app.modules.orders.domain.parties import CustomerRecord, VehicleRecord
from app.modules.orders.domain.payment import MAX_PAYMENT_CENTS, Balance, PaymentMethod
from app.modules.orders.domain.tracking import SharedLink
from app.modules.orders.domain.work import (
    MAX_CANCEL_REASON_LENGTH,
    MAX_QUANTITY,
    MAX_UNIT_PRICE_CENTS,
    MAX_WORK_DESCRIPTION_LENGTH,
    WorkKind,
    WorkStatus,
    WorkTotals,
)
from app.modules.vehicles.infrastructure.schemas import NewVehicleIn
from app.shared.domain.pagination import Page
from app.shared.infrastructure.http.fields import (
    OPTIONAL_TEXT_PATTERN,
    REQUIRED_TEXT_PATTERN,
    Input,
    OptionalPhone,
    Phone,
)

# Far more than the catalog holds; a bound keeps a request from carrying an endless list.
MAX_INVENTORY_ITEMS = 500

# A moment with its time zone. The first and the last year of the calendar are left out of the
# documented format because, moved to UTC, some of their dates do not exist; the domain rule decides.
Moment = Annotated[AwareDatetime, Field(json_schema_extra={"pattern": "^(?!0001-|9999-)"})]
OdometerKm = Annotated[int, Field(ge=0, le=MAX_ODOMETER_KM)]
# The marks of the gauge (`FuelLevel`); the empty string is how a form says "not written down".
FuelLevelText = Literal["1/4", "1/2", "3/4", "1/1", ""]
# The forms of payment (`PaymentMethod`); the empty string is how a form says "not written down".
PaymentMethodText = Literal["cash", "card", "transfer", "other", ""]
Tower = Annotated[str, Field(max_length=MAX_TOWER_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
ColorTag = Annotated[str, Field(max_length=MAX_COLOR_TAG_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
Notes = Annotated[str, Field(max_length=MAX_NOTES_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
InventoryNote = Annotated[str, Field(max_length=MAX_INVENTORY_NOTE_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
# A position along one side of a drawing of the car: 0 is one edge and 1 the opposite one.
Coordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
DamageNote = Annotated[str, Field(max_length=MAX_DAMAGE_NOTE_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]


def _json_number(value: object) -> object:
    """Refuse text and booleans where a whole number goes: `"2"` and `true` are not read as numbers.

    JSON has one kind of number, so `2.0` is the whole number 2 and is taken; `2.5` is not.
    """
    if isinstance(value, bool | str | bytes):
        raise ValueError("a number is expected")  # noqa: TRY004 - Pydantic reports a ValueError as a 422
    return value


WorkDescription = Annotated[
    str, Field(min_length=1, max_length=MAX_WORK_DESCRIPTION_LENGTH, pattern=REQUIRED_TEXT_PATTERN)
]
# The limits go first so they are part of the documented integer; the check of the raw value wraps them.
Quantity = Annotated[int, Field(ge=1, le=MAX_QUANTITY), BeforeValidator(_json_number)]
# Money in whole cents, never a fraction of one.
UnitPriceCents = Annotated[int, Field(ge=0, le=MAX_UNIT_PRICE_CENTS), BeforeValidator(_json_number)]
CancelReason = Annotated[str, Field(min_length=1, max_length=MAX_CANCEL_REASON_LENGTH, pattern=REQUIRED_TEXT_PATTERN)]
StatusNote = Annotated[str, Field(min_length=1, max_length=MAX_STATUS_NOTE_LENGTH, pattern=REQUIRED_TEXT_PATTERN)]
# Money in whole cents, never a fraction of one; a payment of nothing is no payment.
AmountCents = Annotated[int, Field(ge=1, le=MAX_PAYMENT_CENTS), BeforeValidator(_json_number)]


class ReceptionIn(Input):
    """How the vehicle arrives; what is not known yet can be written later in the order."""

    received_at: Moment | None = None
    promised_at: Moment | None = None
    odometer_km: OdometerKm | None = None
    fuel_level: FuelLevelText | None = None
    tower: Tower | None = None
    color_tag: ColorTag | None = None
    notify_phone: OptionalPhone | None = None
    notes: Notes | None = None
    payment_method: PaymentMethodText | None = None

    def to_reception(self) -> Reception:
        return Reception(
            received_at=self.received_at,
            promised_at=self.promised_at,
            odometer_km=self.odometer_km,
            fuel_level=self.fuel_level,
            tower=self.tower,
            color_tag=self.color_tag,
            notify_phone=self.notify_phone,
            notes=self.notes,
            payment_method=self.payment_method,
        )


class OrderCreate(ReceptionIn):
    """The reception of a vehicle. The advisor is the signed-in user and the folio is assigned by the system.

    `received_at` is now when missing and cannot be in the future (409); `promised_at` cannot be before
    it (409). Dates carry their time zone.
    Blank optional text is stored as no value. The vehicle has to belong to the customer and cannot have
    another order that is neither delivered nor cancelled (409).
    """

    customer_id: UUID
    vehicle_id: UUID

    def to_command(self) -> CreateOrderCommand:
        return CreateOrderCommand(customer_id=self.customer_id, vehicle_id=self.vehicle_id, **vars(self.to_reception()))


class InventoryItemIn(Input):
    """A yes/no concept takes `present` and may carry a note; a text concept takes only its `note`."""

    concept_id: UUID
    present: StrictBool | None = None
    note: InventoryNote | None = None


class OrderReceive(ReceptionIn):
    """The reception of a vehicle with whatever is not registered yet, stored together or not at all.

    `customer` and `vehicle` are the id of a registered one or the data of a new one; the rules of the
    order are the ones of `OrderCreate`. `inventory` is optional and takes the items of
    `PUT /orders/{order_id}/inventory`, with its rules (422 when one is wrong, and nothing is stored).

    `request_id` is an id the caller makes up for this reception. Sending the same request again
    answers like the first time and stores nothing else; the same id with other data, once stored, is a 409.
    """

    request_id: UUID
    customer: UUID | CustomerCreate
    vehicle: UUID | NewVehicleIn
    inventory: Annotated[list[InventoryItemIn], Field(default_factory=list, max_length=MAX_INVENTORY_ITEMS)]

    def to_command(self) -> ReceiveVehicleCommand:
        return ReceiveVehicleCommand(
            request_id=self.request_id,
            customer=self.customer if isinstance(self.customer, UUID) else self.customer.to_command(),
            vehicle=self.vehicle if isinstance(self.vehicle, UUID) else self.vehicle.to_new_vehicle(),
            reception=self.to_reception(),
            inventory=tuple(InventoryAnswer(item.concept_id, item.present, item.note) for item in self.inventory),
        )


class OrderUpdate(Input):
    """Send only the fields to change; a missing or null field is left as it is.

    An empty string clears the fuel level, the tower, the color tag, the phone to notify, the notes
    or the payment method.
    The dates and the odometer can be changed but not cleared; a promised date before the reception is
    a 409. So is a reception in the future, after the first change of status or the first notice that
    stands, or more than 30 days after a payment that stands. The first step of the timeline moves with
    the reception.
    """

    received_at: Moment | None = None
    promised_at: Moment | None = None
    odometer_km: OdometerKm | None = None
    fuel_level: FuelLevelText | None = None
    tower: Tower | None = None
    color_tag: ColorTag | None = None
    notify_phone: OptionalPhone | None = None
    notes: Notes | None = None
    payment_method: PaymentMethodText | None = None

    def to_command(self) -> UpdateOrderCommand:
        return UpdateOrderCommand(
            received_at=self.received_at,
            promised_at=self.promised_at,
            odometer_km=self.odometer_km,
            fuel_level=self.fuel_level,
            tower=self.tower,
            color_tag=self.color_tag,
            notify_phone=self.notify_phone,
            notes=self.notes,
            payment_method=self.payment_method,
        )


class OrderStatusChange(Input):
    """Among `received`, `diagnosing`, `awaiting_approval`, `in_progress` and `finished` an order
    moves to any other of them, forward or back. `delivered` is reached only from `finished` or
    `notified`, once no work item is `pending` or `in_progress` (409), and `notified` only by
    recording a notice, never here. An order that is not delivered is cancelled with a `note`,
    which is the reason. `delivered` and `cancelled` are final.

    Any move may carry a `note`. A move that is not allowed and a cancellation without note are a 409.
    """

    status: OrderStatus
    note: StatusNote | None = None


class NotificationCreate(Input):
    """A notice to the customer that the vehicle is ready; only a `finished` or `notified` order takes one (409).

    `phone` is the phone to notify of the order, or the customer's, when missing; with none of them it
    is a 409. `notified_at` is now when missing; it cannot be before the reception nor in the future
    (409). An order holds a limited number of notices, cancelled ones included (409 beyond it).
    """

    channel: NotificationChannel
    phone: Phone | None = None
    notified_at: Moment | None = None

    def to_command(self) -> RecordNotificationCommand:
        return RecordNotificationCommand(channel=self.channel, phone=self.phone, notified_at=self.notified_at)


class NotificationCancel(Input):
    """Why the notice is cancelled. A notice is cancelled once (409 after that) and never deleted."""

    reason: CancelReason


class PaymentCreate(Input):
    """Money received for the order, in whole cents. A cancelled order takes no payments (409).

    Once the order is `finished`, `notified` or `delivered` the amount cannot be more than
    `balance.due_cents` (409); before that it is an advance of any amount. `paid_at` is now when
    missing; it cannot be in the future nor more than 30 days before the reception (409). An order
    holds a limited number of payments, cancelled ones included (409 beyond it).

    `request_id` is an id the caller makes up for this payment. Sending the same request again
    answers like the first time and takes no second payment; the same id with other data, or on
    another order, is a 409.
    """

    method: PaymentMethod
    amount_cents: AmountCents
    paid_at: Moment | None = None
    request_id: UUID | None = None

    def to_command(self) -> AddPaymentCommand:
        return AddPaymentCommand(
            method=self.method, amount_cents=self.amount_cents, paid_at=self.paid_at, request_id=self.request_id
        )


class PaymentCancel(Input):
    """Why the payment is cancelled. A payment is cancelled once (409 after that) and never deleted."""

    reason: CancelReason


class NotificationOut(BaseModel):
    """`cancelled_at` and `cancel_reason` come together, only on a cancelled notice."""

    id: UUID
    channel: NotificationChannel
    phone: str
    notified_at: datetime
    notified_by: UUID
    notified_by_name: str
    cancelled_at: datetime | None
    cancel_reason: str | None

    @classmethod
    def from_domain(cls, line: NotificationLine) -> Self:
        notification = line.notification
        return cls(
            id=notification.id,
            channel=notification.channel,
            phone=notification.phone,
            notified_at=notification.notified_at,
            notified_by=notification.notified_by,
            notified_by_name=line.notified_by_name,
            cancelled_at=notification.cancelled_at,
            cancel_reason=notification.cancel_reason,
        )


class StorageOut(BaseModel):
    """The storage of a vehicle that is not picked up, computed on every read and never stored.

    `free_until` is three days after the first notice that is not cancelled (null without one). Each day that
    starts after it is charged, up to the delivery, the cancellation or, for a vehicle still in
    the workshop, now. A cancelled order shows its storage and is not charged for it: see `balance`.
    """

    free_until: datetime | None
    days_charged: int
    fee_cents: int

    @classmethod
    def from_domain(cls, storage: StorageCharge) -> Self:
        return cls(free_until=storage.free_until, days_charged=storage.days_charged, fee_cents=storage.fee_cents)


class PaymentOut(BaseModel):
    """`cancelled_at` and `cancel_reason` come together, only on a cancelled payment."""

    id: UUID
    method: PaymentMethod
    amount_cents: int
    paid_at: datetime
    received_by: UUID
    received_by_name: str
    cancelled_at: datetime | None
    cancel_reason: str | None

    @classmethod
    def from_domain(cls, line: PaymentLine) -> Self:
        payment = line.payment
        return cls(
            id=payment.id,
            method=payment.method,
            amount_cents=payment.amount_cents,
            paid_at=payment.paid_at,
            received_by=payment.received_by,
            received_by_name=line.received_by_name,
            cancelled_at=payment.cancelled_at,
            cancel_reason=payment.cancel_reason,
        )


class BalanceOut(BaseModel):
    """What the order costs and what was paid, in cents.

    `work_cents` is the total of the work, `charged_cents` adds the storage to it, `paid_cents`
    adds the payments that are not cancelled and `due_cents` is what is left: negative when the
    customer paid more. A cancelled order charges no work and no storage, so what was paid is owed back.
    """

    work_cents: int
    storage_cents: int
    charged_cents: int
    paid_cents: int
    due_cents: int

    @classmethod
    def from_domain(cls, balance: Balance) -> Self:
        return cls(
            work_cents=balance.work_cents,
            storage_cents=balance.storage_cents,
            charged_cents=balance.charged_cents,
            paid_cents=balance.paid_cents,
            due_cents=balance.due_cents,
        )


class InventoryReplace(Input):
    """The whole inventory of the order: concepts left out are no longer part of it."""

    items: Annotated[list[InventoryItemIn], Field(max_length=MAX_INVENTORY_ITEMS)]

    def to_answers(self) -> list[InventoryAnswer]:
        return [InventoryAnswer(item.concept_id, item.present, item.note) for item in self.items]


class DamageMarkCreate(Input):
    """A damage the vehicle already has, marked on one of the five views of the car.

    `x` and `y` are the position on that view, from 0 to 1, whatever the size it is drawn at.
    A blank note is stored as no note. An order holds a limited number of marks (409 beyond it).
    """

    view: DamageView
    x: Coordinate
    y: Coordinate
    damage_type: DamageType
    note: DamageNote | None = None

    def to_command(self) -> AddDamageMarkCommand:
        return AddDamageMarkCommand(view=self.view, x=self.x, y=self.y, damage_type=self.damage_type, note=self.note)


class DamageMarkUpdate(Input):
    """Send only the fields to change; a missing or null field is left as it is.

    An empty string clears the note. The view and the position of a mark are not changed: remove
    the mark and add another.
    """

    damage_type: DamageType | None = None
    note: DamageNote | None = None

    def to_command(self) -> UpdateDamageMarkCommand:
        return UpdateDamageMarkCommand(damage_type=self.damage_type, note=self.note)


class DamageMarkOut(BaseModel):
    id: UUID
    view: DamageView
    x: float
    y: float
    damage_type: DamageType
    note: str | None
    created_at: datetime

    @classmethod
    def from_domain(cls, mark: DamageMark) -> Self:
        return cls(
            id=mark.id,
            view=mark.view,
            x=mark.x,
            y=mark.y,
            damage_type=mark.damage_type,
            note=mark.note,
            created_at=mark.created_at,
        )


class WorkItemCreate(Input):
    """A line of the requested work: labor, a part or work done in another workshop.

    `unit_price_cents` is money in whole cents and `quantity` is 1 when missing. The item starts as
    `pending` in the next position of its order. `worker_id` has to be an active worker (404 when
    unknown, 409 when inactive). An order holds a limited number of items (409 beyond it).
    """

    kind: WorkKind
    description: WorkDescription
    quantity: Quantity = 1
    unit_price_cents: UnitPriceCents
    worker_id: UUID | None = None

    def to_command(self) -> AddWorkItemCommand:
        return AddWorkItemCommand(
            kind=self.kind,
            description=self.description,
            quantity=self.quantity,
            unit_price_cents=self.unit_price_cents,
            worker_id=self.worker_id,
        )


class WorkItemUpdate(Input):
    """Send only the fields to change; a missing field is left as it is.

    `worker_id` is the one field where `null` is a value: it takes the worker off the item, while
    leaving `worker_id` out keeps the worker. For the other fields `null` is the same as missing.
    The status is not changed here, and a finished or cancelled item cannot be edited (409).
    """

    kind: WorkKind | None = None
    description: WorkDescription | None = None
    quantity: Quantity | None = None
    unit_price_cents: UnitPriceCents | None = None
    worker_id: UUID | None = None

    def to_command(self) -> UpdateWorkItemCommand:
        return UpdateWorkItemCommand(
            kind=self.kind,
            description=self.description,
            quantity=self.quantity,
            unit_price_cents=self.unit_price_cents,
            worker_id=self.worker_id if "worker_id" in self.model_fields_set else Unchanged.UNCHANGED,
        )


class WorkItemStatusChange(Input):
    """Work moves forward: `pending` to `in_progress` to `done`, or `pending` straight to `done`.

    A `done` item is reopened by moving it back to `in_progress`. Any item that is not cancelled is
    cancelled with a `reason`, which only a cancellation takes; `cancelled` is final. A move that is
    not allowed, a cancellation without reason and a reason without cancellation are a 409.
    """

    status: WorkStatus
    reason: CancelReason | None = None


class WorkItemOut(BaseModel):
    """`total_cents` is `quantity` times `unit_price_cents`. `worker_name` comes with `worker_id`."""

    id: UUID
    kind: WorkKind
    description: str
    quantity: int
    unit_price_cents: int
    total_cents: int
    status: WorkStatus
    worker_id: UUID | None
    worker_name: str | None
    position: int
    cancel_reason: str | None
    created_at: datetime

    @classmethod
    def from_domain(cls, line: WorkLine) -> Self:
        item = line.item
        return cls(
            id=item.id,
            kind=item.kind,
            description=item.description,
            quantity=item.quantity,
            unit_price_cents=item.unit_price_cents,
            total_cents=item.total_cents,
            status=item.status,
            worker_id=item.worker_id,
            worker_name=line.worker_name,
            position=item.position,
            cancel_reason=item.cancel_reason,
            created_at=item.created_at,
        )


class OrderTotalsOut(BaseModel):
    """The three totals of the paper form, in cents: parts (Ref.), labor (M.O.) and other workshops (T.O.T.).

    They add the work items of each kind; cancelled items do not count. `total_cents` is their sum.
    """

    parts_cents: int
    labor_cents: int
    outsourced_cents: int
    total_cents: int

    @classmethod
    def from_domain(cls, totals: WorkTotals) -> Self:
        return cls(
            parts_cents=totals.parts_cents,
            labor_cents=totals.labor_cents,
            outsourced_cents=totals.outsourced_cents,
            total_cents=totals.total_cents,
        )


class InventoryConceptOut(BaseModel):
    id: UUID
    section: Section
    subsection: Subsection | None
    name: str
    value_type: ValueType
    position: int

    @classmethod
    def from_domain(cls, concept: InventoryConcept) -> Self:
        return cls(
            id=concept.id,
            section=concept.section,
            subsection=concept.subsection,
            name=concept.name,
            value_type=concept.value_type,
            position=concept.position,
        )


class InventoryConceptList(BaseModel):
    """The active catalog, by section and position."""

    items: list[InventoryConceptOut]
    total: int

    @classmethod
    def from_domain(cls, concepts: list[InventoryConcept]) -> Self:
        return cls(items=[InventoryConceptOut.from_domain(concept) for concept in concepts], total=len(concepts))


class CustomerSummary(BaseModel):
    """The customer of an order: as it is now while the order is open, as it was when it was closed after that."""

    id: UUID
    name: str
    phone: str | None
    address: str | None
    postal_code: str | None
    rfc: str | None

    @classmethod
    def from_domain(cls, customer: CustomerRecord) -> Self:
        return cls(
            id=customer.id,
            name=customer.name,
            phone=customer.phone,
            address=customer.address,
            postal_code=customer.postal_code,
            rfc=customer.rfc,
        )


class VehicleSummary(BaseModel):
    """The vehicle of an order: as it is now while the order is open, as it was when it was closed after that."""

    id: UUID
    brand: str
    model: str
    type: str | None
    color: str | None
    plates: str | None
    vin: str | None
    engine_number: str | None

    @classmethod
    def from_domain(cls, vehicle: VehicleRecord) -> Self:
        return cls(
            id=vehicle.id,
            brand=vehicle.brand,
            model=vehicle.model,
            type=vehicle.type,
            color=vehicle.color,
            plates=vehicle.plates,
            vin=vehicle.vin,
            engine_number=vehicle.engine_number,
        )


class InventoryItemOut(BaseModel):
    concept_id: UUID
    present: bool | None
    note: str | None

    @classmethod
    def from_domain(cls, item: InventoryItem) -> Self:
        return cls(concept_id=item.concept_id, present=item.present, note=item.note)


class StatusChangeOut(BaseModel):
    id: UUID
    from_status: OrderStatus | None
    to_status: OrderStatus
    changed_by: UUID
    changed_by_name: str
    changed_at: datetime
    note: str | None

    @classmethod
    def from_domain(cls, step: TimelineStep) -> Self:
        return cls(
            id=step.change.id,
            from_status=step.change.from_status,
            to_status=step.change.to_status,
            changed_by=step.change.changed_by,
            changed_by_name=step.changed_by_name,
            changed_at=step.change.changed_at,
            note=step.change.note,
        )


class TrackingLinkOut(BaseModel):
    """The private link of the customer: `message` is ready to send and already has the `url`."""

    url: str
    message: str
    created_at: datetime

    @classmethod
    def from_domain(cls, link: SharedLink) -> Self:
        return cls(url=link.url, message=link.message, created_at=link.created_at)


class OrderOut(BaseModel):
    """`inventory` follows the order of the catalog; `damage_marks` and `status_history` go oldest first.

    `work_items` go by `position` and `totals` adds them by kind. `notifications` and `payments` go
    oldest first; `storage` and `balance` are computed on every read. `tracking_link` is null
    until it is generated.
    """

    id: UUID
    folio_number: int
    status: OrderStatus
    customer: CustomerSummary
    vehicle: VehicleSummary
    advisor_id: UUID
    advisor_name: str
    received_at: datetime
    promised_at: datetime | None
    delivered_at: datetime | None
    odometer_km: int | None
    fuel_level: FuelLevel | None
    tower: str | None
    color_tag: str | None
    notify_phone: str | None
    notes: str | None
    inventory: list[InventoryItemOut]
    damage_marks: list[DamageMarkOut]
    work_items: list[WorkItemOut]
    totals: OrderTotalsOut
    status_history: list[StatusChangeOut]
    notifications: list[NotificationOut]
    storage: StorageOut
    payments: list[PaymentOut]
    payment_method: PaymentMethod | None
    balance: BalanceOut
    tracking_link: TrackingLinkOut | None
    created_at: datetime

    @classmethod
    def from_domain(cls, detail: OrderDetail) -> Self:
        order = detail.order
        return cls(
            id=order.id,
            folio_number=order.folio_number,
            status=order.status,
            customer=CustomerSummary.from_domain(detail.customer),
            vehicle=VehicleSummary.from_domain(detail.vehicle),
            advisor_id=order.advisor_id,
            advisor_name=detail.advisor_name,
            received_at=order.received_at,
            promised_at=order.promised_at,
            delivered_at=order.delivered_at,
            odometer_km=order.odometer_km,
            fuel_level=order.fuel_level,
            tower=order.tower,
            color_tag=order.color_tag,
            notify_phone=order.notify_phone,
            notes=order.notes,
            inventory=[InventoryItemOut.from_domain(item) for item in detail.inventory],
            damage_marks=[DamageMarkOut.from_domain(mark) for mark in detail.damage_marks],
            work_items=[WorkItemOut.from_domain(line) for line in detail.work_items],
            totals=OrderTotalsOut.from_domain(detail.totals),
            status_history=[StatusChangeOut.from_domain(step) for step in detail.history],
            notifications=[NotificationOut.from_domain(line) for line in detail.notifications],
            storage=StorageOut.from_domain(detail.storage),
            payments=[PaymentOut.from_domain(line) for line in detail.payments],
            payment_method=order.payment_method,
            balance=BalanceOut.from_domain(detail.balance),
            tracking_link=TrackingLinkOut.from_domain(detail.tracking_link) if detail.tracking_link else None,
            created_at=order.created_at,
        )


class OrderListItem(BaseModel):
    id: UUID
    folio_number: int
    status: OrderStatus
    received_at: datetime
    promised_at: datetime | None
    delivered_at: datetime | None
    customer: CustomerSummary
    vehicle: VehicleSummary

    @classmethod
    def from_domain(cls, summary: OrderSummary) -> Self:
        order = summary.order
        return cls(
            id=order.id,
            folio_number=order.folio_number,
            status=order.status,
            received_at=order.received_at,
            promised_at=order.promised_at,
            delivered_at=order.delivered_at,
            customer=CustomerSummary.from_domain(summary.customer),
            vehicle=VehicleSummary.from_domain(summary.vehicle),
        )


class OrderPage(BaseModel):
    """`total` counts every match, not only the ones in `items`; `next_cursor` is null on the last page."""

    items: list[OrderListItem]
    total: int
    next_cursor: UUID | None

    @classmethod
    def from_domain(cls, page: Page[OrderSummary]) -> Self:
        return cls(
            items=[OrderListItem.from_domain(summary) for summary in page.items],
            total=page.total,
            next_cursor=page.next_cursor,
        )
