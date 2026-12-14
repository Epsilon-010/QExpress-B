from typing import Protocol
from uuid import UUID

from app.modules.audit.domain.audit import AuditEntry


class AuditRecorder(Protocol):
    def record(self, entry: AuditEntry) -> None:
        """Append the entry inside the current transaction."""


class AuditActivityReader(Protocol):
    def has_activity(self, user_id: UUID) -> bool:
        """Whether the user is the actor of at least one entry."""
