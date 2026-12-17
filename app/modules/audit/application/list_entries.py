"""Reading the audit trail: its entries with the names a person needs to understand them."""

from collections import defaultdict
from dataclasses import dataclass
from uuid import UUID

from app.modules.audit.domain.audit import AuditEntry, AuditQuery
from app.modules.audit.domain.ports import AuditLogReader, RecordDirectory
from app.modules.audit.domain.references import references


@dataclass(frozen=True)
class AuditLine:
    entry: AuditEntry
    user_name: str
    folio_number: int | None


@dataclass(frozen=True)
class AuditReport:
    """One page of the trail. `names` has the current name of every record its entries mention."""

    lines: list[AuditLine]
    total: int
    next_cursor: UUID | None
    names: dict[UUID, str]


class ListAuditEntries:
    def __init__(self, log: AuditLogReader, directory: RecordDirectory) -> None:
        self._log = log
        self._directory = directory

    def _names(self, entries: list[AuditEntry]) -> dict[UUID, str]:
        by_kind: defaultdict[str, set[UUID]] = defaultdict(set)
        for entry in entries:
            for kind, record_id in references(entry):
                by_kind[kind].add(record_id)
        names: dict[UUID, str] = {}
        for kind, ids in by_kind.items():
            names.update(self._directory.names(kind, ids))
        return names

    def __call__(self, query: AuditQuery, *, limit: int, after: UUID | None) -> AuditReport:
        page = self._log.search(query, limit, after)
        names = self._names(page.items)
        folios = self._directory.folio_numbers({entry.order_id for entry in page.items if entry.order_id is not None})
        lines = [
            # A user with entries cannot be deleted, so its name is always there.
            AuditLine(entry, names[entry.user_id], None if entry.order_id is None else folios[entry.order_id])
            for entry in page.items
        ]
        return AuditReport(lines=lines, total=page.total, next_cursor=page.next_cursor, names=names)
