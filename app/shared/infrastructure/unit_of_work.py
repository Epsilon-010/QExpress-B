from types import TracebackType
from typing import Self

from sqlalchemy.orm import Session


class SqlAlchemyUnitOfWork:
    """Unit of work over the request session: everything built on that session commits together."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, _kind: type[BaseException] | None, _error: BaseException | None, _traceback: TracebackType | None
    ) -> None:
        # After a commit there is nothing left to undo; otherwise this discards the pending work.
        self._session.rollback()

    def commit(self) -> None:
        self._session.commit()
