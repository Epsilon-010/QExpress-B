from uuid import uuid4

from app.modules.audit.domain.audit import AuditAction
from tests.unit.modules.fakes import FixedClock, InMemoryAuditLog, audit_trail


def test_recording_a_change_stores_who_did_what_to_which_entity() -> None:
    log, clock = InMemoryAuditLog(), FixedClock()
    actor, entity, order = uuid4(), uuid4(), uuid4()

    entry = audit_trail(log, clock).record(
        actor_id=actor,
        action=AuditAction.UPDATE,
        entity_type="work_item",
        entity_id=entity,
        before={"status": "pending", "position": 1},
        after={"status": "done", "position": 1},
        order_id=order,
    )

    assert log.entries == [entry]
    assert entry is not None
    assert entry.id.version == 4
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id, entry.order_id) == (
        actor,
        AuditAction.UPDATE,
        "work_item",
        entity,
        order,
    )
    assert entry.changes == {"status": {"before": "pending", "after": "done"}}
    assert entry.created_at == clock.now


def test_an_update_that_changes_nothing_records_no_entry() -> None:
    log = InMemoryAuditLog()

    entry = audit_trail(log).record(
        actor_id=uuid4(),
        action=AuditAction.UPDATE,
        entity_type="user",
        entity_id=uuid4(),
        before={"name": "Staff 1"},
        after={"name": "Staff 1"},
    )

    assert entry is None
    assert log.entries == []


def test_secret_fields_are_masked_in_the_recorded_entry() -> None:
    log = InMemoryAuditLog()

    audit_trail(log).record(
        actor_id=uuid4(),
        action=AuditAction.CREATE,
        entity_type="user",
        entity_id=uuid4(),
        after={"name": "Staff 1", "password": "a-hash"},
        secret_fields={"password"},
    )

    assert log.entries[0].changes == {
        "name": {"before": None, "after": "Staff 1"},
        "password": {"before": "***", "after": "***"},
    }
    assert log.entries[0].order_id is None


def test_activity_is_known_per_actor() -> None:
    log = InMemoryAuditLog()
    trail = audit_trail(log)
    actor = uuid4()
    trail.record(actor_id=actor, action=AuditAction.DELETE, entity_type="user", entity_id=uuid4(), before={"a": 1})

    assert trail.has_activity(actor) is True
    assert trail.has_activity(uuid4()) is False
