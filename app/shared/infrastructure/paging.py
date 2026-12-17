"""Reads one page of a table by cursor, so no listing loads a whole table nor walks the rows it skips."""

from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, SQLColumnExpression, func, literal, select, tuple_
from sqlalchemy.orm import Session

from app.shared.domain.pagination import Page, PageNotFoundError
from app.shared.infrastructure.database import UUIDPrimaryKey


def read_page[M: UUIDPrimaryKey, T](  # noqa: PLR0913 - what a listing is made of, all by keyword
    session: Session,
    model: type[M],
    to_domain: Callable[[M], T],
    *,
    conditions: Sequence[ColumnElement[bool]] = (),
    keys: Sequence[SQLColumnExpression[Any]],
    newest_first: bool = False,
    limit: int,
    after: UUID | None,
) -> Page[T]:
    """The rows that follow the row `after` in the order of `keys`, whose last one must be unique.

    The place of that row is read again, so it counts even when the row no longer meets the
    conditions. Raises `PageNotFoundError` when there is no such row.
    """
    total = session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0
    statement = select(model).where(*conditions)
    if after is not None:
        place = select(*keys)
        last = session.execute(place.where(model.id == after)).one_or_none()
        if last is None:
            raise PageNotFoundError
        reached = tuple_(
            *(literal(value, column.type) for column, value in zip(place.selected_columns, last, strict=True))
        )
        statement = statement.where(tuple_(*keys) < reached if newest_first else tuple_(*keys) > reached)
    # One row more than asked tells whether there is another page.
    statement = statement.order_by(*(key.desc() if newest_first else key for key in keys)).limit(limit + 1)
    rows = session.scalars(statement.execution_options(populate_existing=True)).all()
    shown = rows[:limit]
    return Page(
        items=[to_domain(row) for row in shown],
        total=total,
        next_cursor=shown[-1].id if len(rows) > limit else None,
    )
