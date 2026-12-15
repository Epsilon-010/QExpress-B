"""Correcting when a vehicle was received: what was recorded later has to stay later."""

from collections.abc import Iterable
from datetime import datetime

from app.modules.orders.domain.errors import ReceptionAfterNoticeError, ReceptionAfterStatusChangeError
from app.modules.orders.domain.notification import OrderNotification, first_notice_date
from app.modules.orders.domain.order import StatusChange
from app.modules.orders.domain.payment import Payment, ensure_paid_near_reception


def ensure_reception_fits(
    received_at: datetime,
    history: Iterable[StatusChange],
    notices: Iterable[OrderNotification],
    payments: Iterable[Payment],
) -> None:
    """Refuse a reception later than the first change of status or the first notice, or too far after a payment.

    The first step of the history is the reception itself and moves with it. Cancelled notices and
    payments do not count.
    """
    if any(change.from_status is not None and change.changed_at < received_at for change in history):
        raise ReceptionAfterStatusChangeError
    told = first_notice_date(notices)
    if told is not None and told < received_at:
        raise ReceptionAfterNoticeError
    for payment in payments:
        if not payment.is_cancelled:
            ensure_paid_near_reception(payment.paid_at, received_at)
