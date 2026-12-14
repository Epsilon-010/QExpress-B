from sqlalchemy import Boolean, CheckConstraint, Integer, String, true
from sqlalchemy.orm import Mapped, mapped_column

from app.modules.users.domain.user import MAX_EMAIL_LENGTH, MAX_NAME_LENGTH, Role
from app.shared.infrastructure.database import Base, CreatedAt, UUIDPrimaryKey

_ROLES = ", ".join(f"'{role.value}'" for role in Role)


class UserModel(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(f"role IN ({_ROLES})", name="role"),)

    name: Mapped[str] = mapped_column(String(MAX_NAME_LENGTH))
    # Stored trimmed and lowercased, so this unique constraint is what guarantees one account per email.
    email: Mapped[str] = mapped_column(String(MAX_EMAIL_LENGTH), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    session_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
