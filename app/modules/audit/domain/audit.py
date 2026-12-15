"""Audit trail rules: what counts as a change and how an entry looks."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

SECRET_MASK = "***"  # noqa: S105 - a mask shown instead of a secret, not a secret

Changes = dict[str, dict[str, object]]


class AuditAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    CANCEL = "cancel"
    STATUS_CHANGE = "status_change"
    ASSIGN = "assign"


@dataclass(frozen=True)
class AuditEntry:
    id: UUID
    user_id: UUID
    action: AuditAction
    entity_type: str
    entity_id: UUID
    order_id: UUID | None
    changes: Changes
    created_at: datetime


@dataclass(frozen=True)
class AuditQuery:
    """Which entries a reader wants; a filter left out takes every one."""

    user_id: UUID | None = None
    action: AuditAction | None = None
    entity_type: str | None = None
    order_id: UUID | None = None


def _same(old: object, new: object) -> bool:
    # `True == 1` in Python; a value that changes type is still a change worth recording.
    return type(old) is type(new) and old == new


def diff(before: Mapping[str, object], after: Mapping[str, object], secret_fields: Collection[str] = ()) -> Changes:
    """Return only the fields whose value changed, as `field -> {"before", "after"}`.

    A field missing on one side counts as `None`. Secret fields are listed when they changed, but
    their values are replaced by a mask.
    """
    changes: Changes = {}
    for name in before.keys() | after.keys():
        old, new = before.get(name), after.get(name)
        if _same(old, new):
            continue
        if name in secret_fields:
            changes[name] = {"before": SECRET_MASK, "after": SECRET_MASK}
        else:
            changes[name] = {"before": old, "after": new}
    return changes
