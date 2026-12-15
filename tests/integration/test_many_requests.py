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
