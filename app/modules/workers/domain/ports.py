from collections.abc import Collection
from typing import Protocol
from uuid import UUID

from app.modules.workers.domain.worker import Worker


class WorkerRepository(Protocol):
    def add(self, worker: Worker) -> None: ...

    def update(self, worker: Worker) -> None:
        """Save every field of an existing worker."""

    def get(self, worker_id: UUID) -> Worker | None: ...

    def get_for_update(self, worker_id: UUID) -> Worker | None:
        """Read the worker and lock its row until the transaction ends."""

    def get_many(self, worker_ids: Collection[UUID]) -> list[Worker]:
        """The workers that exist among those ids, active or not, in no particular order."""

    def list_all(self, active: bool | None = None) -> list[Worker]:
        """Workers ordered by name; `active` keeps only the active or only the inactive ones."""
