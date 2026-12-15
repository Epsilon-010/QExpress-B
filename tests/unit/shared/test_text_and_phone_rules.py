import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.shared.domain.errors import InvalidValueError
from app.shared.domain.phone import InvalidPhoneError, normalize_optional_phone, normalize_phone
from app.shared.domain.text import optional_text, required_text
from app.shared.infrastructure.http.fields import REQUIRED_TEXT_PATTERN

padding = st.text(" \t\n", max_size=3)


class InvalidLabelError(InvalidValueError):
    detail = "Invalid label"


@given(st.text("0123456789 +-()", max_size=24), padding, padding)
def test_a_phone_needs_seven_digits_and_at_most_twenty_phone_characters_and_is_kept_trimmed(
    body: str, left: str, right: str
) -> None:
    trimmed = body.strip()
    digits = sum(char in "0123456789" for char in trimmed)

    if digits >= 7 and len(trimmed) <= 20:
        assert normalize_phone(f"{left}{body}{right}") == trimmed
        assert normalize_optional_phone(f"{left}{body}{right}") == trimmed
    else:
        with pytest.raises(InvalidPhoneError, match="Invalid phone"):
            normalize_phone(f"{left}{body}{right}")


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "123456", "555-CALL-9999", "5551234567x", "1" * 21, "555\t1234567", "٥٥٥١٢٣٤٥٦٧", "555.123.4567"],
)
def test_a_phone_with_other_characters_too_few_digits_or_too_long_is_rejected(raw: str) -> None:
    with pytest.raises(InvalidPhoneError, match="Invalid phone"):
        normalize_phone(raw)


def test_the_limits_of_a_phone_are_seven_digits_and_twenty_characters() -> None:
    assert normalize_phone("1234567") == "1234567"
    assert normalize_phone("+52 (555) 123-45-67 ") == "+52 (555) 123-45-67"
    assert normalize_phone("1" * 20) == "1" * 20


@pytest.mark.parametrize("raw", ["", "   ", "\t\n"])
def test_a_blank_optional_phone_is_no_phone(raw: str) -> None:
    assert normalize_optional_phone(raw) is None


def test_an_optional_phone_that_is_not_blank_follows_the_phone_rule() -> None:
    with pytest.raises(InvalidPhoneError):
        normalize_optional_phone("12345")


@given(st.text(st.characters(min_codepoint=33, max_codepoint=126), min_size=1, max_size=10), padding, padding)
def test_required_text_is_trimmed(text: str, left: str, right: str) -> None:
    assert required_text(f"{left}{text}{right}", 10, InvalidLabelError) == text
    assert optional_text(f"{left}{text}{right}", 10, InvalidLabelError) == text


@pytest.mark.parametrize("raw", ["", "   ", "x" * 11, "bad\x00text", "bad\x1ftext", "bad\x7ftext", "two\nlines"])
def test_required_text_must_not_be_blank_too_long_or_carry_control_characters(raw: str) -> None:
    with pytest.raises(InvalidLabelError, match="Invalid label"):
        required_text(raw, 10, InvalidLabelError)


def test_the_length_limit_applies_to_the_trimmed_text() -> None:
    assert required_text("  " + "x" * 10 + "  ", 10, InvalidLabelError) == "x" * 10


@pytest.mark.parametrize("raw", ["", "   ", "\n\t "])
def test_blank_optional_text_is_no_value(raw: str) -> None:
    assert optional_text(raw, 10, InvalidLabelError) is None


@pytest.mark.parametrize("raw", ["x" * 11, "bad\x00text"])
def test_optional_text_that_is_not_blank_follows_the_text_rule(raw: str) -> None:
    with pytest.raises(InvalidLabelError):
        optional_text(raw, 10, InvalidLabelError)


def test_the_required_text_pattern_refuses_the_next_line_character_in_every_regex_dialect() -> None:
    # Pydantic counts U+0085 as a blank and JSON Schema (ECMA 262) does not: a client reading the
    # published pattern must not be told that a text made only of it is accepted.
    narrow_blanks = re.compile(REQUIRED_TEXT_PATTERN, re.ASCII)

    assert narrow_blanks.fullmatch("\u0085") is None
    assert narrow_blanks.fullmatch(" \u0085 ") is None
    assert narrow_blanks.fullmatch("Customer 1") is not None
    assert narrow_blanks.fullmatch("a\u0085b") is not None
