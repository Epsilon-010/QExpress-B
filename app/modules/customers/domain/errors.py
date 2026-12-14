from app.shared.domain.errors import InvalidValueError, NotFoundError


class InvalidCustomerNameError(InvalidValueError):
    detail = "Invalid name"


class InvalidAddressError(InvalidValueError):
    detail = "Invalid address"


class InvalidPostalCodeError(InvalidValueError):
    detail = "Invalid postal code"


class InvalidRfcError(InvalidValueError):
    detail = "Invalid RFC"


class CustomerNotFoundError(NotFoundError):
    detail = "Customer not found"
