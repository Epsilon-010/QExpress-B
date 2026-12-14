"""A vehicle of a customer: the "vehicle" block of the paper order, without the odometer."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Self
from uuid import UUID

from app.modules.vehicles.domain.errors import (
    InvalidBrandError,
    InvalidColorError,
    InvalidEngineNumberError,
    InvalidModelError,
    InvalidPlatesError,
    InvalidVehicleTypeError,
    InvalidVinError,
)
from app.shared.domain.text import optional_text, required_text

MAX_BRAND_LENGTH = 60
MAX_MODEL_LENGTH = 60
MAX_TYPE_LENGTH = 60
MAX_COLOR_LENGTH = 40
MAX_PLATES_LENGTH = 15
MAX_VIN_LENGTH = 17
MAX_ENGINE_NUMBER_LENGTH = 40
# Plates are typed with spaces or dashes between up to 15 letters and digits; the separators are not stored.
PLATES_PATTERN = r"[ -]*(?:[A-Za-z0-9][ -]*){1,15}"
# The serial number. Old vehicles have shorter ones than the 17 characters of today.
VIN_PATTERN = r"[A-Za-z0-9]{5,17}"

AUDIT_ENTITY = "vehicle"

_PLATES = re.compile(PLATES_PATTERN)
_VIN = re.compile(VIN_PATTERN)
_SEPARATORS = re.compile(r"[\s-]")


def normalize_brand(raw: str) -> str:
    return required_text(raw, MAX_BRAND_LENGTH, InvalidBrandError)


def normalize_model(raw: str) -> str:
    return required_text(raw, MAX_MODEL_LENGTH, InvalidModelError)


def normalize_type(raw: str) -> str | None:
    return optional_text(raw, MAX_TYPE_LENGTH, InvalidVehicleTypeError)


def normalize_color(raw: str) -> str | None:
    return optional_text(raw, MAX_COLOR_LENGTH, InvalidColorError)


def normalize_engine_number(raw: str) -> str | None:
    return optional_text(raw, MAX_ENGINE_NUMBER_LENGTH, InvalidEngineNumberError)


def _compact(text: str) -> str:
    """How plates and serial numbers are compared: uppercase, without spaces or dashes."""
    return _SEPARATORS.sub("", text).upper()


def normalize_plates(raw: str) -> str | None:
    plates = raw.strip()
    if not plates:
        return None
    if _PLATES.fullmatch(plates) is None:
        raise InvalidPlatesError
    return _compact(plates)


def normalize_vin(raw: str) -> str | None:
    vin = raw.strip()
    if not vin:
        return None
    if _VIN.fullmatch(vin) is None:
        raise InvalidVinError
    return vin.upper()


@dataclass(frozen=True)
class Vehicle:
    id: UUID
    customer_id: UUID
    brand: str
    model: str
    type: str | None
    color: str | None
    plates: str | None
    vin: str | None
    engine_number: str | None
    created_at: datetime

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares."""
        return {
            "customer_id": str(self.customer_id),
            "brand": self.brand,
            "model": self.model,
            "type": self.type,
            "color": self.color,
            "plates": self.plates,
            "vin": self.vin,
            "engine_number": self.engine_number,
        }


@dataclass(frozen=True)
class VehicleSearch:
    """What a listing looks for: `text` inside "brand model", ignoring case, or `code` inside plates or VIN.

    `code` is the text written the way plates and serial numbers are stored, so "abc-12 34" finds ABC1234.
    """

    text: str
    code: str | None

    @classmethod
    def parse(cls, raw: str | None) -> Self | None:
        """Blank text is no search at all."""
        text = (raw or "").strip()
        if not text:
            return None
        return cls(text=text, code=_compact(text) or None)

    def matches(self, vehicle: Vehicle) -> bool:
        if self.text.lower() in f"{vehicle.brand} {vehicle.model}".lower():
            return True
        return self.code is not None and (self.code in (vehicle.plates or "") or self.code in (vehicle.vin or ""))
