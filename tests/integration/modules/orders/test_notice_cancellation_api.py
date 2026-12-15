"""Cancelling a notice that was written down by mistake: the storage, the status and the trail that follow."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.orders.domain.notification import MAX_NOTIFICATIONS
from app.modules.orders.infrastructure.models import OrderNotificationModel
from app.modules.users.domain.user import User
from app.modules.vehicles.domain.vehicle import Vehicle
from tests.integration.modules.orders.test_status_payments_api import (
    DAY,
    NO_STORAGE,
    NOTICES_FULL,
    ORDERS,
    T0,
    WHY,
    _fill_notices,
    _invalid,
    _notify,
    _ok,
    _order,
    _parallel,
    _parallel_order,
    _reach,
    _read,
    _refused,
    _snapshot,
    _status,
    _timeline,
)
from tests.integration.modules.support import audit_rows, audit_summary, stored_row
from tests.unit.modules.fakes import FixedClock

ALREADY = "That notice is already cancelled"
REASON = "Wrong customer"


def _cancel(client: TestClient, order_id: object, notice_id: object, reason: object = REASON) -> Response:
    response: Response = client.post(f"{ORDERS}/{order_id}/notifications/{notice_id}/cancel", json={"reason": reason})
    return response


def test_cancelling_the_only_notice_takes_the_order_back_to_finished_without_storage(
    staff_client: TestClient, staff: User, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order_id = UUID(_order(staff_client, vehicle)["id"])
    notified = _reach(staff_client, order_id, "notified")
    [notice] = notified["notifications"]
    assert (notice["cancelled_at"], notice["cancel_reason"]) == (None, None)
    entries = len(audit_rows(session))
    clock.advance(5 * DAY)
    assert _read(staff_client, order_id)["balance"]["storage_cents"] == 30_000

    body = _ok(_cancel(staff_client, order_id, notice["id"], f"  {REASON} "))

    step = body["status_history"][-1]
    assert (step["from_status"], step["to_status"], step["changed_at"], step["changed_by"], step["note"]) == (
        "notified",
        "finished",
        "2026-12-19T09:00:00Z",
        str(staff.id),
        None,
    )
    assert body == notified | {
        "status": "finished",
        "status_history": [*notified["status_history"], step],
        "notifications": [notice | {"cancelled_at": "2026-12-19T09:00:00Z", "cancel_reason": REASON}],
        "storage": NO_STORAGE,
    }
    assert _read(staff_client, order_id) == body
    row = stored_row(session, OrderNotificationModel, notice["id"])
    assert row is not None
    assert (row.cancelled_at, row.cancel_reason, row.notified_at) == (T0 + 5 * DAY, REASON, T0)
    cancelled, moved = audit_rows(session)[entries:]
    assert audit_summary(cancelled) == (staff.id, "cancel", "order_notification", UUID(notice["id"]), order_id)
    assert cancelled.changes == {
        "cancelled_at": {"before": None, "after": "2026-12-19T09:00:00+00:00"},
        "cancel_reason": {"before": None, "after": REASON},
    }
    assert audit_summary(moved) == (staff.id, "status_change", "service_order", order_id, order_id)
    assert moved.changes == {"status": {"before": "notified", "after": "finished"}}
    # The customer can be told again, and the free days start then.
    again = _ok(_notify(staff_client, order_id), 201)
    assert (again["status"], again["storage"]["free_until"]) == ("notified", "2026-12-22T09:00:00Z")


def test_with_another_notice_the_order_stays_notified_and_the_free_days_follow_the_one_that_stands(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    first = _reach(admin_client, order["id"], "notified")["notifications"][0]
    clock.advance(2 * DAY)
    _ok(_notify(admin_client, order["id"]), 201)
    steps = _timeline(session)

    body = _ok(_cancel(admin_client, order["id"], first["id"]))

    assert body["status"] == "notified"
    assert body["storage"]["free_until"] == "2026-12-19T09:00:00Z"
    assert [notice["cancel_reason"] for notice in body["notifications"]] == [REASON, None]
    assert _timeline(session) == steps


@pytest.mark.parametrize("status", ["delivered", "cancelled"])
def test_a_notice_of_a_closed_order_is_cancelled_and_its_status_stays(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock, status: str
) -> None:
    order = _order(admin_client, vehicle)
    notice = _reach(admin_client, order["id"], "notified")["notifications"][0]
    clock.advance(5 * DAY)
    closed = _ok(_status(admin_client, order["id"], status, **({"note": WHY} if status == "cancelled" else {})))
    assert closed["storage"]["fee_cents"] == 30_000

    body = _ok(_cancel(admin_client, order["id"], notice["id"]))

    assert (body["status"], body["delivered_at"]) == (status, closed["delivered_at"])
    assert (body["status_history"], body["storage"]) == (closed["status_history"], NO_STORAGE)


def test_a_notice_is_cancelled_once_only_in_its_own_order_and_with_a_reason(
    admin_client: TestClient, spare_vehicle: Vehicle, vehicle: Vehicle, session: Session
) -> None:
    order, other = _order(admin_client, vehicle), _order(admin_client, spare_vehicle)
    notice = _reach(admin_client, order["id"], "notified")["notifications"][0]
    path = f"{ORDERS}/{order['id']}/notifications/{notice['id']}/cancel"
    untouched = _snapshot(session)

    unknown = [_cancel(admin_client, order["id"], uuid4()), _cancel(admin_client, other["id"], notice["id"])]
    bodies: list[dict[str, Any]] = [{}, {"reason": ""}, {"reason": "  "}, {"reason": "r" * 301}, {"reason": None}]
    invalid = [admin_client.post(path, json=body) for body in bodies]
    extra = admin_client.post(path, json={"reason": REASON, "cancelled_at": "2026-12-14T09:00:00Z"})

    assert all(_refused(response, "Notice not found", 404) for response in unknown)
    assert all(_invalid(response, "reason") for response in invalid)
    assert _invalid(extra, "cancelled_at")
    assert _snapshot(session) == untouched
    done = _ok(_cancel(admin_client, order["id"], notice["id"]))
    entries = len(audit_rows(session))
    assert _refused(_cancel(admin_client, order["id"], notice["id"], "Again"), ALREADY)
    assert _read(admin_client, order["id"]) == done
    assert len(audit_rows(session)) == entries


def test_a_cancelled_notice_still_takes_its_place_among_the_allowed_ones(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session
) -> None:
    order = _order(admin_client, vehicle)
    notice = _reach(admin_client, order["id"], "notified")["notifications"][0]
    _fill_notices(session, order["id"], admin.id, MAX_NOTIFICATIONS - 1)

    _ok(_cancel(admin_client, order["id"], notice["id"]))

    assert _refused(_notify(admin_client, order["id"]), NOTICES_FULL)


def test_a_notice_cancelled_many_times_at_once_is_cancelled_once(concurrent_app: FastAPI, engine: Engine) -> None:
    staff, order = _parallel_order(concurrent_app, engine, "notified")
    with Session(engine) as session:
        notice_id = session.scalar(text("SELECT id FROM order_notifications"))
    path = f"{ORDERS}/{order['id']}/notifications/{notice_id}/cancel"

    results = _parallel(concurrent_app, staff.email, 8, path, {"reason": REASON})

    assert sorted(code for code, _ in results) == [200] + [409] * 7, results
    assert {detail for code, detail in results if code == 409} == {ALREADY}
    with Session(engine) as session:
        assert _timeline(session)[-1] == ("notified", "finished", None)
        assert len(_timeline(session)) == 4


def test_the_database_refuses_a_notice_cancelled_without_its_reason(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    _reach(admin_client, _order(admin_client, vehicle)["id"], "notified")

    for half in ("cancelled_at = now()", "cancel_reason = 'x'"):
        with pytest.raises(IntegrityError, match="ck_order_notifications_cancellation"):
            session.execute(text(f"UPDATE order_notifications SET {half}"))  # noqa: S608 - fixed text
        session.rollback()


def test_the_free_days_run_from_the_earliest_notice_that_stands(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    """The case that had no way out: a notice dated too early brought the charge forward for good."""
    order = _order(admin_client, vehicle)
    _reach(admin_client, order["id"], "finished")
    clock.advance(4 * DAY)
    _ok(_notify(admin_client, order["id"]), 201)
    early = _ok(_notify(admin_client, order["id"], notified_at=T0.isoformat()), 201)
    clock.advance(timedelta(hours=1))
    charged = _read(admin_client, order["id"])

    fixed = _ok(_cancel(admin_client, order["id"], early["notifications"][0]["id"]))

    assert charged["storage"] == {"free_until": "2026-12-17T09:00:00Z", "days_charged": 2, "fee_cents": 30_000}
    assert fixed["storage"] == {"free_until": "2026-12-21T09:00:00Z", "days_charged": 0, "fee_cents": 0}
