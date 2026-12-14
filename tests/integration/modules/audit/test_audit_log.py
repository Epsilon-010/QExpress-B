from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.domain.audit import AuditAction
from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.users.domain.user import User
from tests.integration.modules.support import audit_rows


def test_an_entry_is_stored_with_its_changes_as_json(session: Session, admin: User) -> None:
    trail = build_audit_trail(session)
    entity, order = uuid4(), uuid4()

    entry = trail.record(
        actor_id=admin.id,
        action=AuditAction.STATUS_CHANGE,
        entity_type="work_item",
        entity_id=entity,
        before={"status": "pending", "price_cents": 1500, "note": None},
        after={"status": "done", "price_cents": 1500, "note": "ready"},
        order_id=order,
    )
    session.commit()

    assert entry is not None
    [row] = audit_rows(session)
    assert (row.id, row.user_id, row.action, row.entity_type, row.entity_id, row.order_id) == (
        entry.id,
        admin.id,
        "status_change",
        "work_item",
        entity,
        order,
    )
    assert row.changes == {
        "status": {"before": "pending", "after": "done"},
        "note": {"before": None, "after": "ready"},
    }
    assert row.created_at.utcoffset() is not None
    assert row.id.version == 4


def test_activity_is_read_from_the_stored_entries(session: Session, admin: User) -> None:
    trail = build_audit_trail(session)

    assert trail.has_activity(admin.id) is False
    trail.record(actor_id=admin.id, action=AuditAction.CREATE, entity_type="user", entity_id=uuid4(), after={"a": 1})

    assert trail.has_activity(admin.id) is True
    assert trail.has_activity(uuid4()) is False


def test_the_database_rejects_an_unknown_action_and_an_unknown_actor(session: Session, admin: User) -> None:
    session.add(AuditLogModel(user_id=admin.id, action="erase", entity_type="user", entity_id=uuid4(), changes={}))
    with pytest.raises(IntegrityError, match="ck_audit_log_action"):
        session.flush()
    session.rollback()

    session.add(AuditLogModel(user_id=uuid4(), action="create", entity_type="user", entity_id=uuid4(), changes={}))
    with pytest.raises(IntegrityError, match="fk_audit_log_user_id_users"):
        session.flush()
    session.rollback()
