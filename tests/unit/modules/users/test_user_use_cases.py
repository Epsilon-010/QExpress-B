from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest

from app.modules.audit.domain.audit import AuditAction
from app.modules.users.application.use_cases import (
    CreateUser,
    CreateUserCommand,
    DeleteUser,
    GetUser,
    ListUsers,
    SeedAdmin,
    UpdateUser,
    UpdateUserCommand,
    UserLookup,
)
from app.modules.users.domain.errors import (
    EmailAlreadyInUseError,
    LastActiveAdminError,
    UserHasActivityError,
    UserNotFoundError,
    WeakPasswordError,
)
from app.modules.users.domain.user import Role, User
from app.shared.domain.pagination import Page
from tests.unit.modules.fakes import (
    FakeHasher,
    FakeUnitOfWork,
    FixedClock,
    InMemoryAuditLog,
    InMemoryUsers,
    audit_trail,
)

PASSWORD = "correct-horse-1"


@dataclass
class World:
    uow: FakeUnitOfWork = field(default_factory=FakeUnitOfWork)
    users: InMemoryUsers = field(default_factory=InMemoryUsers)
    hasher: FakeHasher = field(default_factory=FakeHasher)
    log: InMemoryAuditLog = field(default_factory=InMemoryAuditLog)
    clock: FixedClock = field(default_factory=FixedClock)

    def seed_admin(self, email: str = "admin1@example.com") -> User:
        user = SeedAdmin(self.uow, self.users, self.hasher, self.clock)(name="Admin 1", email=email, password=PASSWORD)
        assert user is not None
        self.uow.commits = 0
        return user

    def create(self, actor: UUID, **overrides: object) -> User:
        values: dict[str, object] = {"name": "Staff 1", "email": "staff1@example.com", "password": PASSWORD}
        values |= {"role": Role.STAFF} | overrides
        command = CreateUserCommand(**values)  # type: ignore[arg-type]  # test helper forwards known fields
        return CreateUser(self.uow, self.users, self.hasher, audit_trail(self.log, self.clock), self.clock)(
            actor, command
        )

    def update(self, actor: UUID, user_id: UUID, **changes: object) -> User:
        command = UpdateUserCommand(**changes)  # type: ignore[arg-type]  # test helper forwards known fields
        return UpdateUser(self.uow, self.users, self.hasher, audit_trail(self.log, self.clock))(actor, user_id, command)

    def delete(self, actor: UUID, user_id: UUID) -> None:
        DeleteUser(self.uow, self.users, audit_trail(self.log, self.clock))(actor, user_id)


def test_creating_a_user_normalizes_it_hashes_the_password_and_audits_in_one_commit() -> None:
    world = World()
    admin = world.seed_admin()

    user = world.create(admin.id, name="  Staff 1 ", email=" Staff1@Example.COM ")

    assert world.users.rows[user.id] == user
    assert user.id.version == 4
    assert (user.name, user.email, user.role, user.is_active, user.session_version) == (
        "Staff 1",
        "staff1@example.com",
        Role.STAFF,
        True,
        1,
    )
    assert user.created_at == world.clock.now
    assert user.password_hash != PASSWORD
    assert world.hasher.verify(user.password_hash, PASSWORD)
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (
        admin.id,
        AuditAction.CREATE,
        "user",
        user.id,
    )
    assert entry.changes == {
        "name": {"before": None, "after": "Staff 1"},
        "email": {"before": None, "after": "staff1@example.com"},
        "role": {"before": None, "after": "staff"},
        "is_active": {"before": None, "after": True},
        "password": {"before": "***", "after": "***"},
    }


def test_creating_a_user_with_a_short_password_stores_nothing() -> None:
    world = World()
    admin = world.seed_admin()

    with pytest.raises(WeakPasswordError):
        world.create(admin.id, password="short")

    assert list(world.users.rows) == [admin.id]
    assert world.log.entries == []
    assert world.uow.commits == 0


def test_creating_a_user_with_an_email_already_in_use_is_rejected() -> None:
    world = World()
    admin = world.seed_admin()

    with pytest.raises(EmailAlreadyInUseError, match="That email is already in use"):
        world.create(admin.id, email="ADMIN1@example.com")

    assert world.log.entries == []
    assert world.uow.commits == 0


def test_listing_and_getting_users() -> None:
    world = World()
    admin = world.seed_admin()
    staff = world.create(admin.id)

    assert ListUsers(world.users)(limit=25, after=None) == Page([admin, staff], 2)
    assert GetUser(world.users)(staff.id) == staff
    with pytest.raises(UserNotFoundError, match="User not found"):
        GetUser(world.users)(uuid4())


def test_looking_a_user_up_by_id_or_by_normalized_email() -> None:
    world = World()
    admin = world.seed_admin()
    lookup = UserLookup(world.users)

    assert lookup.find_by_id(admin.id) == admin
    assert lookup.find_by_email("admin1@example.com") == admin
    assert lookup.find_by_id(uuid4()) is None
    assert lookup.find_by_email("nobody@example.com") is None


def test_updating_name_and_email_audits_only_what_changed_and_keeps_sessions() -> None:
    world = World()
    admin = world.seed_admin()
    staff = world.create(admin.id)
    world.log.entries.clear()
    world.uow.commits = 0

    updated = world.update(admin.id, staff.id, name="Staff 2", email=" STAFF2@example.com", role=Role.STAFF)

    assert world.users.rows[staff.id] == updated
    assert (updated.name, updated.email, updated.session_version) == ("Staff 2", "staff2@example.com", 1)
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_type, entry.entity_id) == (
        admin.id,
        AuditAction.UPDATE,
        "user",
        staff.id,
    )
    assert entry.changes == {
        "name": {"before": "Staff 1", "after": "Staff 2"},
        "email": {"before": "staff1@example.com", "after": "staff2@example.com"},
    }


def test_updating_the_password_rehashes_it_closes_sessions_and_audits_it_masked() -> None:
    world = World()
    admin = world.seed_admin()
    staff = world.create(admin.id)
    world.log.entries.clear()

    updated = world.update(admin.id, staff.id, password="another-password-2")

    assert world.hasher.verify(updated.password_hash, "another-password-2")
    assert updated.session_version == 2
    assert world.log.entries[0].changes == {"password": {"before": "***", "after": "***"}}
    with pytest.raises(WeakPasswordError):
        world.update(admin.id, staff.id, password="short")


def test_changing_role_or_deactivating_closes_the_sessions() -> None:
    world = World()
    admin = world.seed_admin()
    staff = world.create(admin.id)

    promoted = world.update(admin.id, staff.id, role=Role.ADMIN)
    deactivated = world.update(admin.id, staff.id, is_active=False)

    assert (promoted.role, promoted.session_version) == (Role.ADMIN, 2)
    assert (deactivated.is_active, deactivated.session_version) == (False, 3)


def test_an_update_that_changes_nothing_writes_no_audit_entry() -> None:
    world = World()
    admin = world.seed_admin()
    staff = world.create(admin.id)
    world.log.entries.clear()

    unchanged = world.update(admin.id, staff.id, name="Staff 1", is_active=True)

    assert unchanged == staff
    assert world.log.entries == []


def test_updating_to_an_email_in_use_or_an_unknown_user_is_rejected() -> None:
    world = World()
    admin = world.seed_admin()
    staff = world.create(admin.id)
    world.log.entries.clear()

    with pytest.raises(EmailAlreadyInUseError):
        world.update(admin.id, staff.id, email="admin1@example.com")
    with pytest.raises(UserNotFoundError):
        world.update(admin.id, uuid4(), name="Nobody")

    assert world.users.rows[staff.id] == staff
    assert world.log.entries == []


@pytest.mark.parametrize("changes", [{"is_active": False}, {"role": Role.STAFF}], ids=["deactivate", "demote"])
def test_the_last_active_admin_cannot_be_deactivated_or_demoted(changes: dict[str, object]) -> None:
    world = World()
    admin = world.seed_admin()
    world.create(admin.id, email="admin2@example.com", role=Role.ADMIN, is_active=False)
    world.log.entries.clear()

    with pytest.raises(LastActiveAdminError, match="There must be at least one active admin"):
        world.update(admin.id, admin.id, **changes)

    assert world.users.rows[admin.id] == admin
    assert world.log.entries == []


def test_an_admin_can_be_demoted_while_another_active_admin_remains() -> None:
    world = World()
    admin = world.seed_admin()
    second = world.create(admin.id, email="admin2@example.com", role=Role.ADMIN)

    demoted = world.update(second.id, admin.id, role=Role.STAFF)

    assert demoted.role is Role.STAFF


def test_deleting_a_user_without_activity_removes_it_and_audits_it() -> None:
    world = World()
    admin = world.seed_admin()
    staff = world.create(admin.id)
    world.log.entries.clear()
    world.uow.commits = 0

    world.delete(admin.id, staff.id)

    assert staff.id not in world.users.rows
    assert world.uow.commits == 1
    [entry] = world.log.entries
    assert (entry.user_id, entry.action, entry.entity_id) == (admin.id, AuditAction.DELETE, staff.id)
    assert entry.changes["email"] == {"before": "staff1@example.com", "after": None}
    assert entry.changes["password"] == {"before": "***", "after": "***"}


def test_a_user_with_recorded_activity_cannot_be_deleted() -> None:
    world = World()
    admin = world.seed_admin()
    second = world.create(admin.id, email="admin2@example.com", role=Role.ADMIN)
    entries = len(world.log.entries)

    with pytest.raises(UserHasActivityError, match="This user has recorded activity; deactivate it instead"):
        world.delete(second.id, admin.id)

    assert admin.id in world.users.rows
    assert len(world.log.entries) == entries


def test_the_last_active_admin_cannot_be_deleted_and_an_unknown_user_is_not_found() -> None:
    world = World()
    admin = world.seed_admin()

    with pytest.raises(LastActiveAdminError):
        world.delete(admin.id, admin.id)
    with pytest.raises(UserNotFoundError):
        world.delete(admin.id, uuid4())

    assert admin.id in world.users.rows
    assert world.log.entries == []


def test_seeding_an_admin_is_idempotent_by_email() -> None:
    world = World()
    seed = SeedAdmin(world.uow, world.users, world.hasher, world.clock)

    created = seed(name="Admin 1", email=" Admin1@example.com", password=PASSWORD)
    again = seed(name="Other name", email="admin1@EXAMPLE.com", password="a-different-password")

    assert created is not None
    assert (created.email, created.role, created.is_active) == ("admin1@example.com", Role.ADMIN, True)
    assert again is None
    assert world.users.rows == {created.id: created}
    assert world.uow.commits == 1
