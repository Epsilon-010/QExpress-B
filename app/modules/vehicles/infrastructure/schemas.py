"""HTTP shapes of a vehicle. The owner travels as `customer_id` only."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, Field

from app.modules.vehicles.application.use_cases import CreateVehicleCommand, NewVehicle, UpdateVehicleCommand
from app.modules.vehicles.domain.vehicle import (
    MAX_BRAND_LENGTH,
    MAX_COLOR_LENGTH,
    MAX_ENGINE_NUMBER_LENGTH,
    MAX_MODEL_LENGTH,
    MAX_TYPE_LENGTH,
    PLATES_PATTERN,
    VIN_PATTERN,
    Vehicle,
)
from app.shared.domain.pagination import Page
from app.shared.infrastructure.http.fields import OPTIONAL_TEXT_PATTERN, REQUIRED_TEXT_PATTERN, Input, blank_or

Brand = Annotated[str, Field(min_length=1, max_length=MAX_BRAND_LENGTH, pattern=REQUIRED_TEXT_PATTERN)]
Model = Annotated[str, Field(min_length=1, max_length=MAX_MODEL_LENGTH, pattern=REQUIRED_TEXT_PATTERN)]
VehicleType = Annotated[str, Field(max_length=MAX_TYPE_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
Color = Annotated[str, Field(max_length=MAX_COLOR_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
Plates = Annotated[str, Field(pattern=blank_or(PLATES_PATTERN))]
Vin = Annotated[str, Field(pattern=blank_or(rf" *{VIN_PATTERN} *"))]
EngineNumber = Annotated[str, Field(max_length=MAX_ENGINE_NUMBER_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]


class NewVehicleIn(Input):
    """Blank optional text is stored as no value. Plates and VIN are stored uppercase; plates lose spaces and dashes."""

    brand: Brand
    model: Model
    type: VehicleType | None = None
    color: Color | None = None
    plates: Plates | None = None
    vin: Vin | None = None
    engine_number: EngineNumber | None = None

    def to_new_vehicle(self) -> NewVehicle:
        return NewVehicle(
            brand=self.brand,
            model=self.model,
            type=self.type,
            color=self.color,
            plates=self.plates,
            vin=self.vin,
            engine_number=self.engine_number,
        )


class VehicleCreate(NewVehicleIn):
    """Blank optional text is stored as no value. Plates and VIN are stored uppercase; plates lose spaces and dashes."""

    customer_id: UUID

    def to_command(self) -> CreateVehicleCommand:
        return CreateVehicleCommand(
            customer_id=self.customer_id,
            brand=self.brand,
            model=self.model,
            type=self.type,
            color=self.color,
            plates=self.plates,
            vin=self.vin,
            engine_number=self.engine_number,
        )


class VehicleUpdate(Input):
    """Send only the fields to change; a missing or null field is left as it is.

    An empty string clears the type, the color, the plates, the VIN or the engine number. The owner
    (`customer_id`) cannot change while the vehicle has an order neither delivered nor cancelled (409).
    """

    customer_id: UUID | None = None
    brand: Brand | None = None
    model: Model | None = None
    type: VehicleType | None = None
    color: Color | None = None
    plates: Plates | None = None
    vin: Vin | None = None
    engine_number: EngineNumber | None = None

    def to_command(self) -> UpdateVehicleCommand:
        return UpdateVehicleCommand(
            customer_id=self.customer_id,
            brand=self.brand,
            model=self.model,
            type=self.type,
            color=self.color,
            plates=self.plates,
            vin=self.vin,
            engine_number=self.engine_number,
        )


class VehicleOut(BaseModel):
    id: UUID
    customer_id: UUID
    brand: str
    model: str
    type: str | None
    color: str | None
    plates: str | None
    vin: str | None
    engine_number: str | None
    created_at: datetime

    @classmethod
    def from_domain(cls, vehicle: Vehicle) -> Self:
        return cls(
            id=vehicle.id,
            customer_id=vehicle.customer_id,
            brand=vehicle.brand,
            model=vehicle.model,
            type=vehicle.type,
            color=vehicle.color,
            plates=vehicle.plates,
            vin=vehicle.vin,
            engine_number=vehicle.engine_number,
            created_at=vehicle.created_at,
        )


class VehiclePage(BaseModel):
    """`total` counts every match, not only the ones in `items`; `next_cursor` is null on the last page."""

    items: list[VehicleOut]
    total: int
    next_cursor: UUID | None

    @classmethod
    def from_domain(cls, page: Page[Vehicle]) -> Self:
        return cls(
            items=[VehicleOut.from_domain(vehicle) for vehicle in page.items],
            total=page.total,
            next_cursor=page.next_cursor,
        )
