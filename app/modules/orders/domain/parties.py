"""Who brought a vehicle and what vehicle it was, as an order shows them.

An open order shows its customer and its vehicle as they are now. Once it is closed it keeps the ones
it was closed with: correcting a phone or selling the car later does not rewrite an old order.
"""

from dataclasses import dataclass
from typing import Self
from uuid import UUID

from app.modules.customers.domain.customer import Customer
from app.modules.vehicles.domain.vehicle import Vehicle


@dataclass(frozen=True)
class CustomerRecord:
    id: UUID
    name: str
    phone: str | None
    address: str | None
    postal_code: str | None
    rfc: str | None

    @classmethod
    def of(cls, customer: Customer) -> Self:
        return cls(
            id=customer.id,
            name=customer.name,
            phone=customer.phone,
            address=customer.address,
            postal_code=customer.postal_code,
            rfc=customer.rfc,
        )


@dataclass(frozen=True)
class VehicleRecord:
    id: UUID
    brand: str
    model: str
    type: str | None
    color: str | None
    plates: str | None
    vin: str | None
    engine_number: str | None

    @classmethod
    def of(cls, vehicle: Vehicle) -> Self:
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


@dataclass(frozen=True)
class OrderParties:
    customer: CustomerRecord
    vehicle: VehicleRecord

    @classmethod
    def of(cls, customer: Customer, vehicle: Vehicle) -> Self:
        return cls(CustomerRecord.of(customer), VehicleRecord.of(vehicle))
