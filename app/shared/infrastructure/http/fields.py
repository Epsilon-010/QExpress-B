"""Input shapes the routers share.

The patterns tell API clients what the domain rules accept; the rules themselves decide. A pattern
may be stricter than its rule (it allows plain spaces around a value, the rule trims any blank), never looser.
"""

from typing import Annotated

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

from app.shared.domain.phone import MAX_PHONE_LENGTH, PHONE_PATTERN

_CONTROL = r"\x00-\x1f\x7f"
# U+0085 is named apart: Pydantic's regex counts it as a blank and JSON Schema (ECMA 262) does not.
_BLANK = r"\s\x85"
REQUIRED_TEXT_PATTERN = rf"^[^{_CONTROL}]*[^{_BLANK}{_CONTROL}][^{_CONTROL}]*$"
OPTIONAL_TEXT_PATTERN = rf"^[^{_CONTROL}]*$"

MAX_SEARCH_LENGTH = 100
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
# Far beyond any real listing; without a bound a huge number would overflow the database's integer.
MAX_PAGE_OFFSET = 2**31 - 1


def blank_or(pattern: str) -> str:
    """Pattern of an optional value typed in a text box: the value or nothing but spaces."""
    return rf"^(?:{pattern}| *)$"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


Phone = Annotated[str, Field(max_length=MAX_PHONE_LENGTH, pattern=rf"^{PHONE_PATTERN}$")]
OptionalPhone = Annotated[str, Field(max_length=MAX_PHONE_LENGTH, pattern=blank_or(PHONE_PATTERN))]

SearchText = Annotated[
    str | None,
    Query(
        max_length=MAX_SEARCH_LENGTH,
        pattern=OPTIONAL_TEXT_PATTERN,
        description="Text to look for; blank lists everything",
    ),
]
PageLimit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE, description="Rows per page")]
PageOffset = Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET, description="Rows to skip")]
