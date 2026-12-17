"""HTTP shapes of a user. The output never carries the password hash or the session version."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool

from app.modules.users.application.use_cases import CreateUserCommand, UpdateUserCommand
from app.modules.users.domain.user import (
    EMAIL_PATTERN,
    MAX_EMAIL_LENGTH,
    MAX_NAME_LENGTH,
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    Role,
    User,
    normalize_email,
    normalize_name,
)
from app.shared.domain.pagination import Page

# The patterns describe to API clients what the domain rules accept; the rules themselves decide.
_NAME_PATTERN = r"^[^\x00-\x1f\x7f]*[^\s\x00-\x1f\x7f][^\x00-\x1f\x7f]*$"

Name = Annotated[
    str, Field(min_length=1, max_length=MAX_NAME_LENGTH, pattern=_NAME_PATTERN), AfterValidator(normalize_name)
]
Email = Annotated[
    str, Field(max_length=MAX_EMAIL_LENGTH, pattern=rf"^ *{EMAIL_PATTERN} *$"), AfterValidator(normalize_email)
]
Password = Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserCreate(_Input):
    name: Name
    email: Email
    password: Password
    role: Role
    is_active: StrictBool = True

    def to_command(self) -> CreateUserCommand:
        return CreateUserCommand(
            name=self.name, email=self.email, password=self.password, role=self.role, is_active=self.is_active
        )


class UserUpdate(_Input):
    """Send only the fields to change; a missing or null field is left as it is."""

    name: Name | None = None
    email: Email | None = None
    password: Password | None = None
    role: Role | None = None
    is_active: StrictBool | None = None

    def to_command(self) -> UpdateUserCommand:
        return UpdateUserCommand(
            name=self.name, email=self.email, password=self.password, role=self.role, is_active=self.is_active
        )


class UserOut(BaseModel):
    id: UUID
    name: str
    email: str
    role: Role
    is_active: bool
    created_at: datetime

    @classmethod
    def from_domain(cls, user: User) -> Self:
        return cls(
            id=user.id,
            name=user.name,
            email=user.email,
            role=user.role,
            is_active=user.is_active,
            created_at=user.created_at,
        )


class UserPage(BaseModel):
    """`total` counts every user, not only the ones in `items`; `next_cursor` is null on the last page."""

    items: list[UserOut]
    total: int
    next_cursor: UUID | None

    @classmethod
    def from_domain(cls, page: Page[User]) -> Self:
        return cls(
            items=[UserOut.from_domain(user) for user in page.items],
            total=page.total,
            next_cursor=page.next_cursor,
        )
