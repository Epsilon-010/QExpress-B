from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from app.shared.infrastructure.database import Base, UUIDPrimaryKey


class Sample(UUIDPrimaryKey, Base):
    __tablename__ = "sample_for_identifier_tests"

    name: Mapped[str] = mapped_column()


def test_primary_key_is_a_version_4_uuid_assigned_without_the_database() -> None:
    sample = Sample(name="first")

    assert isinstance(sample.id, UUID)
    assert sample.id.version == 4


def test_each_object_gets_its_own_id() -> None:
    assert Sample(name="first").id != Sample(name="second").id


def test_an_explicit_id_is_kept() -> None:
    chosen = UUID("7c1f6c0e-6d0f-4b53-9d4c-0f3a8f1f2a11")

    assert Sample(id=chosen, name="first").id == chosen
