from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.modules.customers.domain.customer import (
    MAX_ADDRESS_LENGTH,
    MAX_NAME_LENGTH,
    MAX_RFC_LENGTH,
    POSTAL_CODE_LENGTH,
)
from app.shared.domain.phone import MAX_PHONE_LENGTH
from app.shared.infrastructure.database import Base, CreatedAt, UUIDPrimaryKey


class CustomerModel(UUIDPrimaryKey, CreatedAt, Base):
    """Nothing here is unique on purpose: relatives share a phone and two people can share a name."""

    __tablename__ = "customers"

    name: Mapped[str] = mapped_column(String(MAX_NAME_LENGTH))
    phone: Mapped[str | None] = mapped_column(String(MAX_PHONE_LENGTH))
    address: Mapped[str | None] = mapped_column(String(MAX_ADDRESS_LENGTH))
    postal_code: Mapped[str | None] = mapped_column(String(POSTAL_CODE_LENGTH))
    rfc: Mapped[str | None] = mapped_column(String(MAX_RFC_LENGTH))
