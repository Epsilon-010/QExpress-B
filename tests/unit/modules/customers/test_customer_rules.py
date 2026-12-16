import string
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.customers.domain.customer import (
    Customer,
    CustomerSearch,
    normalize_address,
    normalize_name,
    normalize_postal_code,
    normalize_rfc,
)
from app.modules.customers.domain.errors import (
    InvalidAddressError,
    InvalidCustomerNameError,
    InvalidPostalCodeError,
    InvalidRfcError,
)

padding = st.text(" \t\n", max_size=3)
RFC_CHARACTERS = string.ascii_letters + string.digits + "&Ññ"


def _customer(**changes: object) -> Customer:
    customer = Customer(
        id=uuid4(),
        name="Customer 1",
        phone="(555) 123-4567",
        address="1 Main Street",
        postal_code="01000",
        rfc="XAXX010101000",
        created_at=datetime(2026, 12, 14, tzinfo=UTC),
    )
    return replace(customer, **changes)  # type: ignore[arg-type]  # test helper forwards known fields


def test_a_customer_name_is_trimmed_and_has_between_1_and_160_characters() -> None:
    assert normalize_name("  Customer 1 ") == "Customer 1"
    assert normalize_name("x" * 160) == "x" * 160
    for raw in ["", "   ", "x" * 161, "bad\x00name"]:
        with pytest.raises(InvalidCustomerNameError, match="Invalid name"):
            normalize_name(raw)


def test_an_address_is_optional_trimmed_and_has_at_most_300_characters() -> None:
    assert normalize_address(" 1 Main Street ") == "1 Main Street"
    assert normalize_address("x" * 300) == "x" * 300
    assert normalize_address("  ") is None
    for raw in ["x" * 301, "two\nlines"]:
        with pytest.raises(InvalidAddressError, match="Invalid address"):
            normalize_address(raw)


@given(st.text("0123456789", min_size=5, max_size=5), padding, padding)
def test_a_postal_code_of_five_digits_is_kept_trimmed(code: str, left: str, right: str) -> None:
    assert normalize_postal_code(f"{left}{code}{right}") == code


@given(st.text(string.printable, max_size=8).filter(lambda raw: raw.strip() != ""))
def test_anything_else_is_not_a_postal_code(raw: str) -> None:
    trimmed = raw.strip()
    if len(trimmed) == 5 and all(char in "0123456789" for char in trimmed):
        assert normalize_postal_code(raw) == trimmed
    else:
        with pytest.raises(InvalidPostalCodeError, match="Invalid postal code"):
            normalize_postal_code(raw)


@pytest.mark.parametrize("raw", ["1234", "123456", "12a45", "12 45", "١٢٣٤٥"])
def test_a_postal_code_that_is_not_exactly_five_digits_is_rejected(raw: str) -> None:
    with pytest.raises(InvalidPostalCodeError, match="Invalid postal code"):
        normalize_postal_code(raw)


@given(st.text(RFC_CHARACTERS, min_size=12, max_size=13), padding, padding)
def test_an_rfc_of_12_or_13_allowed_characters_is_stored_trimmed_and_uppercase(rfc: str, left: str, right: str) -> None:
    normalized = normalize_rfc(f"{left}{rfc}{right}")

    assert normalized == rfc.upper()
    assert normalize_rfc(rfc.upper()) == normalized


@given(st.text(RFC_CHARACTERS, min_size=1, max_size=20).filter(lambda raw: len(raw) not in (12, 13)))
def test_an_rfc_of_another_length_is_rejected(raw: str) -> None:
    with pytest.raises(InvalidRfcError, match="Invalid RFC"):
        normalize_rfc(raw)


@pytest.mark.parametrize(
    "raw", ["XAXX-10101000", "XAXX 10101000", "XAXX01010100é", "XAXX01010100ß", "XAXX0101010\u01310"]
)
def test_an_rfc_with_other_characters_is_rejected(raw: str) -> None:
    with pytest.raises(InvalidRfcError, match="Invalid RFC"):
        normalize_rfc(raw)


@pytest.mark.parametrize("raw", ["", "   ", "\t"])
def test_a_blank_postal_code_or_rfc_is_no_value(raw: str) -> None:
    assert normalize_postal_code(raw) is None
    assert normalize_rfc(raw) is None


def test_the_audit_snapshot_of_a_customer_names_its_business_fields() -> None:
    assert _customer(address=None).audit_snapshot() == {
        "name": "Customer 1",
        "phone": "(555) 123-4567",
        "address": None,
        "postal_code": "01000",
        "rfc": "XAXX010101000",
    }


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_a_blank_search_is_no_search(raw: str | None) -> None:
    assert CustomerSearch.parse(raw) is None


@pytest.mark.parametrize(
    ("raw", "found"),
    [
        ("customer", True),
        (" TOMER 1 ", True),
        ("Customer 2", False),
        ("xaxx01", True),
        ("555123", True),
        ("555 12", True),
        ("(555) 123-4567", True),
        ("5551234568", False),
        ("+-", False),
        # The digit of a text search is not looked up in the phones.
        ("Other 5", False),
    ],
)
def test_a_search_matches_name_or_rfc_as_text_and_the_phone_by_its_digits(raw: str, found: bool) -> None:
    criteria = CustomerSearch.parse(raw)

    assert criteria is not None
    assert criteria.matches(_customer()) is found


@pytest.mark.parametrize("raw", ["xaxx", "555"])
def test_a_search_does_not_fail_on_a_customer_without_phone_or_rfc(raw: str) -> None:
    criteria = CustomerSearch.parse(raw)

    assert criteria is not None
    assert criteria.matches(_customer(phone=None, rfc=None)) is False
