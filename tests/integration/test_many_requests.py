"""Many requests at once, through the real session of each request and a pool like the one in production."""

import asyncio
from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.main import create_app
from app.shared.infrastructure import database
from app.shared.infrastructure.config import Settings
from tests.integration.modules.support import PASSWORD, STAFF_EMAIL, store_user


@pytest.fixture
def small_wait(settings: Settings, clean_database: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    """The test database, giving up soon when no connection gets free instead of after 30 seconds."""
    engine = create_engine(settings.database_url, **database.POOL | {"pool_timeout": 2})
    monkeypatch.setattr(database, "get_engine", lambda: engine)
    yield engine
    engine.dispose()


def test_far_more_requests_than_connections_wait_their_turn_and_none_fails(
    settings: Settings, small_wait: Engine, session: Session
) -> None:
    store_user(session, STAFF_EMAIL)

    async def all_at_once() -> list[int]:
        transport = httpx.ASGITransport(create_app(settings), raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            await client.post("/api/v1/auth/login", json={"email": STAFF_EMAIL, "password": PASSWORD})
            # Each one reads who is calling and then the customers, with the same connection.
            calls = [client.get("/api/v1/customers") for _ in range(150)]
            return [answer.status_code for answer in await asyncio.gather(*calls)]

    codes = asyncio.run(all_at_once())

    assert codes == [200] * 150


def test_a_request_that_waits_too_long_for_its_turn_is_told_to_come_back(
    settings: Settings, small_wait: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "MAX_WAIT_SECONDS", 0.05)
    app = create_app(settings)

    async def ask_while_every_turn_is_taken() -> tuple[httpx.Response, httpx.Response]:
        turns = app.state.connection_turns
        transport = httpx.ASGITransport(app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            for _ in range(database.MAX_CONNECTIONS):
                await turns.acquire()
            busy = await client.get("/api/v1/health")
            for _ in range(database.MAX_CONNECTIONS):
                turns.release()
            return busy, await client.get("/api/v1/health")

    busy, free = asyncio.run(ask_while_every_turn_is_taken())

    assert busy.status_code == 503
    assert busy.headers["content-type"] == "application/problem+json"
    assert busy.headers["retry-after"] == "5"
    assert busy.json()["detail"] == "The system is busy; try again in a moment"
    assert free.status_code == 200


def test_a_session_that_cannot_be_created_gives_its_turn_back(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_engine() -> Engine:
        raise RuntimeError("no engine")

    monkeypatch.setattr(database, "get_engine", no_engine)
    app = create_app(settings)

    async def fail_more_times_than_there_are_turns() -> list[int]:
        monkeypatch.setattr(database, "MAX_WAIT_SECONDS", 0.05)
        transport = httpx.ASGITransport(app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            return [(await client.get("/api/v1/health")).status_code for _ in range(database.MAX_CONNECTIONS + 1)]

    assert asyncio.run(fail_more_times_than_there_are_turns()) == [500] * (database.MAX_CONNECTIONS + 1)
