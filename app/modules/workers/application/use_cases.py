"""Use cases of the workers catalog. Admin and staff reach all of them."""

from collections.abc import Collection
from dataclasses import dataclass, replace
from uuid import UUID, uuid4

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditAction
from app.modules.workers.domain.errors import WorkerInactiveError, WorkerNotFoundError
from app.modules.workers.domain.ports import WorkerRepository
from app.modules.workers.domain.worker import AUDIT_ENTITY, Worker, normalize_name, normalize_specialty
from app.shared.application.fields import changed, given
from app.shared.application.unit_of_work import UnitOfWork
from app.shared.domain.clock import Clock, utc_now
from app.shared.domain.phone import normalize_optional_phone


@dataclass(frozen=True)
class CreateWorkerCommand:
    name: str
    phone: str | None = None
    specialty: str | None = None
    is_active: bool = True


@dataclass(frozen=True)
class UpdateWorkerCommand:
    """`None` leaves a field as it is; blank text clears the phone or the specialty."""

    name: str | None = None
    phone: str | None = None
    specialty: str | None = None
    is_active: bool | None = None


class CreateWorker:
    def __init__(self, uow: UnitOfWork, workers: WorkerRepository, audit: AuditTrail, clock: Clock = utc_now) -> None:
        self._uow = uow
        self._workers = workers
        self._audit = audit
        self._clock = clock

    def __call__(self, actor_id: UUID, command: CreateWorkerCommand) -> Worker:
        worker = Worker(
            id=uuid4(),
            name=normalize_name(command.name),
            phone=given(command.phone, normalize_optional_phone),
            specialty=given(command.specialty, normalize_specialty),
            is_active=command.is_active,
            created_at=self._clock(),
        )
        with self._uow:
            self._workers.add(worker)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CREATE,
                entity_type=AUDIT_ENTITY,
                entity_id=worker.id,
                after=worker.audit_snapshot(),
            )
            self._uow.commit()
        return worker


class ListWorkers:
    def __init__(self, workers: WorkerRepository) -> None:
        self._workers = workers

    def __call__(self, active: bool | None = None) -> list[Worker]:
        return self._workers.list_all(active)


class GetWorker:
    def __init__(self, workers: WorkerRepository) -> None:
        self._workers = workers

    def __call__(self, worker_id: UUID) -> Worker:
        worker = self._workers.get(worker_id)
        if worker is None:
            raise WorkerNotFoundError
        return worker


class UpdateWorker:
    def __init__(self, uow: UnitOfWork, workers: WorkerRepository, audit: AuditTrail) -> None:
        self._uow = uow
        self._workers = workers
        self._audit = audit

    def __call__(self, actor_id: UUID, worker_id: UUID, command: UpdateWorkerCommand) -> Worker:
        with self._uow:
            current = self._workers.get_for_update(worker_id)
            if current is None:
                raise WorkerNotFoundError
            updated = replace(
                current,
                name=changed(command.name, current.name, normalize_name),
                phone=changed(command.phone, current.phone, normalize_optional_phone),
                specialty=changed(command.specialty, current.specialty, normalize_specialty),
                is_active=current.is_active if command.is_active is None else command.is_active,
            )
            if updated != current:
                self._workers.update(updated)
                self._audit.record(
                    actor_id=actor_id,
                    action=AuditAction.UPDATE,
                    entity_type=AUDIT_ENTITY,
                    entity_id=worker_id,
                    before=current.audit_snapshot(),
                    after=updated.audit_snapshot(),
                )
                self._uow.commit()
        return updated


class WorkerLookup:
    """Read access other modules use to refer to a worker (the orders module, for who does a work item)."""

    def __init__(self, workers: WorkerRepository) -> None:
        self._workers = workers

    def assignable(self, worker_id: UUID) -> Worker:
        """The worker, when work can be given to it: it exists and is active."""
        worker = self._workers.get(worker_id)
        if worker is None:
            raise WorkerNotFoundError
        if not worker.is_active:
            raise WorkerInactiveError
        return worker

    def find_many(self, worker_ids: Collection[UUID]) -> list[Worker]:
        """The workers with those ids, active or not. A workshop has few: they are read one by one."""
        found = (self._workers.get(worker_id) for worker_id in set(worker_ids))
        return [worker for worker in found if worker is not None]
