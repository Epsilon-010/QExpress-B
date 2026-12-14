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

    def list_all(self, active: bool | None = None) -> list[Worker]:
        """Workers ordered by name; `active` keeps only the active or only the inactive ones."""
