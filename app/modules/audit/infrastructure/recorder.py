from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.modules.audit.domain.audit import AuditEntry
from app.modules.audit.infrastructure.models import AuditLogModel


class SqlAlchemyAuditLog:
    """Writes entries through the session of the change they describe, so both commit together."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record(self, entry: AuditEntry) -> None:
        self._session.add(
            AuditLogModel(
                id=entry.id,
                user_id=entry.user_id,
                action=entry.action.value,
                entity_type=entry.entity_type,
                entity_id=entry.entity_id,
                order_id=entry.order_id,
                changes=entry.changes,
                created_at=entry.created_at,
            )
        )
        self._session.flush()

    def has_activity(self, user_id: UUID) -> bool:
        return bool(self._session.scalar(select(exists().where(AuditLogModel.user_id == user_id))))
