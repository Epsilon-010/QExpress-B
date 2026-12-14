from app.shared.domain.errors import AuthenticationError, PermissionDeniedError, RateLimitedError


class InvalidCredentialsError(AuthenticationError):
    """One answer for an unknown email, a wrong password and an inactive user, so none can be told apart."""

    detail = "Invalid email or password"


class NotAuthenticatedError(AuthenticationError):
    detail = "Not authenticated"


class SessionExpiredError(AuthenticationError):
    detail = "Session expired"


class ForbiddenError(PermissionDeniedError):
    detail = "You do not have permission to do this"


class TooManyAttemptsError(RateLimitedError):
    detail = "Too many attempts; try again later"
