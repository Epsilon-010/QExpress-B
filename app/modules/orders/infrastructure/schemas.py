"""HTTP shapes of a service order. Customer and vehicle travel as ids in and as summaries out."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, StrictBool

from app.modules.customers.domain.customer import Customer
from app.modules.orders.application.use_cases import (
    AddDamageMarkCommand,
    CreateOrderCommand,
    OrderDetail,
    OrderSummary,
    TimelineStep,
    UpdateDamageMarkCommand,
    UpdateOrderCommand,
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
from app.modules.orders.domain.order import (
    MAX_COLOR_TAG_LENGTH,
    MAX_NOTES_LENGTH,
    MAX_ODOMETER_KM,
    MAX_TOWER_LENGTH,
    FuelLevel,
    OrderStatus,
)
from app.modules.vehicles.domain.vehicle import Vehicle
from app.shared.domain.pagination import Page
from app.shared.infrastructure.http.fields import OPTIONAL_TEXT_PATTERN, Input, OptionalPhone

# Far more than the catalog holds; a bound keeps a request from carrying an endless list.
MAX_INVENTORY_ITEMS = 500

# A moment with its time zone. The first and the last year of the calendar are left out of the
# documented format because, moved to UTC, some of their dates do not exist; the domain rule decides.
Moment = Annotated[AwareDatetime, Field(json_schema_extra={"pattern": "^(?!0001-|9999-)"})]
OdometerKm = Annotated[int, Field(ge=0, le=MAX_ODOMETER_KM)]
# The marks of the gauge (`FuelLevel`); the empty string is how a form says "not written down".
FuelLevelText = Literal["1/4", "1/2", "3/4", "1/1", ""]
Tower = Annotated[str, Field(max_length=MAX_TOWER_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
ColorTag = Annotated[str, Field(max_length=MAX_COLOR_TAG_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
Notes = Annotated[str, Field(max_length=MAX_NOTES_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
InventoryNote = Annotated[str, Field(max_length=MAX_INVENTORY_NOTE_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
# A position along one side of a drawing of the car: 0 is one edge and 1 the opposite one.
Coordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
DamageNote = Annotated[str, Field(max_length=MAX_DAMAGE_NOTE_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]


class OrderCreate(Input):
    """The reception of a vehicle. The advisor is the signed-in user and the folio is assigned by the system.

    `received_at` is now when missing; `promised_at` cannot be before it (409). Dates carry their time zone.
    Blank optional text is stored as no value. The vehicle has to belong to the customer.
    """

    customer_id: UUID
    vehicle_id: UUID
    received_at: Moment | None = None
    promised_at: Moment | None = None
    odometer_km: OdometerKm | None = None
    fuel_level: FuelLevelText | None = None
    tower: Tower | None = None
    color_tag: ColorTag | None = None
    notify_phone: OptionalPhone | None = None
    notes: Notes | None = None

    def to_command(self) -> CreateOrderCommand:
        return CreateOrderCommand(
            customer_id=self.customer_id,
            vehicle_id=self.vehicle_id,
            received_at=self.received_at,
            promised_at=self.promised_at,
            odometer_km=self.odometer_km,
            fuel_level=self.fuel_level,
            tower=self.tower,
            color_tag=self.color_tag,
            notify_phone=self.notify_phone,
            notes=self.notes,
        )


class OrderUpdate(Input):
    """Send only the fields to change; a missing or null field is left as it is.

    An empty string clears the fuel level, the tower, the color tag, the phone to notify or the notes.
    The promised date and the odometer can be changed but not cleared; a promised date before the
    reception is a 409.
    """

    promised_at: Moment | None = None
    odometer_km: OdometerKm | None = None
    fuel_level: FuelLevelText | None = None
    tower: Tower | None = None
    color_tag: ColorTag | None = None
    notify_phone: OptionalPhone | None = None
    notes: Notes | None = None

    def to_command(self) -> UpdateOrderCommand:
        return UpdateOrderCommand(
            promised_at=self.promised_at,
            odometer_km=self.odometer_km,
            fuel_level=self.fuel_level,
            tower=self.tower,
            color_tag=self.color_tag,
            notify_phone=self.notify_phone,
            notes=self.notes,
        )


class InventoryItemIn(Input):
    """A yes/no concept takes `present` and may carry a note; a text concept takes only its `note`."""

    concept_id: UUID
    present: StrictBool | None = None
    note: InventoryNote | None = None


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
    """The active catalog, by section, subsection and position."""

    items: list[InventoryConceptOut]
    total: int

    @classmethod
    def from_domain(cls, concepts: list[InventoryConcept]) -> Self:
        return cls(items=[InventoryConceptOut.from_domain(concept) for concept in concepts], total=len(concepts))


class CustomerSummary(BaseModel):
    id: UUID
    name: str
    phone: str

    @classmethod
    def from_domain(cls, customer: Customer) -> Self:
        return cls(id=customer.id, name=customer.name, phone=customer.phone)


class VehicleSummary(BaseModel):
    id: UUID
    brand: str
    model: str
    type: str | None
    color: str | None
    plates: str | None
    vin: str | None

    @classmethod
    def from_domain(cls, vehicle: Vehicle) -> Self:
        return cls(
            id=vehicle.id,
            brand=vehicle.brand,
            model=vehicle.model,
            type=vehicle.type,
            color=vehicle.color,
            plates=vehicle.plates,
            vin=vehicle.vin,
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


class OrderOut(BaseModel):
    """`inventory` follows the order of the catalog; `damage_marks` and `status_history` go oldest first."""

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
    status_history: list[StatusChangeOut]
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
            status_history=[StatusChangeOut.from_domain(step) for step in detail.history],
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
    """`total` counts every match, not only the ones in `items`."""

    items: list[OrderListItem]
    total: int

    @classmethod
    def from_domain(cls, page: Page[OrderSummary]) -> Self:
        return cls(items=[OrderListItem.from_domain(summary) for summary in page.items], total=page.total)
