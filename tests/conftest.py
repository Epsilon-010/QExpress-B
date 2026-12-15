"""Shared fixtures: a migrated test database and an HTTP client bound to it."""

from collections.abc import Callable, Iterator

import psycopg
import pytest
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from hypothesis import HealthCheck
from hypothesis import settings as hypothesis_settings
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from alembic import command
from app.main import create_app
from app.shared.infrastructure.config import Settings, get_settings
from app.shared.infrastructure.database import get_session

# Mutation testing runs the suite instrumented and in parallel: how slow it is says nothing about the code.
hypothesis_settings.register_profile("mutation", deadline=None, suppress_health_check=[HealthCheck.too_slow])

# HTTPS, so the client sends back the `Secure` session cookies like a browser in production does.
BASE_URL = "https://testserver"


def _test_database_url() -> str:
    url = make_url(get_settings().database_url)
    return url.set(database=f"{url.database}_test").render_as_string(hide_password=False)


def _create_database_if_missing(database_url: str) -> None:
    url = make_url(database_url)
    admin_dsn = url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        exists = connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (url.database,)).fetchone()
        if exists is None:
            connection.execute(f'CREATE DATABASE "{url.database}"')


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings().model_copy(
        update={
            "database_url": _test_database_url(),
            "environment": "test",
            "cookie_secure": True,
            # The suite is one client sending far more than a person; the limit has tests of its own.
            "requests_per_minute": 1_000_000,
        }
    )


@pytest.fixture(scope="session")
def engine(settings: Settings) -> Iterator[Engine]:
    _create_database_if_missing(settings.database_url)
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    command.upgrade(config, "head")
    engine = create_engine(settings.database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def clean_database(engine: Engine) -> Iterator[None]:
    """Empty every table once the test is over."""
    yield
    _truncate_all(engine)


@pytest.fixture
def session(engine: Engine, clean_database: None) -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as session:
        yield session


def _truncate_all(engine: Engine) -> None:
    with engine.begin() as connection:
        tables = connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'")
        ).scalars()
        names = ", ".join(f'"{name}"' for name in tables)
        if names:
            connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def app(settings: Settings, session: Session) -> FastAPI:
    app = create_app(settings)
    app.dependency_overrides[get_session] = lambda: session
    return app


@pytest.fixture
def new_client(app: FastAPI) -> Iterator[Callable[..., TestClient]]:
    """Build one more client of the same app: its own cookies and, optionally, its own address."""
    clients: list[TestClient] = []

    def build(ip: str = "testclient") -> TestClient:
        client = TestClient(app, base_url=BASE_URL, raise_server_exceptions=False, client=(ip, 50000))
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.close()


@pytest.fixture
def client(new_client: Callable[..., TestClient]) -> TestClient:
    return new_client()
