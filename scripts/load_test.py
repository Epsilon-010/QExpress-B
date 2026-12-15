"""Load test of the API on a database made for it and dropped at the end.

uv run python scripts/load_test.py --users 20 --seconds 30
"""

import argparse
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import psycopg
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.shared.infrastructure.config import get_settings  # noqa: E402 - needs the path above

PORT = 8039
HOST = f"http://127.0.0.1:{PORT}"
EMAIL = "load-admin1@example.com"
STARTUP_SECONDS = 60


def _wait_until_ready(server: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + STARTUP_SECONDS
    while time.monotonic() < deadline:
        if server.poll() is not None:
            break
        try:
            with urlopen(f"{HOST}/api/v1/health", timeout=2):  # noqa: S310 - fixed local address
                return
        except (URLError, TimeoutError):
            time.sleep(0.5)
    raise RuntimeError(f"the API did not start on port {PORT}; is the port in use?")


def _run(environment: dict[str, str], users: int, seconds: int) -> int:
    python = [sys.executable, "-m"]
    subprocess.run([*python, "alembic", "upgrade", "head"], cwd=ROOT, env=environment, check=True)
    seed = ["app.seed", "--admin-email", EMAIL, "--admin-name", "Admin 1"]
    subprocess.run([*python, *seed], cwd=ROOT, env=environment, check=True)
    server = subprocess.Popen(
        [*python, "app.serve"], cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        _wait_until_ready(server)
        locust = ["locust", "-f", "load/locustfile.py", "--headless", "--only-summary", "--host", HOST]
        size = ["-u", str(users), "-r", str(max(1, users // 5)), "-t", f"{seconds}s"]
        return subprocess.run([*python, *locust, *size], cwd=ROOT, env=environment, check=False).returncode
    finally:
        server.terminate()
        server.wait(timeout=30)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--max-p95-ms", type=int, default=800)
    arguments = parser.parse_args()

    url = make_url(get_settings().database_url)
    database = f"{url.database}_load_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(24)
    environment = os.environ | {
        "DATABASE_URL": url.set(database=database).render_as_string(hide_password=False),
        "ENVIRONMENT": "test",
        "API_HOST": "127.0.0.1",
        "API_PORT": str(PORT),
        # Locust talks plain HTTP to this machine, from one address.
        "COOKIE_SECURE": "false",
        "REQUESTS_PER_MINUTE": "1000000",
        "SEED_ADMIN_PASSWORD": password,
        "LOAD_EMAIL": EMAIL,
        "LOAD_PASSWORD": password,
        "LOAD_MAX_P95_MS": str(arguments.max_p95_ms),
    }
    dsn = url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{database}"')
        try:
            return _run(environment, arguments.users, arguments.seconds)
        finally:
            connection.execute(f'DROP DATABASE "{database}" WITH (FORCE)')


if __name__ == "__main__":
    raise SystemExit(main())
