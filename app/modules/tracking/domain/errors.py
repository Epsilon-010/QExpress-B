from app.shared.domain.errors import NotFoundError, RateLimitedError


class TrackedOrderNotFoundError(NotFoundError):
    """One answer for a token that never existed and for one that was replaced, so they cannot be told apart."""

    detail = "This link is not valid"


class TooManyLookupsError(RateLimitedError):
    detail = "Too many attempts; try again later"
