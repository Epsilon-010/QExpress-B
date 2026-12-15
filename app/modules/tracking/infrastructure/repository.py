from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.tracking.infrastructure.models import FailedLookupModel


class SqlAlchemyFailedLookupRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock(self, client_ip: str) -> None:
        key = f"tracking:{client_ip}"
        self._session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))

    def add(self, client_ip: str, at: datetime) -> None:
        self._session.add(FailedLookupModel(client_ip=client_ip, created_at=at))
        self._session.flush()

    def delete_older_than(self, moment: datetime) -> None:
        # Two addresses can clean up at once: each skips the rows the other is deleting, so neither waits.
        old = select(FailedLookupModel.id).where(FailedLookupModel.created_at < moment)
        self._session.execute(
            delete(FailedLookupModel).where(FailedLookupModel.id.in_(old.with_for_update(skip_locked=True)))
        )

    def count_since(self, client_ip: str, since: datetime) -> int:
        statement = (
            select(func.count())
            .select_from(FailedLookupModel)
            .where(FailedLookupModel.client_ip == client_ip, FailedLookupModel.created_at >= since)
        )
        return self._session.scalar(statement) or 0
