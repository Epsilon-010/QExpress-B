from dataclasses import dataclass


@dataclass(frozen=True)
class Page[T]:
    """One page of a listing and how many rows the whole listing has."""

    items: list[T]
    total: int
