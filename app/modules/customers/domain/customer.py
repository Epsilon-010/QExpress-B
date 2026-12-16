"""The person or company that brings a vehicle: the "consumer" block of the paper order."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Self
from uuid import UUID

from app.modules.customers.domain.errors import (
    InvalidAddressError,
    InvalidCustomerNameError,
    InvalidPostalCodeError,
    InvalidRfcError,
)
from app.shared.domain.text import optional_text, required_text

MAX_NAME_LENGTH = 160
MAX_ADDRESS_LENGTH = 300
POSTAL_CODE_LENGTH = 5
MAX_RFC_LENGTH = 13
POSTAL_CODE_PATTERN = r"[0-9]{5}"
# Mexican tax id: 12 characters for a company, 13 for a person. Lowercase is accepted and stored uppercase.
RFC_PATTERN = r"[A-Za-z0-9&Ññ]{12,13}"

AUDIT_ENTITY = "customer"

_POSTAL_CODE = re.compile(POSTAL_CODE_PATTERN)
_RFC = re.compile(RFC_PATTERN)
_PHONE_SEARCH = re.compile(r"[0-9 +\-()]*[0-9][0-9 +\-()]*")
_NOT_A_DIGIT = re.compile(r"[^0-9]")


def normalize_name(raw: str) -> str:
    return required_text(raw, MAX_NAME_LENGTH, InvalidCustomerNameError)


def normalize_address(raw: str) -> str | None:
    return optional_text(raw, MAX_ADDRESS_LENGTH, InvalidAddressError)


def normalize_postal_code(raw: str) -> str | None:
    code = raw.strip()
    if not code:
        return None
    if _POSTAL_CODE.fullmatch(code) is None:
        raise InvalidPostalCodeError
    return code


def normalize_rfc(raw: str) -> str | None:
    rfc = raw.strip()
    if not rfc:
        return None
    # Checked before uppercasing: `upper()` turns some foreign letters into plain ones.
    if _RFC.fullmatch(rfc) is None:
        raise InvalidRfcError
    return rfc.upper()


def phone_digits(phone: str) -> str:
    return _NOT_A_DIGIT.sub("", phone)


@dataclass(frozen=True)
class Customer:
    """Only the name is needed: it is what the workshop recognizes the customer by."""

    id: UUID
    name: str
    phone: str | None
    address: str | None
    postal_code: str | None
    rfc: str | None
    created_at: datetime

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares."""
        return {
            "name": self.name,
            "phone": self.phone,
            "address": self.address,
            "postal_code": self.postal_code,
            "rfc": self.rfc,
        }


@dataclass(frozen=True)
class CustomerSearch:
    """What a listing looks for: `text` inside the name or the RFC, ignoring case, or `digits` inside the phone.

    `digits` is set only when the search is written like a phone number; the "1" of "Customer 1"
    must not bring every phone that has a 1.
    """

    text: str
    digits: str | None

    @classmethod
    def parse(cls, raw: str | None) -> Self | None:
        """Blank text is no search at all."""
        text = (raw or "").strip()
        if not text:
            return None
        return cls(text=text, digits=phone_digits(text) if _PHONE_SEARCH.fullmatch(text) else None)

    def matches(self, customer: Customer) -> bool:
        needle = self.text.lower()
        return (
            needle in customer.name.lower()
            or needle in (customer.rfc or "").lower()
            or (self.digits is not None and self.digits in phone_digits(customer.phone or ""))
        )
