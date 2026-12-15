from sqlalchemy import Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.infrastructure.database import Base, CreatedAt, UUIDPrimaryKey


class FailedLookupModel(UUIDPrimaryKey, CreatedAt, Base):
    """One row per visit to a link that is not valid. The token that was tried is not stored."""

    __tablename__ = "tracking_failed_lookups"

    client_ip: Mapped[str] = mapped_column(String(255))

    __table_args__ = (
        Index("ix_tracking_failed_lookups_client_ip_created_at", "client_ip", "created_at"),
        Index("ix_tracking_failed_lookups_created_at", "created_at"),
    )
