from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text

# Filled by the migrations, not by the tests: emptying it would leave every later test without catalog.
SEEDED_TABLES = ("alembic_version", "inventory_concepts")


@pytest.fixture
def clean_database(engine: Engine) -> Iterator[None]:
    """Empty every table the tests write once the test is over; the seeded catalogs stay."""
    yield
    with engine.begin() as connection:
        tables = connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> ALL(:seeded)"),
            {"seeded": list(SEEDED_TABLES)},
        ).scalars()
        names = ", ".join(f'"{name}"' for name in tables)
        if names:
            connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
