"""Which records of other modules an entry mentions: it stores ids, and people read names."""

from uuid import UUID

from app.modules.audit.domain.audit import AuditEntry

USER = "user"
CUSTOMER = "customer"
VEHICLE = "vehicle"
WORKER = "worker"
INVENTORY_CONCEPT = "inventory_concept"

_INVENTORY_ENTITY = "order_inventory"
_NAMED_ENTITIES = frozenset({USER, CUSTOMER, VEHICLE, WORKER})
_KIND_BY_FIELD = {
    "advisor_id": USER,
    "notified_by": USER,
    "received_by": USER,
    "customer_id": CUSTOMER,
    "vehicle_id": VEHICLE,
    "worker_id": WORKER,
}

Reference = tuple[str, UUID]


def _as_id(value: object) -> UUID | None:
    try:
        return UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def references(entry: AuditEntry) -> set[Reference]:
    """The (kind, id) of every record the entry mentions: its author, what changed and the ids among the changes."""
    found: set[Reference] = {(USER, entry.user_id)}
    if entry.entity_type in _NAMED_ENTITIES:
        found.add((entry.entity_type, entry.entity_id))
    for field, change in entry.changes.items():
        if entry.entity_type == _INVENTORY_ENTITY:
            # The inventory is recorded as `<concept id>.present` and `<concept id>.note`.
            mentioned = [(INVENTORY_CONCEPT, _as_id(field.partition(".")[0]))]
        elif field in _KIND_BY_FIELD:
            mentioned = [(_KIND_BY_FIELD[field], _as_id(value)) for value in change.values()]
        else:
            continue
        found.update((kind, record_id) for kind, record_id in mentioned if record_id is not None)
    return found
