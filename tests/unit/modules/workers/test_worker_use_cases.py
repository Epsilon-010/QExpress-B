from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.workers.application.use_cases import (
    CreateWorker,
    CreateWorkerCommand,
    GetWorker,
    ListWorkers,
    UpdateWorker,
    UpdateWorkerCommand,
    WorkerLookup,
)
from app.modules.workers.domain.errors import WorkerInactiveError, WorkerNotFoundError
from app.modules.workers.domain.worker import Worker
from app.shared.domain.errors import InvalidValueError
from app.shared.domain.pagination import Page
from tests.unit.modules.fakes import FakeUnitOfWork, FixedClock, InMemoryAuditLog, InMemoryWorkers, audit_trail

ACTOR = uuid4()


@dataclass
class World:
    uow: FakeUnitOfWork = field(default_factory=FakeUnitOfWork)
    workers: InMemoryWorkers = field(default_factory=InMemoryWorkers)
    log: InMemoryAuditLog = field(default_factory=InMemoryAuditLog)
    clock: FixedClock = field(default_factory=FixedClock)

    def create(self, **overrides: object) -> Worker:
        values: dict[str, object] = {"name": "Worker 1"} | overrides
        command = CreateWorkerCommand(**values)  # type: ignore[arg-type]  # test helper forwards known fields
        return CreateWorker(self.uow, self.workers, audit_trail(self.log, self.clock), self.clock)(ACTOR, command)

    def update(self, worker_id: UUID, **changes: object) -> Worker:
        command = UpdateWorkerCommand(**changes)  # type: ignore[arg-type]  # test helper forwards known fields
        return UpdateWorker(self.uow, self.workers, audit_trail(self.log, self.clock))(ACTOR, worker_id, command)

    def stored(self, **overrides: object) -> Worker:
        """A worker that already exists, with a clean audit log and commit count."""
        worker = self.create(**overrides)
        self.log.entries.clear()
        self.uow.commits = 0
        return worker


def test_creating_a_worker_normalizes_it_and_audits_in_one_commit() -> None:
    world = World()

    worker = world.create(name="  Worker 1 ", phone=" 555 123 4567 ", specialty=" Brakes ")

    assert world.workers.rows[worker.id] == worker
    assert worker.id.version == 4
    assert (worker.name, worker.phone, worker.specialty, worker.is_active) == (
        "Worker 1",
        "555 123 4567",
        "Brakes",
        True,
    )
    assert worker.created_at == world.clock.now
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (
        ACTOR,
        AuditAction.CREATE,
        "worker",
        worker.id,
    )
    assert entry.changes == {
        "name": {"before": None, "after": "Worker 1"},
        "phone": {"before": None, "after": "555 123 4567"},
        "specialty": {"before": None, "after": "Brakes"},
        "is_active": {"before": None, "after": True},
    }


def test_a_worker_is_created_without_phone_or_specialty_when_they_are_missing_or_blank() -> None:
    world = World()

    missing = world.create()
    blank = world.create(name="Worker 2", phone="  ", specialty="", is_active=False)

    assert (missing.phone, missing.specialty, missing.is_active) == (None, None, True)
    assert (blank.phone, blank.specialty, blank.is_active) == (None, None, False)


@pytest.mark.parametrize(
    "overrides", [{"name": "  "}, {"phone": "12345"}, {"specialty": "x" * 121}], ids=["name", "phone", "specialty"]
)
def test_an_invalid_worker_is_not_created(overrides: dict[str, object]) -> None:
    world = World()

    with pytest.raises(InvalidValueError):
        world.create(**overrides)

    assert world.workers.rows == {}
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_updating_a_worker_locks_it_changes_only_the_given_fields_and_audits_before_and_after() -> None:
    world = World()
    worker = world.stored(phone="5551234567", specialty="Brakes")

    changed = world.update(worker.id, name=" Worker 9 ", is_active=False)

    assert world.workers.locked == [worker.id]
    assert world.workers.rows[worker.id] == changed
    assert (changed.name, changed.phone, changed.specialty, changed.is_active) == (
        "Worker 9",
        "5551234567",
        "Brakes",
        False,
    )
    assert (changed.id, changed.created_at) == (worker.id, worker.created_at)
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (
        ACTOR,
        AuditAction.UPDATE,
        "worker",
        worker.id,
    )
    assert entry.changes == {
        "name": {"before": "Worker 1", "after": "Worker 9"},
        "is_active": {"before": True, "after": False},
    }


def test_an_empty_string_clears_an_optional_field_of_a_worker() -> None:
    world = World()
    worker = world.stored(phone="5551234567", specialty="Brakes")

    changed = world.update(worker.id, phone="", specialty="  ")

    assert (changed.phone, changed.specialty) == (None, None)
    [entry] = world.log.entries
    assert entry.changes == {
        "phone": {"before": "5551234567", "after": None},
        "specialty": {"before": "Brakes", "after": None},
    }


def test_an_update_that_changes_nothing_writes_no_audit_entry_and_commits_nothing() -> None:
    world = World()
    worker = world.stored(phone="5551234567")

    same = world.update(worker.id, name="Worker 1", phone=" 5551234567 ", is_active=True)
    empty = world.update(worker.id)

    assert same == empty == worker
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_an_invalid_change_leaves_the_worker_as_it_was() -> None:
    world = World()
    worker = world.stored()

    for changes in [{"name": ""}, {"phone": "abc"}, {"specialty": "bad\x00value"}]:
        with pytest.raises(InvalidValueError):
            world.update(worker.id, **changes)

    assert world.workers.rows[worker.id] == worker
    assert world.log.entries == []


def test_an_unknown_worker_cannot_be_read_or_updated() -> None:
    world = World()

    with pytest.raises(WorkerNotFoundError, match="Worker not found"):
        GetWorker(world.workers)(uuid4())
    with pytest.raises(WorkerNotFoundError, match="Worker not found"):
        world.update(uuid4(), name="Worker 9")

    assert world.log.entries == []
    assert world.uow.commits == 0


def test_workers_are_read_one_by_one_and_listed_by_name_optionally_by_active_flag() -> None:
    world = World()
    second = world.create(name="Worker 2", is_active=False)
    first = world.create(name="worker 1")
    third = world.create(name="Worker 3")

    assert GetWorker(world.workers)(second.id) == second
    assert ListWorkers(world.workers)(active=None, limit=25, after=None).items == [first, second, third]
    assert ListWorkers(world.workers)(active=True, limit=1, after=None) == Page([first], 2, first.id)
    assert ListWorkers(world.workers)(active=False, limit=25, after=None).items == [second]


def test_other_modules_assign_only_a_worker_that_exists_and_is_active() -> None:
    world = World()
    active = world.stored()
    inactive = world.stored(name="Worker 2", is_active=False)
    lookup = WorkerLookup(world.workers)

    assert lookup.assignable(active.id) == active
    with pytest.raises(WorkerInactiveError, match="That worker is inactive"):
        lookup.assignable(inactive.id)
    with pytest.raises(WorkerNotFoundError, match="Worker not found"):
        lookup.assignable(uuid4())
    # Looking a worker up changes nothing and locks nothing.
    assert world.workers.locked == []
    assert world.log.entries == []


def test_other_modules_find_workers_by_id_active_or_not() -> None:
    world = World()
    active = world.stored()
    inactive = world.stored(name="Worker 2", is_active=False)
    world.stored(name="Worker 3")
    lookup = WorkerLookup(world.workers)

    found = lookup.find_many({active.id, inactive.id, uuid4()})

    assert sorted(found, key=lambda worker: worker.name) == [active, inactive]
    assert lookup.find_many([]) == []
