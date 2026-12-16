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


class InvalidStatusNoteError(InvalidValueError):
    detail = "Invalid status note"


class InvalidPaymentMethodError(InvalidValueError):
    detail = "Invalid payment method"


class InvalidNoticeDateError(InvalidValueError):
    detail = "Invalid notice date"


class InvalidPaymentDateError(InvalidValueError):
    detail = "Invalid payment date"


class InvalidPaymentAmountError(InvalidValueError):
    detail = "Invalid payment amount"


class OrderNotFoundError(NotFoundError):
    detail = "Order not found"


class DamageMarkNotFoundError(NotFoundError):
    detail = "Damage mark not found"


class WorkItemNotFoundError(NotFoundError):
    detail = "Work item not found"


class PaymentNotFoundError(NotFoundError):
    detail = "Payment not found"


class NotificationNotFoundError(NotFoundError):
    detail = "Notice not found"


class TooManyWorkItemsError(ConflictError):
    detail = "This order already has the most work items allowed"


class WorkItemClosedError(ConflictError):
    detail = "A finished or cancelled work item cannot be edited"


class WorkStatusChangeNotAllowedError(ConflictError):
    detail = "That status change is not allowed"


class UnfinishedWorkError(ConflictError):
    detail = "An order with unfinished work cannot be delivered"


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


class ReceptionInFutureError(ConflictError):
    """A conflict, not an invalid value: the same date is fine once it has come."""

    detail = "The reception date cannot be in the future"


class ReceptionAfterStatusChangeError(ConflictError):
    detail = "The reception date cannot be after the first change of status"


class ReceptionAfterNoticeError(ConflictError):
    detail = "The reception date cannot be after the first notice to the customer"


class VehicleOfAnotherCustomerError(ConflictError):
    detail = "The vehicle does not belong to that customer"


class VehicleAlreadyReceivedError(ConflictError):
    detail = "That vehicle already has an open order"


class FolioAlreadyTakenError(ConflictError):
    detail = "That folio number was just taken; try again"


class ReceptionRequestReusedError(ConflictError):
    detail = "That reception was already stored with other data"


class OrderClosedError(ConflictError):
    detail = "A cancelled or delivered order cannot be edited"


class OrderStatusChangeNotAllowedError(ConflictError):
    detail = "That status change is not allowed"


class NoticeBeforeFinishedError(ConflictError):
    detail = "The customer is notified once the work is finished"


class NoPhoneToNotifyError(ConflictError):
    """Neither the notice, nor the order, nor the customer says where to call or write."""

    detail = "There is no phone to notify"


class NoticeOutsideStayError(ConflictError):
    """A conflict, not an invalid value: the date is fine by itself and wrong only for that order."""

    detail = "The notice date is outside the stay of the vehicle"


class TooManyNotificationsError(ConflictError):
    detail = "This order already has the most notices allowed"


class NotificationAlreadyCancelledError(ConflictError):
    detail = "That notice is already cancelled"


class OrderCancelledError(ConflictError):
    detail = "A cancelled order takes no payments"


class PaymentInFutureError(ConflictError):
    """A conflict, not an invalid value: the date is fine by itself and wrong only next to the clock."""

    detail = "The payment date cannot be in the future"


class PaymentLongBeforeReceptionError(ConflictError):
    """A conflict, not an invalid value: the date is fine by itself and wrong only for that order."""

    detail = "The payment date cannot be more than 30 days before the reception"


class PaymentAboveDebtError(ConflictError):
    detail = "The payment is more than what is owed"


class PaymentRequestReusedError(ConflictError):
    detail = "That payment request was already used with other data"


class TooManyPaymentsError(ConflictError):
    detail = "This order already has the most payments allowed"


class PaymentAlreadyCancelledError(ConflictError):
    detail = "That payment is already cancelled"
