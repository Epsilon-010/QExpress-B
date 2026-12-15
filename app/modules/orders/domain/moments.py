"""Moments of an order: every date is kept in UTC."""

from datetime import UTC, datetime

from app.shared.domain.errors import InvalidValueError


def in_utc(moment: datetime, error: type[InvalidValueError]) -> datetime:
    """The same moment in UTC; a date without time zone, or one UTC cannot express, raises `error`."""
    if moment.utcoffset() is None:
        raise error
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        raise error from None


def iso(moment: datetime | None) -> str | None:
    """How a moment is written in an audit snapshot."""
    return None if moment is None else moment.isoformat()
