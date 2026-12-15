"""The private link of the customer: how its token is made and what the link shares."""

import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime

_TOKEN_BYTES = 32
# What `secrets.token_urlsafe` makes of 32 bytes.
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def new_tracking_token() -> str:
    """256 random bits: whoever does not have the link cannot guess it."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def is_tracking_token(text: str) -> bool:
    """Whether the text could be a token at all. Anything else belongs to no order."""
    return _TOKEN.fullmatch(text) is not None


@dataclass(frozen=True)
class TrackingLink:
    """The link an order has now. Whoever holds the token sees the order, so it is never printed."""

    token: str = field(repr=False)
    created_at: datetime


@dataclass(frozen=True)
class SharedLink:
    """The link as the staff sends it: its full address and a message ready to paste."""

    url: str = field(repr=False)
    message: str = field(repr=False)
    created_at: datetime

    @classmethod
    def of(cls, link: TrackingLink, public_url: str, vehicle_name: str) -> "SharedLink":
        url = f"{public_url}/t/{link.token}"
        return cls(
            url=url,
            message=f"Puedes ver el estado de tu vehículo {vehicle_name} en este enlace: {url}",
            created_at=link.created_at,
        )
