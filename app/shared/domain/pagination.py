from dataclasses import dataclass
from uuid import UUID

from app.shared.domain.errors import NotFoundError


class PageNotFoundError(NotFoundError):
    """The row the page comes after is not there: it never was, or it was deleted."""

    detail = "That page no longer exists"


@dataclass(frozen=True)
class Page[T]:
    """One page of a listing and how many rows the whole listing has.

    `next_cursor` is the id of the last row of the page, which the next page comes after; it is null
    on the last page.
    """

    items: list[T]
    total: int
    next_cursor: UUID | None = None
