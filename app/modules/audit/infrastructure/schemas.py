"""HTTP shapes of the audit trail. It is only read: there is no input shape."""

from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel

from app.modules.audit.application.list_entries import AuditLine, AuditReport
from app.modules.audit.domain.audit import AuditAction

AuditValue = str | int | float | bool | None


class AuditChangeOut(BaseModel):
    before: AuditValue
    after: AuditValue


class AuditEntryOut(BaseModel):
    """One change. `changes` goes from the name of each changed field to its old and new value.

    Money is in cents, dates are ISO 8601 text and a reference is the id of the other record. The
    fields of an inventory are `<concept id>.present` and `<concept id>.note`. A password shows as `***`.
    """

    id: UUID
    created_at: datetime
    user_id: UUID
    user_name: str
    action: AuditAction
    entity_type: str
    entity_id: UUID
    order_id: UUID | None
    folio_number: int | None
    changes: dict[str, AuditChangeOut]

    @classmethod
    def from_domain(cls, line: AuditLine) -> Self:
        entry = line.entry
        return cls(
            id=entry.id,
            created_at=entry.created_at,
            user_id=entry.user_id,
            user_name=line.user_name,
            action=entry.action,
            entity_type=entry.entity_type,
            entity_id=entry.entity_id,
            order_id=entry.order_id,
            folio_number=line.folio_number,
            changes={field: AuditChangeOut.model_validate(change) for field, change in entry.changes.items()},
        )


class AuditPage(BaseModel):
    """`total` counts every match, not only the ones in `items`; `next_cursor` is null on the last page.

    `names` goes from the id of each user, customer, vehicle, worker or inventory concept these
    entries mention to its current name; a record that was deleted is not there.
    """

    items: list[AuditEntryOut]
    total: int
    next_cursor: UUID | None
    names: dict[str, str]

    @classmethod
    def from_domain(cls, report: AuditReport) -> Self:
        return cls(
            items=[AuditEntryOut.from_domain(line) for line in report.lines],
            total=report.total,
            next_cursor=report.next_cursor,
            names={str(record_id): name for record_id, name in report.names.items()},
        )
