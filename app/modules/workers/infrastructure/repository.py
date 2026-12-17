from collections.abc import Collection
from datetime import UTC
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.modules.workers.domain.worker import Worker
from app.modules.workers.infrastructure.models import WorkerModel
from app.shared.domain.pagination import Page
from app.shared.infrastructure.paging import read_page


def _to_domain(model: WorkerModel) -> Worker:
    return Worker(
        id=model.id,
        name=model.name,
        phone=model.phone,
        specialty=model.specialty,
        is_active=model.is_active,
        created_at=model.created_at.astimezone(UTC),
    )


class SqlAlchemyWorkerRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _one(self, statement: Select[WorkerModel]) -> WorkerModel | None:
        # Always read the row again: another request may have changed it since this session saw it.
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def add(self, worker: Worker) -> None:
        self._session.add(
            WorkerModel(
                id=worker.id,
                name=worker.name,
                phone=worker.phone,
                specialty=worker.specialty,
                is_active=worker.is_active,
                created_at=worker.created_at,
            )
        )
        self._session.flush()

    def update(self, worker: Worker) -> None:
        model = self._one(select(WorkerModel).where(WorkerModel.id == worker.id))
        assert model is not None, "update() is called for a worker that was just read"
        model.name = worker.name
        model.phone = worker.phone
        model.specialty = worker.specialty
        model.is_active = worker.is_active
        self._session.flush()

    def get(self, worker_id: UUID) -> Worker | None:
        model = self._one(select(WorkerModel).where(WorkerModel.id == worker_id))
        return _to_domain(model) if model else None

    def get_for_update(self, worker_id: UUID) -> Worker | None:
        model = self._one(select(WorkerModel).where(WorkerModel.id == worker_id).with_for_update())
        return _to_domain(model) if model else None

    def get_many(self, worker_ids: Collection[UUID]) -> list[Worker]:
        if not worker_ids:
            return []
        statement = select(WorkerModel).where(WorkerModel.id.in_(worker_ids))
        return [
            _to_domain(model) for model in self._session.scalars(statement.execution_options(populate_existing=True))
        ]

    def search(self, active: bool | None, limit: int, after: UUID | None) -> Page[Worker]:
        return read_page(
            self._session,
            WorkerModel,
            _to_domain,
            conditions=[] if active is None else [WorkerModel.is_active.is_(active)],
            keys=(func.lower(WorkerModel.name), WorkerModel.id),
            limit=limit,
            after=after,
        )
