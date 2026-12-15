from collections.abc import Iterable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.orm import Session

from app.modules.auth.domain.session import RefreshToken
from app.modules.auth.infrastructure.models import LoginAttemptModel, RefreshTokenModel


def _utc(value: datetime | None) -> datetime | None:
    return value.astimezone(UTC) if value else None


class SqlAlchemyRefreshTokenRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, token: RefreshToken) -> None:
        self._session.add(
            RefreshTokenModel(
                id=token.id,
                user_id=token.user_id,
                family_id=token.family_id,
                token_hash=token.token_hash,
                session_version=token.session_version,
                expires_at=token.expires_at,
                rotated_at=token.rotated_at,
                revoked_at=token.revoked_at,
            )
        )
        self._session.flush()

    def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        statement = select(RefreshTokenModel).where(RefreshTokenModel.token_hash == token_hash).with_for_update()
        model = self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()
        if model is None:
            return None
        return RefreshToken(
            id=model.id,
            user_id=model.user_id,
            family_id=model.family_id,
            token_hash=model.token_hash,
            session_version=model.session_version,
            expires_at=model.expires_at.astimezone(UTC),
            rotated_at=_utc(model.rotated_at),
            revoked_at=_utc(model.revoked_at),
        )

    def mark_rotated(self, token_id: UUID, at: datetime) -> None:
        self._session.execute(update(RefreshTokenModel).where(RefreshTokenModel.id == token_id).values(rotated_at=at))

    def revoke_family(self, family_id: UUID, at: datetime) -> None:
        self._session.execute(
            update(RefreshTokenModel)
            .where(RefreshTokenModel.family_id == family_id, RefreshTokenModel.revoked_at.is_(None))
            .values(revoked_at=at)
        )

    def is_family_open(self, family_id: UUID) -> bool:
        is_open = exists().where(RefreshTokenModel.family_id == family_id, RefreshTokenModel.revoked_at.is_(None))
        return bool(self._session.scalar(select(is_open)))

    def delete_expired(self, now: datetime) -> None:
        # Two logins can clean up at once: each skips the rows the other is deleting, so neither waits.
        expired = select(RefreshTokenModel.id).where(RefreshTokenModel.expires_at <= now)
        self._session.execute(
            delete(RefreshTokenModel).where(RefreshTokenModel.id.in_(expired.with_for_update(skip_locked=True)))
        )


class SqlAlchemyLoginAttemptRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock(self, keys: Iterable[str]) -> None:
        for key in sorted(keys):  # one order for everybody, so two attempts cannot deadlock
            self._session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))

    def add(self, key: str, at: datetime) -> None:
        self._session.add(LoginAttemptModel(key=key, created_at=at))
        self._session.flush()

    def delete_older_than(self, moment: datetime) -> None:
        self._session.execute(delete(LoginAttemptModel).where(LoginAttemptModel.created_at < moment))

    def count_since(self, key: str, since: datetime) -> int:
        statement = (
            select(func.count())
            .select_from(LoginAttemptModel)
            .where(LoginAttemptModel.key == key, LoginAttemptModel.created_at >= since)
        )
        return self._session.scalar(statement) or 0
