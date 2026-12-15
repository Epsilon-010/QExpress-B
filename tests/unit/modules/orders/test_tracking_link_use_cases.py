from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.orders.application.use_cases import GenerateTrackingLink, GetOrder, OrderDetail
from app.modules.orders.domain.errors import OrderNotFoundError
from app.modules.orders.domain.order import OrderStatus
from app.modules.orders.domain.tracking import TrackingLink, is_tracking_token, new_tracking_token
from tests.unit.modules.fakes import audit_trail
from tests.unit.modules.orders.test_order_use_cases import PUBLIC_URL, World


def _generate(world: World, order_id: UUID, actor_id: UUID | None = None) -> OrderDetail:
    return GenerateTrackingLink(
        world.uow, world.orders, world.details, audit_trail(world.log, world.clock), world.clock
    )(actor_id or world.advisor.id, order_id)


def _token(world: World, order_id: UUID) -> str:
    link = world.orders.rows[order_id].tracking
    assert link is not None
    return link.token


def test_a_token_is_long_safe_in_an_address_and_never_the_same() -> None:
    tokens = {new_tracking_token() for _ in range(200)}

    assert len(tokens) == 200
    assert all(is_tracking_token(token) for token in tokens)
    assert {len(token) for token in tokens} == {43}  # 256 bits


@pytest.mark.parametrize(
    "text", ["", "a" * 42, "a" * 44, "a" * 42 + "\x00", "a" * 42 + "ñ", "a" * 42 + "/", "a" * 43 + "\n"]
)
def test_text_that_no_link_could_carry_is_not_a_token(text: str) -> None:
    assert not is_tracking_token(text)


def test_the_token_is_not_written_where_the_link_is_printed() -> None:
    token = new_tracking_token()

    assert token not in repr(TrackingLink(token=token, created_at=World().clock()))


def test_an_order_has_no_link_until_it_is_generated() -> None:
    world = World()

    assert world.create().tracking_link is None


def test_generating_the_link_stores_it_and_answers_the_address_and_the_message_to_share() -> None:
    world = World()
    order, other = world.stored(), world.stored()
    admin = world.user("Admin 1")
    world.clock.advance(timedelta(hours=1))

    detail = _generate(world, order.id, admin.id)

    url = f"{PUBLIC_URL}/t/{_token(world, order.id)}"
    assert detail.tracking_link is not None
    assert detail.tracking_link.url == url
    assert detail.tracking_link.message == f"Puedes ver el estado de tu vehículo Nissan Versa en este enlace: {url}"
    assert detail.tracking_link.created_at == world.clock()
    assert GetOrder(world.orders, world.details)(order.id) == detail
    assert replace(world.orders.rows[order.id], tracking=None) == order
    assert world.orders.rows[other.id].tracking is None
    assert (world.uow.commits, world.orders.locked) == (1, [order.id])


def test_the_audit_entry_says_when_the_link_was_generated_and_never_the_token() -> None:
    world = World()
    order = world.stored()
    first = world.clock().isoformat()
    _generate(world, order.id)
    old_token = _token(world, order.id)
    world.clock.advance(timedelta(hours=1))
    _generate(world, order.id)

    assert [(entry.action, entry.entity_type, entry.entity_id, entry.order_id) for entry in world.log.entries] == [
        (AuditAction.UPDATE, "service_order", order.id, order.id)
    ] * 2
    assert [entry.changes for entry in world.log.entries] == [
        {"tracking_token_created_at": {"before": None, "after": first}},
        {"tracking_token_created_at": {"before": first, "after": world.clock().isoformat()}},
    ]
    assert old_token not in repr(world.log.entries)


def test_generating_it_again_replaces_the_link() -> None:
    world = World()
    order = world.stored()
    _generate(world, order.id)
    old = _token(world, order.id)

    _generate(world, order.id)

    assert _token(world, order.id) != old
    assert world.orders.find_by_tracking_token(old) is None


@pytest.mark.parametrize("status", [OrderStatus.DELIVERED, OrderStatus.CANCELLED])
def test_a_closed_order_still_gets_a_link_so_a_shared_one_can_be_replaced(status: OrderStatus) -> None:
    world = World()
    order = world.with_status(world.stored(), status)

    assert _generate(world, order.id).tracking_link is not None


def test_the_link_of_an_unknown_order_is_not_found() -> None:
    world = World()

    with pytest.raises(OrderNotFoundError):
        _generate(world, uuid4())

    assert (world.log.entries, world.uow.commits) == ([], 0)
