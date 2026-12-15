from datetime import UTC
from uuid import UUID

from sqlalchemy import ColumnElement, exists, func, select
from sqlalchemy.orm import Session

from app.modules.audit.domain.audit import AuditAction, AuditEntry, AuditQuery
from app.modules.audit.infrastructure.models import AuditLogModel
from app.shared.domain.pagination import Page


def _to_domain(model: AuditLogModel) -> AuditEntry:
    return AuditEntry(
        id=model.id,
        user_id=model.user_id,
        action=AuditAction(model.action),
        entity_type=model.entity_type,
        entity_id=model.entity_id,
        order_id=model.order_id,
        changes=model.changes,
        created_at=model.created_at.astimezone(UTC),
    )


def _conditions(query: AuditQuery) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if query.user_id is not None:
        conditions.append(AuditLogModel.user_id == query.user_id)
    if query.action is not None:
        conditions.append(AuditLogModel.action == query.action.value)
    if query.entity_type is not None:
        conditions.append(AuditLogModel.entity_type == query.entity_type)
    if query.order_id is not None:
        conditions.append(AuditLogModel.order_id == query.order_id)
    return conditions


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

    def search(self, query: AuditQuery, limit: int, offset: int) -> Page[AuditEntry]:
        conditions = _conditions(query)
        total = self._session.scalar(select(func.count()).select_from(AuditLogModel).where(*conditions)) or 0
        statement = (
            select(AuditLogModel)
            .where(*conditions)
            # The id settles entries of the same instant, so none repeats or is lost between pages.
            .order_by(AuditLogModel.created_at.desc(), AuditLogModel.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return Page(items=[_to_domain(model) for model in self._session.scalars(statement)], total=total)
