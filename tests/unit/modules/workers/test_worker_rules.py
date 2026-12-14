from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.modules.workers.domain.errors import InvalidSpecialtyError, InvalidWorkerNameError
from app.modules.workers.domain.worker import Worker, normalize_name, normalize_specialty


def test_a_worker_name_is_trimmed_and_has_between_1_and_120_characters() -> None:
    assert normalize_name("  Worker 1 ") == "Worker 1"
    assert normalize_name("x" * 120) == "x" * 120
    for raw in ["", "   ", "x" * 121, "bad\x00name"]:
        with pytest.raises(InvalidWorkerNameError, match="Invalid name"):
            normalize_name(raw)


def test_a_specialty_is_optional_trimmed_and_has_at_most_120_characters() -> None:
    assert normalize_specialty("  Brakes ") == "Brakes"
    assert normalize_specialty("x" * 120) == "x" * 120
    assert normalize_specialty("   ") is None
    for raw in ["x" * 121, "bad\x1fvalue"]:
        with pytest.raises(InvalidSpecialtyError, match="Invalid specialty"):
            normalize_specialty(raw)


def test_the_audit_snapshot_of_a_worker_names_its_business_fields() -> None:
    worker = Worker(
        id=uuid4(),
        name="Worker 1",
        phone="5551234567",
        specialty=None,
        is_active=True,
        created_at=datetime(2026, 12, 14, tzinfo=UTC),
    )

    assert worker.audit_snapshot() == {"name": "Worker 1", "phone": "5551234567", "specialty": None, "is_active": True}
