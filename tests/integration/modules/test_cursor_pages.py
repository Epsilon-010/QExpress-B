"""Every listing is read in pages with a cursor: the id of the last row of the page before."""

from collections.abc import Callable
from datetime import timedelta
from itertools import count
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.audit.domain.audit import AuditAction
from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.users.domain.user import User
from app.shared.domain.clock import utc_now
from tests.integration.modules.support import (
    problem,
    store_customer,
    store_user,
    store_vehicle,
    store_worker,
)

API = "/api/v1"
NOW = utc_now()
LISTINGS = ["customers", "vehicles", "orders", "audit-log", "workers", "users"]

type Store = Callable[[str], UUID]


@pytest.fixture
def store(session: Session, admin_client: TestClient, admin: User) -> Store:
    """Stores one row of that listing. Pairs of rows sort the same, so only the last key tells them apart."""
    numbers = count(1)

    def entry(number: int) -> UUID:
        row = AuditLogModel(
            user_id=admin.id,
            action=AuditAction.CREATE.value,
            entity_type="worker",
            entity_id=uuid4(),
            changes={},
            created_at=NOW + timedelta(minutes=number // 2),
        )
        session.add(row)
        session.commit()
        return row.id

    def order(number: int) -> UUID:
        vehicle = store_vehicle(session, store_customer(session).id)
        body = {
            "customer_id": str(vehicle.customer_id),
            "vehicle_id": str(vehicle.id),
            "received_at": (NOW - timedelta(days=9) + timedelta(hours=number // 2)).isoformat(),
        }
        response = admin_client.post(f"{API}/orders", json=body)
        assert response.status_code == 201, response.text
        return UUID(response.json()["id"])

    def new(listing: str) -> UUID:
        number = next(numbers)
        name = f"{'Row' if number % 2 else 'rOW'} {number // 2}"
        match listing:
            case "customers":
                return store_customer(session, name).id
            case "vehicles":
                return store_vehicle(session, store_customer(session).id, brand=name).id
            case "orders":
                return order(number)
            case "audit-log":
                return entry(number)
            case "workers":
                return store_worker(session, name).id
            case _:
                return store_user(session, f"row{number}@example.com").id

    return new


def _page(client: TestClient, listing: str, **params: object) -> dict[str, Any]:
    # The orders write their own entries; only the ones of the test are read.
    if listing == "audit-log":
        params["entity_type"] = "worker"
    response = client.get(f"{API}/{listing}", params={"limit": 2} | params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.mark.parametrize("listing", LISTINGS)
def test_following_the_cursors_reads_every_row_once_and_in_order(
    admin_client: TestClient, store: Store, listing: str
) -> None:
    for _ in range(5):
        store(listing)
    everything = _page(admin_client, listing, limit=100)
    ids = [row["id"] for row in everything["items"]]
    assert (everything["total"], everything["next_cursor"]) == (len(ids), None)

    read: list[str] = []
    page = _page(admin_client, listing)
    while page["next_cursor"] is not None:
        assert (len(page["items"]), page["total"]) == (2, len(ids))
        assert page["next_cursor"] == page["items"][-1]["id"]
        read += [row["id"] for row in page["items"]]
        page = _page(admin_client, listing, cursor=page["next_cursor"])
    read += [row["id"] for row in page["items"]]

    assert page["items"]
    assert read == ids


@pytest.mark.parametrize("listing", LISTINGS)
def test_a_full_last_page_has_no_next_one(admin_client: TestClient, store: Store, listing: str) -> None:
    last = [store(listing), store(listing)]
    total = _page(admin_client, listing)["total"]

    page = _page(admin_client, listing, limit=total)

    assert (len(page["items"]), page["next_cursor"]) == (total, None)
    assert {str(row) for row in last} <= {row["id"] for row in page["items"]}


@pytest.mark.parametrize("listing", ["orders", "audit-log"])
def test_a_row_stored_while_paging_neither_repeats_nor_hides_another(
    admin_client: TestClient, store: Store, listing: str
) -> None:
    for _ in range(4):
        store(listing)
    before = [row["id"] for row in _page(admin_client, listing, limit=100)["items"]]

    first = _page(admin_client, listing)
    # The newest go first, so this one moves every other row one place.
    store(listing)
    store(listing)
    second = _page(admin_client, listing, cursor=first["next_cursor"])

    assert [row["id"] for page in (first, second) for row in page["items"]] == before


def test_a_page_goes_on_after_a_row_that_no_longer_matches_the_filter(
    admin_client: TestClient, session: Session
) -> None:
    first, second = (store_worker(session, f"Worker {number}") for number in (1, 2))
    page = admin_client.get(f"{API}/workers", params={"active": "true", "limit": 1}).json()
    assert page["next_cursor"] == str(first.id)
    assert admin_client.patch(f"{API}/workers/{first.id}", json={"is_active": False}).status_code == 200

    rest = admin_client.get(f"{API}/workers", params={"active": "true", "cursor": page["next_cursor"]}).json()

    assert ([worker["id"] for worker in rest["items"]], rest["total"]) == ([str(second.id)], 1)


@pytest.mark.parametrize("listing", LISTINGS)
def test_a_cursor_that_is_not_a_row_is_refused(admin_client: TestClient, listing: str) -> None:
    unknown = admin_client.get(f"{API}/{listing}", params={"cursor": str(uuid4())})
    invalid = admin_client.get(f"{API}/{listing}", params={"cursor": "1"})

    assert unknown.status_code == 404
    assert unknown.json() == problem(404, "Not Found", "That page no longer exists")
    assert invalid.status_code == 422
    assert invalid.json()["detail"] == "Invalid fields: cursor"


@pytest.mark.parametrize("listing", LISTINGS)
def test_no_listing_returns_more_than_one_page_when_nothing_is_asked(
    admin_client: TestClient, store: Store, listing: str
) -> None:
    for _ in range(26):
        store(listing)

    page = admin_client.get(f"{API}/{listing}").json()

    assert len(page["items"]) == 25
    assert page["total"] >= 26
    assert admin_client.get(f"{API}/{listing}", params={"limit": 101}).status_code == 422
