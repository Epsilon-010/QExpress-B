import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import seed
from app.modules.users.infrastructure.models import UserModel
from tests.integration.modules.support import PASSWORD, audit_rows, login

ARGS = ["--admin-email", " Admin1@Example.com", "--admin-name", "Admin 1"]


def _users(session: Session) -> list[UserModel]:
    return list(session.scalars(select(UserModel).execution_options(populate_existing=True)))


def test_the_seed_creates_an_active_admin_that_can_log_in(
    session: Session, client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    code = seed.main([*ARGS, "--admin-password", PASSWORD], session=session)

    assert code == 0
    [user] = _users(session)
    assert (user.name, user.email, user.role, user.is_active) == ("Admin 1", "admin1@example.com", "admin", True)
    assert user.password_hash.startswith("$argon2id$")
    output = capsys.readouterr()
    assert output.out == "Created admin admin1@example.com\n"
    assert PASSWORD not in output.out + output.err
    assert audit_rows(session) == []
    assert login(client, "admin1@example.com").status_code == 200


def test_the_seed_changes_nothing_when_the_email_already_exists(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    assert seed.main([*ARGS, "--admin-password", PASSWORD], session=session) == 0
    [before] = _users(session)
    snapshot = (before.id, before.name, before.password_hash, before.session_version)
    capsys.readouterr()

    code = seed.main(
        ["--admin-email", "ADMIN1@example.com", "--admin-name", "Other", "--admin-password", "another-password-2"],
        session=session,
    )

    assert code == 0
    [after] = _users(session)
    assert (after.id, after.name, after.password_hash, after.session_version) == snapshot
    assert capsys.readouterr().out == "A user with the email admin1@example.com already exists; nothing changed\n"


def test_the_seed_reads_the_password_from_the_environment_or_asks_for_it(
    session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", PASSWORD)
    assert seed.main(ARGS, session=session) == 0
    assert login(client, "admin1@example.com").status_code == 200

    monkeypatch.delenv("SEED_ADMIN_PASSWORD")
    monkeypatch.setattr("getpass.getpass", lambda _prompt: "typed-password-3")
    assert seed.main(["--admin-email", "admin2@example.com", "--admin-name", "Admin 2"], session=session) == 0
    assert login(client, "admin2@example.com", "typed-password-3").status_code == 200


def test_the_seed_refuses_a_weak_password_or_a_malformed_email(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    assert seed.main([*ARGS, "--admin-password", "short"], session=session) == 2
    assert capsys.readouterr().err == "The password must have at least 10 characters\n"
    assert (
        seed.main(["--admin-email", "nope", "--admin-name", "Admin 1", "--admin-password", PASSWORD], session=session)
        == 2
    )
    assert capsys.readouterr().err == "Invalid email\n"

    assert _users(session) == []
