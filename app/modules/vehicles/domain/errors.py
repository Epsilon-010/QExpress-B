from app.shared.domain.errors import ConflictError, InvalidValueError, NotFoundError


class InvalidBrandError(InvalidValueError):
    detail = "Invalid brand"


class InvalidModelError(InvalidValueError):
    detail = "Invalid model"


class InvalidVehicleTypeError(InvalidValueError):
    detail = "Invalid type"


class InvalidColorError(InvalidValueError):
    detail = "Invalid color"


class InvalidPlatesError(InvalidValueError):
    detail = "Invalid plates"


class InvalidVinError(InvalidValueError):
    detail = "Invalid serial number"


class InvalidEngineNumberError(InvalidValueError):
    detail = "Invalid engine number"


class VehicleNotFoundError(NotFoundError):
    detail = "Vehicle not found"


class OwnerOfReceivedVehicleError(ConflictError):
    detail = "The owner of a vehicle with an open order cannot change"


class VinAlreadyRegisteredError(ConflictError):
    detail = "That serial number is already registered"
