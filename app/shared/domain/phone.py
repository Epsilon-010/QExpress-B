"""A phone number as people write it: digits with spaces, `+`, `-` and parentheses."""

import re

from app.shared.domain.errors import InvalidValueError

MAX_PHONE_LENGTH = 20
# At least seven digits; the separators may go anywhere.
PHONE_PATTERN = r"[ +\-()]*(?:[0-9][ +\-()]*){7,}"

_PHONE = re.compile(PHONE_PATTERN)


class InvalidPhoneError(InvalidValueError):
    detail = "Invalid phone"


def normalize_phone(raw: str) -> str:
    """A phone is stored as it was typed, only trimmed."""
    phone = raw.strip()
    if len(phone) > MAX_PHONE_LENGTH or _PHONE.fullmatch(phone) is None:
        raise InvalidPhoneError
    return phone


def normalize_optional_phone(raw: str) -> str | None:
    return normalize_phone(raw) if raw.strip() else None
