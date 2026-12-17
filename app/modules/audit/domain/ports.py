from collections.abc import Collection, Mapping
from typing import Protocol
from uuid import UUID

from app.modules.audit.domain.audit import AuditEntry, AuditQuery
from app.shared.domain.pagination import Page


class AuditRecorder(Protocol):
    def record(self, entry: AuditEntry) -> None:
        """Append the entry inside the current transaction."""


class AuditActivityReader(Protocol):
    def has_activity(self, user_id: UUID) -> bool:
        """Whether the user is the actor of at least one entry."""


class AuditLogReader(Protocol):
    def search(self, query: AuditQuery, limit: int, after: UUID | None) -> Page[AuditEntry]:
        """One page of the matching entries, the newest first; `total` counts every match.

        The page starts after the row with the id `after`; without it, at the first one.
        """


class RecordDirectory(Protocol):
    """What the audit module asks the other modules so a person can read its entries."""

    def names(self, kind: str, ids: Collection[UUID]) -> Mapping[UUID, str]:
        """How people call those records of one kind; one that no longer exists is left out."""

    def folio_numbers(self, order_ids: Collection[UUID]) -> Mapping[UUID, int]: ...
