from collections.abc import Collection, Mapping
from dataclasses import replace
from uuid import UUID, uuid4

from app.modules.audit.application.list_entries import AuditReport, ListAuditEntries
from app.modules.audit.domain.audit import AuditAction, AuditQuery
from tests.unit.modules.fakes import InMemoryAuditLog, audit_trail

ADMIN, STAFF, CUSTOMER, VEHICLE, WORKER, CONCEPT, ORDER = (uuid4() for _ in range(7))
NAMES: dict[str, dict[UUID, str]] = {
    "user": {ADMIN: "Admin 1", STAFF: "Staff 1"},
    "customer": {CUSTOMER: "Customer 1"},
    "vehicle": {VEHICLE: "Nissan Versa"},
    "worker": {WORKER: "Worker 1"},
    "inventory_concept": {CONCEPT: "Antenna"},
}
ANYTHING = AuditQuery()


class Directories:
    """Answers the names it knows and keeps what it was asked for."""

    def __init__(self) -> None:
        self.asked: dict[str, set[UUID]] = {}

    def names(self, kind: str, ids: Collection[UUID]) -> Mapping[UUID, str]:
        self.asked[kind] = set(ids)
        return {known: name for known, name in NAMES[kind].items() if known in ids}

    def folio_numbers(self, order_ids: Collection[UUID]) -> Mapping[UUID, int]:
        return {ORDER: 12} if ORDER in order_ids else {}


def _list(
    log: InMemoryAuditLog, query: AuditQuery = ANYTHING, limit: int = 25, after: UUID | None = None
) -> AuditReport:
    return ListAuditEntries(log, Directories())(query, limit=limit, after=after)


def _record(log: InMemoryAuditLog, entity_type: str, **fields: object) -> None:
    values: dict[str, object] = {"actor_id": STAFF, "action": AuditAction.CREATE, "entity_id": uuid4()} | fields
    audit_trail(log).record(entity_type=entity_type, **values)  # type: ignore[arg-type]  # known fields


def test_an_entry_comes_with_the_name_of_who_made_it_and_the_folio_of_its_order() -> None:
    log = InMemoryAuditLog()
    _record(log, "service_order", entity_id=ORDER, order_id=ORDER)
    _record(log, "worker", actor_id=ADMIN, entity_id=WORKER)

    report = _list(log)

    assert report.total == 2
    assert [(line.entry, line.user_name, line.folio_number) for line in report.lines] == [
        (log.entries[1], "Admin 1", None),
        (log.entries[0], "Staff 1", 12),
    ]


def test_every_record_an_entry_mentions_is_named() -> None:
    log = InMemoryAuditLog()
    _record(
        log,
        "service_order",
        after={"customer_id": str(CUSTOMER), "vehicle_id": str(VEHICLE), "advisor_id": str(STAFF)},
    )
    _record(log, "order_work_item", before={"worker_id": str(WORKER)}, after={"worker_id": None})
    _record(log, "order_inventory", after={f"{CONCEPT}.present": True})
    _record(log, "payment", after={"received_by": str(ADMIN)})

    assert _list(log).names == {
        CUSTOMER: "Customer 1",
        VEHICLE: "Nissan Versa",
        STAFF: "Staff 1",
        WORKER: "Worker 1",
        CONCEPT: "Antenna",
        ADMIN: "Admin 1",
    }


def test_the_changed_record_itself_is_named() -> None:
    log = InMemoryAuditLog()
    _record(log, "customer", entity_id=CUSTOMER, after={"name": "Customer 1"})

    assert _list(log).names == {STAFF: "Staff 1", CUSTOMER: "Customer 1"}


def test_text_that_is_no_reference_is_never_looked_up() -> None:
    log, directories = InMemoryAuditLog(), Directories()
    _record(log, "service_order", after={"notes": str(CUSTOMER), "customer_id": "not an id", "dotted.name": 1})

    report = ListAuditEntries(log, directories)(ANYTHING, limit=25, after=None)

    assert directories.asked == {"user": {STAFF}}
    assert report.names == {STAFF: "Staff 1"}


def test_a_record_that_no_longer_exists_has_no_name() -> None:
    log, gone = InMemoryAuditLog(), uuid4()
    _record(log, "user", action=AuditAction.DELETE, entity_id=gone, before={"name": "Guest 1"})

    report = _list(log)

    assert gone not in report.names
    assert report.lines[0].entry.entity_id == gone


def test_the_filters_and_the_page_reach_the_log() -> None:
    log = InMemoryAuditLog()
    for _ in range(3):
        _record(log, "worker")
    _record(log, "customer")

    report = _list(log, replace(ANYTHING, entity_type="worker"), limit=1, after=log.entries[1].id)

    assert (report.total, report.next_cursor) == (3, None)
    assert [line.entry for line in report.lines] == [log.entries[0]]
