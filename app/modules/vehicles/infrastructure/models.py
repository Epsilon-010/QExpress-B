from uuid import UUID

from sqlalchemy import ForeignKey, Index, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from app.modules.vehicles.domain.vehicle import (
    MAX_BRAND_LENGTH,
    MAX_COLOR_LENGTH,
    MAX_ENGINE_NUMBER_LENGTH,
    MAX_MODEL_LENGTH,
    MAX_PLATES_LENGTH,
    MAX_TYPE_LENGTH,
    MAX_VIN_LENGTH,
)
from app.shared.infrastructure.database import Base, CreatedAt, UUIDPrimaryKey


class VehicleModel(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "vehicles"
    # The order the listing is read in.
    __table_args__ = (
        Index("ix_vehicles_lower_brand_lower_model_id", text("lower(brand)"), text("lower(model)"), "id"),
    )

    # No cascade: customers are never deleted.
    customer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("customers.id"), index=True)
    brand: Mapped[str] = mapped_column(String(MAX_BRAND_LENGTH))
    model: Mapped[str] = mapped_column(String(MAX_MODEL_LENGTH))
    type: Mapped[str | None] = mapped_column(String(MAX_TYPE_LENGTH))
    color: Mapped[str | None] = mapped_column(String(MAX_COLOR_LENGTH))
    plates: Mapped[str | None] = mapped_column(String(MAX_PLATES_LENGTH))
    # Stored uppercase, so this unique constraint is what guarantees one vehicle per serial number.
    # Vehicles without one do not collide: the database treats every null as different.
    vin: Mapped[str | None] = mapped_column(String(MAX_VIN_LENGTH), unique=True)
    engine_number: Mapped[str | None] = mapped_column(String(MAX_ENGINE_NUMBER_LENGTH))
