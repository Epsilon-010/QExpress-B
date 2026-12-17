from dataclasses import replace
from uuid import uuid4

from sqlalchemy.orm import Session

from app.modules.workers.infrastructure.models import WorkerModel
from app.modules.workers.infrastructure.repository import SqlAlchemyWorkerRepository
from app.shared.domain.pagination import Page
from tests.integration.modules.support import store_worker, stored_row


def test_a_stored_worker_round_trips(session: Session) -> None:
    workers = SqlAlchemyWorkerRepository(session)
    worker = store_worker(session, phone="5551234567", specialty="Brakes")
    bare = store_worker(session, "Worker 2", is_active=False)

    assert workers.get(worker.id) == worker
    assert workers.get_for_update(worker.id) == worker
    assert workers.get(bare.id) == bare
    assert workers.get(uuid4()) is None
    assert workers.get_for_update(uuid4()) is None
    assert worker.created_at.utcoffset() is not None


def test_several_workers_are_read_at_once_active_or_not(session: Session) -> None:
    workers = SqlAlchemyWorkerRepository(session)
    first = store_worker(session, "Worker 1")
    inactive = store_worker(session, "Worker 2", is_active=False)
    store_worker(session, "Worker 3")

    found = workers.get_many([first.id, inactive.id, uuid4()])

    assert sorted(found, key=lambda worker: worker.name) == [first, inactive]
    assert workers.get_many([]) == []


def test_an_update_saves_every_field_of_the_worker(session: Session) -> None:
    workers = SqlAlchemyWorkerRepository(session)
    worker = store_worker(session, phone="5551234567", specialty="Brakes")
    changed = replace(worker, name="Worker 9", phone=None, specialty="Engines", is_active=False)

    workers.update(changed)
    session.commit()

    row = stored_row(session, WorkerModel, worker.id)
    assert row is not None
    assert (row.name, row.phone, row.specialty, row.is_active) == ("Worker 9", None, "Engines", False)
    assert workers.get(worker.id) == changed


def test_workers_are_listed_by_name_ignoring_case_and_filtered_by_active_flag(session: Session) -> None:
    workers = SqlAlchemyWorkerRepository(session)
    second = store_worker(session, "Worker 2", is_active=False)
    first = store_worker(session, "worker 1")
    third = store_worker(session, "Worker 3")

    assert workers.search(None, 25, None) == Page([first, second, third], 3)
    assert workers.search(True, 25, None) == Page([first, third], 2)
    assert workers.search(False, 25, None) == Page([second], 1)
