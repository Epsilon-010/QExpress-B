from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.infrastructure.database import Base, CreatedAt, UUIDPrimaryKey


class RefreshTokenModel(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "refresh_tokens"

    user_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    family_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    # SHA-256 hex of the opaque token: the token itself is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    session_version: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginAttemptModel(UUIDPrimaryKey, CreatedAt, Base):
    """One row per failed login and per key (`client:<ip>:<email>`, `account:<email>` and `address:<ip>`)."""

    __tablename__ = "login_attempts"

    key: Mapped[str] = mapped_column(String(400), index=True)

    __table_args__ = (Index("ix_login_attempts_created_at", "created_at"),)
