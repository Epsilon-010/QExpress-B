"""Transaction boundary of a use case.

Repositories and the audit recorder built for the same request share one transaction; the use case
commits it once. Leaving the block without committing discards everything.
"""

from types import TracebackType
from typing import Protocol, Self


class UnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self, _kind: type[BaseException] | None, _error: BaseException | None, _traceback: TracebackType | None
    ) -> None: ...

    def commit(self) -> None: ...
