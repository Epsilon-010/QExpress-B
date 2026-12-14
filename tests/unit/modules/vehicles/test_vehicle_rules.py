import string
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.vehicles.domain.errors import (
    InvalidBrandError,
    InvalidColorError,
    InvalidEngineNumberError,
    InvalidModelError,
    InvalidPlatesError,
    InvalidVehicleTypeError,
    InvalidVinError,
)
from app.modules.vehicles.domain.vehicle import (
    Vehicle,
    VehicleSearch,
    normalize_brand,
    normalize_color,
    normalize_engine_number,
    normalize_model,
    normalize_plates,
    normalize_type,
    normalize_vin,
)

ALPHANUMERIC = string.ascii_letters + string.digits
padding = st.text(" \t\n", max_size=3)
separators = st.text(" -", max_size=2)
CUSTOMER_ID = UUID("0b0f3c0e-3f0e-4a57-8f0e-2d1c9d3f4a10")


def _vehicle(**changes: object) -> Vehicle:
    vehicle = Vehicle(
        id=uuid4(),
        customer_id=CUSTOMER_ID,
        brand="Nissan",
        model="Versa",
        type="sedan",
        color="red",
        plates="ABC1234",
        vin="3N1CN7AD5KL812345",
        engine_number="HR16-123456",
        created_at=datetime(2026, 12, 14, tzinfo=UTC),
    )
    return replace(vehicle, **changes)  # type: ignore[arg-type]  # test helper forwards known fields


@pytest.mark.parametrize(
    ("rule", "error", "detail", "limit"),
    [
        (normalize_brand, InvalidBrandError, "Invalid brand", 60),
        (normalize_model, InvalidModelError, "Invalid model", 60),
    ],
    ids=["brand", "model"],
)
def test_brand_and_model_are_trimmed_and_have_between_1_and_60_characters(
    rule: object, error: type[Exception], detail: str, limit: int
) -> None:
    assert callable(rule)
    assert rule("  Versa ") == "Versa"
    assert rule("x" * limit) == "x" * limit
    for raw in ["", "   ", "x" * (limit + 1), "bad\x00value"]:
        with pytest.raises(error, match=detail):
            rule(raw)


@pytest.mark.parametrize(
    ("rule", "error", "detail", "limit"),
    [
        (normalize_type, InvalidVehicleTypeError, "Invalid type", 60),
        (normalize_color, InvalidColorError, "Invalid color", 40),
        (normalize_engine_number, InvalidEngineNumberError, "Invalid engine number", 40),
    ],
    ids=["type", "color", "engine_number"],
)
def test_type_color_and_engine_number_are_optional_trimmed_and_limited(
    rule: object, error: type[Exception], detail: str, limit: int
) -> None:
    assert callable(rule)
    assert rule("  pickup ") == "pickup"
    assert rule("x" * limit) == "x" * limit
    assert rule("   ") is None
    for raw in ["x" * (limit + 1), "bad\x00value"]:
        with pytest.raises(error, match=detail):
            rule(raw)


@given(st.lists(st.tuples(st.sampled_from(ALPHANUMERIC), separators), min_size=1, max_size=15), separators, padding)
def test_plates_are_stored_uppercase_without_spaces_or_dashes(
    pieces: list[tuple[str, str]], leading: str, outer: str
) -> None:
    characters = "".join(character for character, _ in pieces)
    raw = outer + leading + "".join(character + separator for character, separator in pieces) + outer

    normalized = normalize_plates(raw)

    assert normalized == characters.upper()
    assert normalize_plates(characters.upper()) == normalized


@pytest.mark.parametrize(
    "raw", ["A" * 16, "abc 123 def 456 ghi 7", "ABC_123", "ABC.123", "-", " - - ", "ÁBC123", "ABC12ß"]
)
def test_plates_with_more_than_15_characters_or_other_symbols_are_rejected(raw: str) -> None:
    with pytest.raises(InvalidPlatesError, match="Invalid plates"):
        normalize_plates(raw)


@given(st.text(ALPHANUMERIC, min_size=5, max_size=17), padding, padding)
def test_a_vin_of_5_to_17_letters_and_digits_is_stored_trimmed_and_uppercase(vin: str, left: str, right: str) -> None:
    normalized = normalize_vin(f"{left}{vin}{right}")

    assert normalized == vin.upper()
    assert normalize_vin(vin.upper()) == normalized


@given(st.text(ALPHANUMERIC, min_size=1, max_size=24).filter(lambda raw: not 5 <= len(raw) <= 17))
def test_a_vin_of_another_length_is_rejected(raw: str) -> None:
    with pytest.raises(InvalidVinError, match="Invalid serial number"):
        normalize_vin(raw)


@pytest.mark.parametrize("raw", ["3N1CN-7AD5", "3N1CN 7AD5", "3N1CÑ7AD5", "3N1CN7AD5\u0131", "3N1CN7AD5."])
def test_a_vin_with_other_characters_is_rejected(raw: str) -> None:
    with pytest.raises(InvalidVinError, match="Invalid serial number"):
        normalize_vin(raw)


@pytest.mark.parametrize("raw", ["", "   ", "\t"])
def test_blank_plates_or_vin_are_no_value(raw: str) -> None:
    assert normalize_plates(raw) is None
    assert normalize_vin(raw) is None


def test_the_audit_snapshot_of_a_vehicle_names_its_business_fields() -> None:
    assert _vehicle(color=None).audit_snapshot() == {
        "customer_id": str(CUSTOMER_ID),
        "brand": "Nissan",
        "model": "Versa",
        "type": "sedan",
        "color": None,
        "plates": "ABC1234",
        "vin": "3N1CN7AD5KL812345",
        "engine_number": "HR16-123456",
    }


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_a_blank_search_is_no_search(raw: str | None) -> None:
    assert VehicleSearch.parse(raw) is None


@pytest.mark.parametrize(
    ("raw", "found"),
    [
        ("nissan", True),
        (" VERS ", True),
        ("Nissan Versa", True),
        ("Versa Nissan", False),
        ("abc-12 34", True),
        ("c12", True),
        ("3n1cn7", True),
        ("kl 812345", True),
        ("XYZ", False),
        ("sedan", False),
        ("red", False),
        ("-", False),
    ],
)
def test_a_search_matches_brand_and_model_as_text_and_plates_or_vin_normalized(raw: str, found: bool) -> None:
    criteria = VehicleSearch.parse(raw)

    assert criteria is not None
    assert criteria.matches(_vehicle()) is found


def test_a_search_does_not_fail_on_a_vehicle_without_plates_or_vin() -> None:
    criteria = VehicleSearch.parse("abc")

    assert criteria is not None
    assert criteria.matches(_vehicle(plates=None, vin=None)) is False
