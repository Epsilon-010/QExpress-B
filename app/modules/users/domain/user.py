"""A person with access to the system, and the rules about its data."""

import re
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.modules.users.domain.errors import InvalidEmailError, InvalidNameError, WeakPasswordError

MAX_NAME_LENGTH = 120
MAX_EMAIL_LENGTH = 254
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 128
EMAIL_PATTERN = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+"

AUDIT_ENTITY = "user"
AUDIT_SECRET_FIELDS = frozenset({"password"})

_EMAIL = re.compile(EMAIL_PATTERN)
_LAST_CONTROL_CHARACTER = 31
_DELETE_CHARACTER = 127


class Role(StrEnum):
    ADMIN = "admin"
    STAFF = "staff"


def normalize_email(raw: str) -> str:
    """Emails are compared and stored trimmed and lowercased."""
    email = raw.strip().lower()
    if len(email) > MAX_EMAIL_LENGTH or _EMAIL.fullmatch(email) is None:
        raise InvalidEmailError
    return email


def _is_control(char: str) -> bool:
    return ord(char) <= _LAST_CONTROL_CHARACTER or ord(char) == _DELETE_CHARACTER


def normalize_name(raw: str) -> str:
    name = raw.strip()
    if not name or len(name) > MAX_NAME_LENGTH or any(_is_control(char) for char in name):
        raise InvalidNameError
    return name


def validate_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPasswordError(f"The password must have at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise WeakPasswordError(f"The password must have at most {MAX_PASSWORD_LENGTH} characters")
    return password


@dataclass(frozen=True)
class User:
    id: UUID
    name: str
    email: str
    password_hash: str
    role: Role
    is_active: bool
    session_version: int
    created_at: datetime

    def with_changes(
        self,
        *,
        name: str | None = None,
        email: str | None = None,
        role: Role | None = None,
        is_active: bool | None = None,
        password_hash: str | None = None,
    ) -> "User":
        """Apply the given changes (`None` keeps a field).

        A new password, role or active flag bumps `session_version`, which closes the open sessions.
        """
        changed = replace(
            self,
            name=self.name if name is None else name,
            email=self.email if email is None else email,
            role=self.role if role is None else role,
            is_active=self.is_active if is_active is None else is_active,
            password_hash=self.password_hash if password_hash is None else password_hash,
        )
        closes_sessions = (
            changed.password_hash != self.password_hash
            or changed.role is not self.role
            or changed.is_active is not self.is_active
        )
        return replace(changed, session_version=self.session_version + 1) if closes_sessions else changed

    def audit_snapshot(self) -> dict[str, object]:
        """Fields the audit trail compares. `password` is a secret field: only the fact that it changed is kept."""
        return {
            "name": self.name,
            "email": self.email,
            "role": self.role.value,
            "is_active": self.is_active,
            "password": self.password_hash,
        }


def _is_active_admin(user: User | None) -> bool:
    return user is not None and user.is_active and user.role is Role.ADMIN


def removes_an_active_admin(before: User, after: User | None) -> bool:
    """Whether going from `before` to `after` (`None` means deleted) leaves one active admin fewer."""
    return _is_active_admin(before) and not _is_active_admin(after)
