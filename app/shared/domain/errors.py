"""Base classes for business errors. Each category maps to one HTTP status at the edge.

The message of a domain error is written for the person using the system: it is safe to show.
"""


class DomainError(Exception):
    detail = "The operation is not allowed"

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(detail or self.detail)


class InvalidValueError(DomainError, ValueError):
    """A value breaks a business rule. It is a `ValueError` so input schemas can reuse the rule."""


class AuthenticationError(DomainError):
    pass


class PermissionDeniedError(DomainError):
    pass


class NotFoundError(DomainError):
    pass


class ConflictError(DomainError):
    pass


class RateLimitedError(DomainError):
    pass
