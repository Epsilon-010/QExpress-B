"""HTTP shapes of a customer."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, Field

from app.modules.customers.application.use_cases import CreateCustomerCommand, UpdateCustomerCommand
from app.modules.customers.domain.customer import (
    MAX_ADDRESS_LENGTH,
    MAX_NAME_LENGTH,
    POSTAL_CODE_PATTERN,
    RFC_PATTERN,
    Customer,
)
from app.shared.domain.pagination import Page
from app.shared.infrastructure.http.fields import (
    OPTIONAL_TEXT_PATTERN,
    REQUIRED_TEXT_PATTERN,
    Input,
    OptionalPhone,
    blank_or,
)

Name = Annotated[str, Field(min_length=1, max_length=MAX_NAME_LENGTH, pattern=REQUIRED_TEXT_PATTERN)]
Address = Annotated[str, Field(max_length=MAX_ADDRESS_LENGTH, pattern=OPTIONAL_TEXT_PATTERN)]
PostalCode = Annotated[str, Field(pattern=blank_or(rf" *{POSTAL_CODE_PATTERN} *"))]
Rfc = Annotated[str, Field(pattern=blank_or(rf" *{RFC_PATTERN} *"))]


class CustomerCreate(Input):
    """Only the name is required; any other field that is blank is stored as no value."""

    name: Name
    phone: OptionalPhone | None = None
    address: Address | None = None
    postal_code: PostalCode | None = None
    rfc: Rfc | None = None

    def to_command(self) -> CreateCustomerCommand:
        return CreateCustomerCommand(
            name=self.name, phone=self.phone, address=self.address, postal_code=self.postal_code, rfc=self.rfc
        )


class CustomerUpdate(Input):
    """Send only the fields to change; a missing or null field is left as it is.

    An empty string clears any field but the name.
    """

    name: Name | None = None
    phone: OptionalPhone | None = None
    address: Address | None = None
    postal_code: PostalCode | None = None
    rfc: Rfc | None = None

    def to_command(self) -> UpdateCustomerCommand:
        return UpdateCustomerCommand(
            name=self.name, phone=self.phone, address=self.address, postal_code=self.postal_code, rfc=self.rfc
        )


class CustomerOut(BaseModel):
    id: UUID
    name: str
    phone: str | None
    address: str | None
    postal_code: str | None
    rfc: str | None
    created_at: datetime

    @classmethod
    def from_domain(cls, customer: Customer) -> Self:
        return cls(
            id=customer.id,
            name=customer.name,
            phone=customer.phone,
            address=customer.address,
            postal_code=customer.postal_code,
            rfc=customer.rfc,
            created_at=customer.created_at,
        )


class CustomerPage(BaseModel):
    """`total` counts every match, not only the ones in `items`; `next_cursor` is null on the last page."""

    items: list[CustomerOut]
    total: int
    next_cursor: UUID | None

    @classmethod
    def from_domain(cls, page: Page[Customer]) -> Self:
        return cls(
            items=[CustomerOut.from_domain(customer) for customer in page.items],
            total=page.total,
            next_cursor=page.next_cursor,
        )
