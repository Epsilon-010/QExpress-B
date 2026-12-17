from sqlalchemy import Boolean, Index, String, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.modules.workers.domain.worker import MAX_NAME_LENGTH, MAX_SPECIALTY_LENGTH
from app.shared.domain.phone import MAX_PHONE_LENGTH
from app.shared.infrastructure.database import Base, CreatedAt, UUIDPrimaryKey


class WorkerModel(UUIDPrimaryKey, CreatedAt, Base):
    """People who do the work. They never log in: there is no email, password or role here."""

    __tablename__ = "workers"
    # The order the listing is read in.
    __table_args__ = (Index("ix_workers_lower_name_id", text("lower(name)"), "id"),)

    name: Mapped[str] = mapped_column(String(MAX_NAME_LENGTH))
    phone: Mapped[str | None] = mapped_column(String(MAX_PHONE_LENGTH))
    specialty: Mapped[str | None] = mapped_column(String(MAX_SPECIALTY_LENGTH))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
