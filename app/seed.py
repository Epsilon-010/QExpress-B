"""Create the first admin.

uv run python -m app.seed --admin-email admin1@example.com --admin-name "Admin 1"

The password comes from `--admin-password`, the `SEED_ADMIN_PASSWORD` variable or a prompt. Running
it again for an email that already exists changes nothing.
"""

import argparse
import getpass
import os
import sys
from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.modules.users.application.use_cases import SeedAdmin
from app.modules.users.domain.user import normalize_email
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.shared.domain.errors import InvalidValueError
from app.shared.infrastructure.database import get_engine
from app.shared.infrastructure.security.passwords import get_password_hasher
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

INVALID_INPUT = 2


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.seed", description="Create the first admin.")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-name", required=True)
    parser.add_argument("--admin-password", help="defaults to SEED_ADMIN_PASSWORD, then to a prompt")
    return parser.parse_args(argv)


def _seed(session: Session, name: str, email: str, password: str) -> int:
    seed_admin = SeedAdmin(SqlAlchemyUnitOfWork(session), SqlAlchemyUserRepository(session), get_password_hasher())
    try:
        user = seed_admin(name=name, email=email, password=password)
    except InvalidValueError as error:
        sys.stderr.write(f"{error}\n")
        return INVALID_INPUT
    if user is None:
        sys.stdout.write(f"A user with the email {normalize_email(email)} already exists; nothing changed\n")
    else:
        sys.stdout.write(f"Created admin {user.email}\n")
    return 0


def main(argv: Sequence[str] | None = None, session: Session | None = None) -> int:
    arguments = _arguments(argv)
    password = arguments.admin_password or os.environ.get("SEED_ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
    if session is not None:
        return _seed(session, arguments.admin_name, arguments.admin_email, password)
    with Session(get_engine(), expire_on_commit=False) as own_session:
        return _seed(own_session, arguments.admin_name, arguments.admin_email, password)


if __name__ == "__main__":
    raise SystemExit(main())
