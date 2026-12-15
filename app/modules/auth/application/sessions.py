"""Session use cases: log in, rotate the refresh token, log out and identify the caller."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from app.modules.auth.domain.errors import (
    InvalidCredentialsError,
    NotAuthenticatedError,
    SessionExpiredError,
    TooManyAttemptsError,
)
from app.modules.auth.domain.ports import (
    AccessTokenCodec,
    LoginAttemptRepository,
    PasswordVerifier,
    RefreshTokenRepository,
    UserFinder,
)
from app.modules.auth.domain.session import (
    AccessClaims,
    LoginPolicy,
    RefreshToken,
    account_key,
    address_key,
    client_key,
    hash_token,
    refresh_lifetime,
)
from app.modules.users.domain.user import User, normalize_email
from app.shared.application.unit_of_work import UnitOfWork
from app.shared.domain.clock import Clock


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


@dataclass(frozen=True)
class IssuedSession:
    user: User
    access_token: str
    access_max_age: int
    refresh_token: str
    refresh_max_age: int


class SessionIssuer:
    """Creates the token pair of a session. The refresh token is stored only as a hash."""

    def __init__(
        self,
        tokens: RefreshTokenRepository,
        codec: AccessTokenCodec,
        clock: Clock,
        access_lifetime: timedelta,
        new_token: Callable[[], str] = new_refresh_token,
    ) -> None:
        self._tokens = tokens
        self._codec = codec
        self._clock = clock
        self._access_lifetime = access_lifetime
        self._new_token = new_token

    def forget_expired(self) -> None:
        self._tokens.delete_expired(self._clock())

    def issue(self, user: User, family_id: UUID | None = None) -> IssuedSession:
        now = self._clock()
        lifetime = refresh_lifetime(user.role)
        session_id = family_id or uuid4()
        refresh_token = self._new_token()
        self._tokens.add(
            RefreshToken(
                id=uuid4(),
                user_id=user.id,
                family_id=session_id,
                token_hash=hash_token(refresh_token),
                session_version=user.session_version,
                expires_at=now + lifetime,
            )
        )
        claims = AccessClaims(
            user_id=user.id, role=user.role, session_version=user.session_version, session_id=session_id
        )
        return IssuedSession(
            user=user,
            access_token=self._codec.encode(claims, now + self._access_lifetime),
            access_max_age=int(self._access_lifetime.total_seconds()),
            refresh_token=refresh_token,
            refresh_max_age=int(lifetime.total_seconds()),
        )


class Login:
    def __init__(  # noqa: PLR0913 - one collaborator per port
        self,
        *,
        uow: UnitOfWork,
        users: UserFinder,
        passwords: PasswordVerifier,
        attempts: LoginAttemptRepository,
        issuer: SessionIssuer,
        policy: LoginPolicy,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._users = users
        self._passwords = passwords
        self._attempts = attempts
        self._issuer = issuer
        self._policy = policy
        self._clock = clock

    def __call__(self, *, email: str, password: str, client_ip: str) -> IssuedSession:
        email = normalize_email(email)
        limits = {
            client_key(client_ip, email): self._policy.max_failures_per_client,
            account_key(email): self._policy.max_failures_per_account,
            address_key(client_ip): self._policy.max_failures_per_address,
        }
        now = self._clock()
        with self._uow:
            since = now - self._policy.window
            self._attempts.lock(limits)
            self._attempts.delete_older_than(since)
            if any(self._attempts.count_since(key, since) >= limit for key, limit in limits.items()):
                raise TooManyAttemptsError
            user = self._users.find_by_email(email)
            # Always verify, even without a user, so the answer time does not reveal which emails exist.
            password_matches = self._passwords.verify(user.password_hash if user else None, password)
            if user is None or not password_matches or not user.is_active:
                for key in limits:
                    self._attempts.add(key, now)
                self._uow.commit()
                raise InvalidCredentialsError
            self._issuer.forget_expired()
            session = self._issuer.issue(user)
            self._uow.commit()
        return session


class RefreshSession:
    """Exchange a refresh token for a new pair. A token works once: using it again means it leaked."""

    def __init__(
        self, uow: UnitOfWork, users: UserFinder, tokens: RefreshTokenRepository, issuer: SessionIssuer, clock: Clock
    ) -> None:
        self._uow = uow
        self._users = users
        self._tokens = tokens
        self._issuer = issuer
        self._clock = clock

    def __call__(self, refresh_token: str | None) -> IssuedSession:
        if not refresh_token:
            raise SessionExpiredError
        now = self._clock()
        with self._uow:
            token = self._tokens.get_by_hash_for_update(hash_token(refresh_token))
            if token is None:
                raise SessionExpiredError
            if token.rotated_at is not None:
                self._tokens.revoke_family(token.family_id, now)
                self._uow.commit()
                raise SessionExpiredError
            user = self._users.find_by_id(token.user_id)
            if (
                not token.is_usable(now)
                or user is None
                or not user.is_active
                or user.session_version != token.session_version
            ):
                raise SessionExpiredError
            self._tokens.mark_rotated(token.id, now)
            session = self._issuer.issue(user, family_id=token.family_id)
            self._uow.commit()
        return session


class Logout:
    def __init__(self, uow: UnitOfWork, tokens: RefreshTokenRepository, clock: Clock) -> None:
        self._uow = uow
        self._tokens = tokens
        self._clock = clock

    def __call__(self, refresh_token: str | None) -> None:
        if not refresh_token:
            return
        with self._uow:
            token = self._tokens.get_by_hash_for_update(hash_token(refresh_token))
            if token is not None:
                self._tokens.revoke_family(token.family_id, self._clock())
                self._uow.commit()


class Authenticate:
    """Identify the caller from an access token and confirm its session is still open."""

    def __init__(self, users: UserFinder, tokens: RefreshTokenRepository, codec: AccessTokenCodec) -> None:
        self._users = users
        self._tokens = tokens
        self._codec = codec

    def __call__(self, access_token: str | None) -> User:
        claims = self._codec.decode(access_token) if access_token else None
        user = self._users.find_by_id(claims.user_id) if claims else None
        if claims is None or user is None or not user.is_active or user.session_version != claims.session_version:
            raise NotAuthenticatedError
        # A logout closes the session at once, also for the access token that was still running.
        if not self._tokens.is_family_open(claims.session_id):
            raise NotAuthenticatedError
        return user
