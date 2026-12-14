"""Entry point other modules use to write to the audit trail.

A use case that changes something calls `AuditTrail.record` before committing its unit of work, so
the entry is saved in the same transaction as the change:

    audit.record(
        actor_id=actor_id, action=AuditAction.UPDATE, entity_type="work_item", entity_id=item.id,
        before=old.audit_snapshot(), after=new.audit_snapshot(), order_id=item.order_id,
    )

Snapshots are flat mappings of JSON values (text, numbers, booleans, `None`).
"""

from collections.abc import Collection, Mapping
from uuid import UUID, uuid4

from app.modules.audit.domain.audit import AuditAction, AuditEntry, diff
from app.modules.audit.domain.ports import AuditActivityReader, AuditRecorder
from app.shared.domain.clock import Clock, utc_now


class AuditTrail:
    def __init__(self, recorder: AuditRecorder, activity: AuditActivityReader, clock: Clock = utc_now) -> None:
        self._recorder = recorder
        self._activity = activity
        self._clock = clock

    def record(  # noqa: PLR0913 - keyword-only description of one audited change
        self,
        *,
        actor_id: UUID,
        action: AuditAction,
        entity_type: str,
        entity_id: UUID,
        before: Mapping[str, object] | None = None,
        after: Mapping[str, object] | None = None,
        secret_fields: Collection[str] = (),
        order_id: UUID | None = None,
    ) -> AuditEntry | None:
        """Record the change and return its entry; an update that changed nothing records nothing."""
        changes = diff(before or {}, after or {}, secret_fields)
        if action is AuditAction.UPDATE and not changes:
            return None
        entry = AuditEntry(
            id=uuid4(),
            user_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            order_id=order_id,
            changes=changes,
            created_at=self._clock(),
        )
        self._recorder.record(entry)
        return entry

    def has_activity(self, user_id: UUID) -> bool:
        return self._activity.has_activity(user_id)
