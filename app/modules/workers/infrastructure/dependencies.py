"""Builds the workers use cases on the request session."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.workers.application.use_cases import CreateWorker, GetWorker, ListWorkers, UpdateWorker
from app.modules.workers.infrastructure.repository import SqlAlchemyWorkerRepository
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

SessionDep = Annotated[Session, Depends(get_session)]


def get_list_workers(session: SessionDep) -> ListWorkers:
    return ListWorkers(SqlAlchemyWorkerRepository(session))


def get_get_worker(session: SessionDep) -> GetWorker:
    return GetWorker(SqlAlchemyWorkerRepository(session))


def get_create_worker(session: SessionDep) -> CreateWorker:
    return CreateWorker(SqlAlchemyUnitOfWork(session), SqlAlchemyWorkerRepository(session), build_audit_trail(session))


def get_update_worker(session: SessionDep) -> UpdateWorker:
    return UpdateWorker(SqlAlchemyUnitOfWork(session), SqlAlchemyWorkerRepository(session), build_audit_trail(session))
