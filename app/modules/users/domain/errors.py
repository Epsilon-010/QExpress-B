from app.shared.domain.errors import ConflictError, InvalidValueError, NotFoundError


class InvalidEmailError(InvalidValueError):
    detail = "Invalid email"


class InvalidNameError(InvalidValueError):
    detail = "Invalid name"


class WeakPasswordError(InvalidValueError):
    pass


class UserNotFoundError(NotFoundError):
    detail = "User not found"


class EmailAlreadyInUseError(ConflictError):
    detail = "That email is already in use"


class LastActiveAdminError(ConflictError):
    detail = "There must be at least one active admin"


class OwnAccountDeleteError(ConflictError):
    detail = "You cannot delete your own account"


class UserHasActivityError(ConflictError):
    detail = "This user has recorded activity; deactivate it instead"
