from app.shared.domain.errors import InvalidValueError, NotFoundError


class InvalidWorkerNameError(InvalidValueError):
    detail = "Invalid name"


class InvalidSpecialtyError(InvalidValueError):
    detail = "Invalid specialty"


class WorkerNotFoundError(NotFoundError):
    detail = "Worker not found"
