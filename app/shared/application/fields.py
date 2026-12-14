"""How a command field becomes a stored value."""

from collections.abc import Callable


def given[T, R](value: T | None, rule: Callable[[T], R]) -> R | None:
    """Apply the rule to a value that was sent; a missing one stays missing."""
    return None if value is None else rule(value)


def changed[T, R](value: T | None, current: R, rule: Callable[[T], R]) -> R:
    """The new value of a field in an update: `None` keeps the current one.

    The rule of an optional field turns blank text into `None`, which is how a client clears it.
    """
    return current if value is None else rule(value)
