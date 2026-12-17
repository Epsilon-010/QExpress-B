"""HTTP shapes of a worker."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, Field, StrictBool

from app.modules.workers.application.use_cases import CreateWorkerCommand, UpdateWorkerCommand
from app.modules.workers.domain.worker import MAX_NAME_LENGTH, MAX_SPECIALTY_LENGTH, Worker
from app.shared.domain.pagination import Page
from app.shared.infrastructure.http.fields import OPTIONAL_TEXT_PATTERN, REQUIRED_TEXT_PATTERN, Input, OptionalPhone

Name = Annotated[str, Field(min_length=1, max_length=MAX_NAME_LENGTH, pattern=REQUIRED_TEXT_PATTERN)]
Specialty = Annotated[str, Field(max_length=MAX_SPECIALTY_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]


class WorkerCreate(Input):
    """Blank phone or specialty is stored as no value."""

    name: Name
    phone: OptionalPhone | None = None
    specialty: Specialty | None = None
    is_active: StrictBool = True

    def to_command(self) -> CreateWorkerCommand:
        return CreateWorkerCommand(name=self.name, phone=self.phone, specialty=self.specialty, is_active=self.is_active)


class WorkerUpdate(Input):
    """Send only the fields to change; a missing or null field is left as it is.

    An empty string clears the phone or the specialty.
    """

    name: Name | None = None
    phone: OptionalPhone | None = None
    specialty: Specialty | None = None
    is_active: StrictBool | None = None

    def to_command(self) -> UpdateWorkerCommand:
        return UpdateWorkerCommand(name=self.name, phone=self.phone, specialty=self.specialty, is_active=self.is_active)


class WorkerOut(BaseModel):
    id: UUID
    name: str
    phone: str | None
    specialty: str | None
    is_active: bool
    created_at: datetime

    @classmethod
    def from_domain(cls, worker: Worker) -> Self:
        return cls(
            id=worker.id,
            name=worker.name,
            phone=worker.phone,
            specialty=worker.specialty,
            is_active=worker.is_active,
            created_at=worker.created_at,
        )


class WorkerPage(BaseModel):
    """`total` counts every worker, not only the ones in `items`; `next_cursor` is null on the last page."""

    items: list[WorkerOut]
    total: int
    next_cursor: UUID | None

    @classmethod
    def from_domain(cls, page: Page[Worker]) -> Self:
        return cls(
            items=[WorkerOut.from_domain(worker) for worker in page.items],
            total=page.total,
            next_cursor=page.next_cursor,
        )
