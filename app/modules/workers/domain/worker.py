"""A person who does the work on the vehicles. Workers have no access to the system: they are not users."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.modules.workers.domain.errors import InvalidSpecialtyError, InvalidWorkerNameError
from app.shared.domain.text import optional_text, required_text

MAX_NAME_LENGTH = 120
MAX_SPECIALTY_LENGTH = 120

AUDIT_ENTITY = "worker"


def normalize_name(raw: str) -> str:
    return required_text(raw, MAX_NAME_LENGTH, InvalidWorkerNameError)


def normalize_specialty(raw: str) -> str | None:
    return optional_text(raw, MAX_SPECIALTY_LENGTH, InvalidSpecialtyError)


@dataclass(frozen=True)
class Worker:
    id: UUID
    name: str
    phone: str | None
    specialty: str | None
    is_active: bool
    created_at: datetime

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares."""
        return {"name": self.name, "phone": self.phone, "specialty": self.specialty, "is_active": self.is_active}
