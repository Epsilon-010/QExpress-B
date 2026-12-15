from app.shared.domain.errors import ConflictError, InvalidValueError, NotFoundError


class InvalidReceptionDateError(InvalidValueError):
    detail = "Invalid reception date"


class InvalidPromisedDateError(InvalidValueError):
    detail = "Invalid promised date"


class InvalidOdometerError(InvalidValueError):
    detail = "Invalid odometer"


class InvalidFuelLevelError(InvalidValueError):
    detail = "Invalid fuel level"


class InvalidTowerError(InvalidValueError):
    detail = "Invalid tower"


class InvalidColorTagError(InvalidValueError):
    detail = "Invalid color tag"


class InvalidNotesError(InvalidValueError):
    detail = "Invalid notes"


class InvalidInventoryNoteError(InvalidValueError):
    detail = "Invalid inventory note"


class InvalidInventoryAnswerError(InvalidValueError):
    pass


class UnknownInventoryConceptError(InvalidValueError):
    detail = "Unknown inventory concept"


class DuplicateInventoryConceptError(InvalidValueError):
    detail = "An inventory concept is repeated"


class InvalidDamagePositionError(InvalidValueError):
    detail = "Invalid damage mark position"


class InvalidDamageNoteError(InvalidValueError):
    detail = "Invalid damage mark note"


class InvalidWorkDescriptionError(InvalidValueError):
    detail = "Invalid work description"


class InvalidQuantityError(InvalidValueError):
    detail = "Invalid quantity"


class InvalidUnitPriceError(InvalidValueError):
    detail = "Invalid unit price"


class InvalidCancelReasonError(InvalidValueError):
    detail = "Invalid cancel reason"


class OrderNotFoundError(NotFoundError):
    detail = "Order not found"


class DamageMarkNotFoundError(NotFoundError):
    detail = "Damage mark not found"


class WorkItemNotFoundError(NotFoundError):
    detail = "Work item not found"


class TooManyWorkItemsError(ConflictError):
    detail = "This order already has the most work items allowed"


class WorkItemClosedError(ConflictError):
    detail = "A finished or cancelled work item cannot be edited"


class WorkStatusChangeNotAllowedError(ConflictError):
    detail = "That status change is not allowed"


class CancelReasonRequiredError(ConflictError):
    """A conflict, not an invalid value: the request is well formed and wrong only for that status."""

    detail = "A reason is needed to cancel"


class CancelReasonNotExpectedError(ConflictError):
    detail = "A reason is only for cancelling"


class TooManyDamageMarksError(ConflictError):
    detail = "This order already has the most damage marks allowed"


class PromisedBeforeReceptionError(ConflictError):
    """A conflict, not an invalid value: the date is fine by itself and wrong only next to the reception."""

    detail = "The promised date cannot be before the reception"


class VehicleOfAnotherCustomerError(ConflictError):
    detail = "The vehicle does not belong to that customer"


class FolioAlreadyTakenError(ConflictError):
    detail = "That folio number was just taken; try again"


class OrderClosedError(ConflictError):
    detail = "A cancelled or delivered order cannot be edited"
