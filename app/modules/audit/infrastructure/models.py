from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.modules.audit.domain.audit import AuditAction
from app.shared.infrastructure.database import Base, CreatedAt, UUIDPrimaryKey

_ACTIONS = ", ".join(f"'{action.value}'" for action in AuditAction)


class AuditLogModel(UUIDPrimaryKey, CreatedAt, Base):
    """Append-only: rows are written with the change they describe and never edited."""

    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint(f"action IN ({_ACTIONS})", name="action"),
        Index("ix_audit_log_entity", "entity_type", "entity_id"),
        # The order the trail is read in.
        Index("ix_audit_log_created_at_id", "created_at", "id"),
    )

    # No cascade: a user that acted cannot be deleted, only deactivated.
    user_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(20))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[UUID] = mapped_column(Uuid)
    # The order the change belongs to, when it belongs to one. Orders are never deleted.
    order_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("service_orders.id"), index=True)
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB)
