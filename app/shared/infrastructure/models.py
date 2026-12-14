"""Every table of the system, imported in one place so Alembic sees the whole schema."""

from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.auth.infrastructure.models import LoginAttemptModel, RefreshTokenModel
from app.modules.users.infrastructure.models import UserModel

__all__ = ["AuditLogModel", "LoginAttemptModel", "RefreshTokenModel", "UserModel"]
