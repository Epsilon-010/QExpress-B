from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import timedelta
from itertools import count

import pytest

from app.modules.auth.application.sessions import (
    Authenticate,
    IssuedSession,
    Login,
    Logout,
    RefreshSession,
    SessionIssuer,
    new_refresh_token,
)
from app.modules.auth.domain.errors import (
    InvalidCredentialsError,
    NotAuthenticatedError,
    SessionExpiredError,
    TooManyAttemptsError,
)
from app.modules.auth.domain.session import AccessClaims, LoginPolicy, hash_token
from app.modules.users.application.use_cases import SeedAdmin, UserLookup
from app.modules.users.domain.user import Role, User
from tests.unit.modules.fakes import (
    FakeCodec,
    FakeHasher,
    FakeUnitOfWork,
    FixedClock,
    InMemoryLoginAttempts,
    InMemoryRefreshTokens,
    InMemoryUsers,
)

PASSWORD = "correct-horse-1"
EMAIL = "admin1@example.com"
CLIENT = "203.0.113.5"
POLICY = LoginPolicy(
    max_failures_per_client=5, max_failures_per_account=8, max_failures_per_address=12, window=timedelta(minutes=15)
)
ACCESS_LIFETIME = timedelta(minutes=15)


@dataclass
class World:
    uow: FakeUnitOfWork = field(default_factory=FakeUnitOfWork)
    users: InMemoryUsers = field(default_factory=InMemoryUsers)
    hasher: FakeHasher = field(default_factory=FakeHasher)
    tokens: InMemoryRefreshTokens = field(default_factory=InMemoryRefreshTokens)
    attempts: InMemoryLoginAttempts = field(default_factory=InMemoryLoginAttempts)
    codec: FakeCodec = field(default_factory=FakeCodec)
    clock: FixedClock = field(default_factory=FixedClock)
    _serial: Iterator[int] = field(default_factory=lambda: count(1))

    def __post_init__(self) -> None:
        user = SeedAdmin(self.uow, self.users, self.hasher, self.clock)(name="Admin 1", email=EMAIL, password=PASSWORD)
        assert user is not None
        self.user = user
        self.uow.commits = 0

    def change_user(self, **changes: object) -> User:
        self.user = replace(self.user, **changes)  # type: ignore[arg-type]  # test helper forwards known fields
        self.users.rows[self.user.id] = self.user
        return self.user

    @property
    def issuer(self) -> SessionIssuer:
        return SessionIssuer(
            self.tokens, self.codec, self.clock, ACCESS_LIFETIME, lambda: f"refresh-{next(self._serial)}"
        )

    def login(self, email: str = EMAIL, password: str = PASSWORD, client: str = CLIENT) -> IssuedSession:
        return Login(
            uow=self.uow,
            users=UserLookup(self.users),
            passwords=self.hasher,
            attempts=self.attempts,
            issuer=self.issuer,
            policy=POLICY,
            clock=self.clock,
        )(email=email, password=password, client_ip=client)

    def refresh(self, token: str | None) -> IssuedSession:
        return RefreshSession(self.uow, UserLookup(self.users), self.tokens, self.issuer, self.clock)(token)

    def logout(self, token: str | None) -> None:
        Logout(self.uow, self.tokens, self.clock)(token)

    def authenticate(self, token: str | None) -> User:
        return Authenticate(UserLookup(self.users), self.tokens, self.codec)(token)


def test_a_login_issues_an_access_token_and_a_hashed_refresh_token() -> None:
    world = World()

    session = world.login(email="  ADMIN1@example.com ")

    assert session.user == world.user
    claims, expires_at = world.codec.issued[session.access_token]
    [family] = {token.family_id for token in world.tokens.rows.values()}
    assert claims == AccessClaims(user_id=world.user.id, role=Role.ADMIN, session_version=1, session_id=family)
    assert expires_at == world.clock.now + ACCESS_LIFETIME
    assert session.access_max_age == 15 * 60
    assert session.refresh_max_age == 7 * 24 * 3600
    [stored] = world.tokens.rows.values()
    assert stored.token_hash == hash_token(session.refresh_token)
    assert session.refresh_token not in (stored.token_hash, str(stored.id))
    assert (stored.user_id, stored.session_version, stored.rotated_at, stored.revoked_at) == (
        world.user.id,
        1,
        None,
        None,
    )
    assert stored.expires_at == world.clock.now + timedelta(days=7)
    assert (stored.id.version, stored.family_id.version) == (4, 4)
    assert world.attempts.rows == []
    assert world.uow.commits == 1


def test_a_staff_session_lasts_twelve_hours() -> None:
    world = World()
    world.change_user(role=Role.STAFF)

    session = world.login()

    assert session.refresh_max_age == 12 * 3600
    [stored] = world.tokens.rows.values()
    assert stored.expires_at == world.clock.now + timedelta(hours=12)


@pytest.mark.parametrize(
    ("email", "password", "active"),
    [("nobody@example.com", PASSWORD, True), (EMAIL, "wrong-password", True), (EMAIL, PASSWORD, False)],
    ids=["unknown email", "wrong password", "inactive user"],
)
def test_every_failed_login_gets_the_same_answer_and_is_counted(email: str, password: str, active: bool) -> None:
    world = World()
    world.change_user(is_active=active)

    with pytest.raises(InvalidCredentialsError, match="Invalid email or password"):
        world.login(email=email, password=password)

    assert world.tokens.rows == {}
    assert world.attempts.rows == [
        (f"client:{CLIENT}:{email}", world.clock.now),
        (f"account:{email}", world.clock.now),
        (f"address:{CLIENT}", world.clock.now),
    ]
    assert world.uow.commits == 1


def test_an_unknown_email_still_spends_a_password_verification() -> None:
    world = World()

    with pytest.raises(InvalidCredentialsError):
        world.login(email="nobody@example.com")

    assert world.hasher.verified == [None]


def test_the_sixth_failure_from_a_client_is_limited_before_the_password_is_checked() -> None:
    world = World()
    for _ in range(5):
        with pytest.raises(InvalidCredentialsError):
            world.login(password="wrong-password")
    world.hasher.verified.clear()
    counted = len(world.attempts.rows)

    with pytest.raises(TooManyAttemptsError, match="Too many attempts; try again later"):
        world.login()

    assert world.hasher.verified == []
    assert len(world.attempts.rows) == counted
    assert world.login(client="198.51.100.7").user == world.user


def test_four_failures_do_not_limit_a_client_and_successes_are_never_counted() -> None:
    world = World()
    for _ in range(4):
        with pytest.raises(InvalidCredentialsError):
            world.login(password="wrong-password")

    for _ in range(3):
        world.login()

    assert len(world.attempts.rows) == 12


def test_failures_older_than_the_window_no_longer_count() -> None:
    world = World()
    for _ in range(5):
        with pytest.raises(InvalidCredentialsError):
            world.login(password="wrong-password")
    with pytest.raises(TooManyAttemptsError):
        world.login()

    world.clock.advance(timedelta(minutes=15, seconds=1))

    assert world.login().user == world.user


def test_attempts_older_than_the_window_are_deleted_on_the_next_login() -> None:
    world = World()
    for _ in range(3):
        with pytest.raises(InvalidCredentialsError):
            world.login(password="wrong-password")
    assert len(world.attempts.rows) == 9  # one per key: client, account and address

    world.clock.advance(timedelta(minutes=15, seconds=1))
    world.login()

    assert world.attempts.rows == []


def test_an_account_is_limited_across_clients() -> None:
    world = World()
    for client in range(8):
        with pytest.raises(InvalidCredentialsError):
            world.login(password="wrong-password", client=f"198.51.100.{client}")

    with pytest.raises(TooManyAttemptsError):
        world.login(client="203.0.113.99")


def test_a_refresh_rotates_the_token_inside_its_family() -> None:
    world = World()
    first = world.login()
    world.uow.commits = 0
    world.clock.advance(timedelta(minutes=20))

    second = world.refresh(first.refresh_token)

    assert second.user == world.user
    assert second.refresh_token != first.refresh_token
    assert second.access_token != first.access_token
    old = world.tokens.get_by_hash_for_update(hash_token(first.refresh_token))
    new = world.tokens.get_by_hash_for_update(hash_token(second.refresh_token))
    assert old is not None
    assert new is not None
    assert (old.rotated_at, old.revoked_at) == (world.clock.now, None)
    assert (new.family_id, new.rotated_at, new.revoked_at) == (old.family_id, None, None)
    assert new.expires_at == world.clock.now + timedelta(days=7)
    assert world.uow.commits == 1


def test_reusing_a_rotated_token_revokes_the_whole_family() -> None:
    world = World()
    first = world.login()
    second = world.refresh(first.refresh_token)
    world.uow.commits = 0

    with pytest.raises(SessionExpiredError, match="Session expired"):
        world.refresh(first.refresh_token)

    assert all(token.revoked_at == world.clock.now for token in world.tokens.rows.values())
    assert world.uow.commits == 1
    with pytest.raises(SessionExpiredError):
        world.refresh(second.refresh_token)


def test_a_missing_unknown_or_expired_refresh_token_is_an_expired_session() -> None:
    world = World()
    session = world.login()

    for token in [None, "", "not-a-known-token"]:
        with pytest.raises(SessionExpiredError):
            world.refresh(token)
    world.clock.advance(timedelta(days=7))
    with pytest.raises(SessionExpiredError):
        world.refresh(session.refresh_token)

    assert len(world.tokens.rows) == 1


def test_a_refresh_is_refused_for_an_inactive_user_or_a_stale_session_version() -> None:
    world = World()
    session = world.login()

    world.change_user(session_version=2)
    with pytest.raises(SessionExpiredError):
        world.refresh(session.refresh_token)

    world.change_user(session_version=1, is_active=False)
    with pytest.raises(SessionExpiredError):
        world.refresh(session.refresh_token)

    world.users.rows.clear()
    with pytest.raises(SessionExpiredError):
        world.refresh(session.refresh_token)


def test_logout_revokes_the_family_and_tolerates_a_missing_session() -> None:
    world = World()
    first = world.login()
    second = world.refresh(first.refresh_token)
    other = world.login()

    world.logout(second.refresh_token)
    world.logout(None)
    world.logout("not-a-known-token")

    with pytest.raises(SessionExpiredError):
        world.refresh(second.refresh_token)
    assert world.refresh(other.refresh_token).user == world.user


def test_an_access_token_identifies_its_user() -> None:
    world = World()
    session = world.login()

    assert world.authenticate(session.access_token) == world.user


def test_a_missing_or_unknown_access_token_is_not_authenticated() -> None:
    world = World()

    for token in [None, "", "forged"]:
        with pytest.raises(NotAuthenticatedError, match="Not authenticated"):
            world.authenticate(token)


def test_an_access_token_stops_working_when_the_user_is_deactivated_changed_or_deleted() -> None:
    world = World()
    session = world.login()

    world.change_user(is_active=False)
    with pytest.raises(NotAuthenticatedError):
        world.authenticate(session.access_token)

    world.change_user(is_active=True, session_version=2)
    with pytest.raises(NotAuthenticatedError):
        world.authenticate(session.access_token)

    world.users.rows.clear()
    with pytest.raises(NotAuthenticatedError):
        world.authenticate(session.access_token)


def test_refresh_tokens_are_long_random_values() -> None:
    first, second = new_refresh_token(), new_refresh_token()

    assert first != second
    assert len(first) >= 64


def test_one_address_cannot_spread_its_failures_over_many_accounts() -> None:
    world = World()
    for number in range(12):
        with pytest.raises(InvalidCredentialsError):
            world.login(email=f"guest{number}@example.com", password="wrong-password")

    with pytest.raises(TooManyAttemptsError):
        world.login()
    assert world.login(client="198.51.100.7").user == world.user


def test_logout_closes_the_access_token_of_that_session_only() -> None:
    world = World()
    closed, other = world.login(), world.login()

    world.logout(closed.refresh_token)

    with pytest.raises(NotAuthenticatedError):
        world.authenticate(closed.access_token)
    assert world.authenticate(other.access_token) == world.user


def test_a_login_forgets_the_expired_sessions() -> None:
    world = World()
    world.login()
    world.clock.advance(timedelta(days=7))

    world.login()

    assert len(world.tokens.rows) == 1
