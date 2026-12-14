"""One command for the same checks the CI runs.

uv run python scripts/quality.py check   # everything, read-only
uv run python scripts/quality.py fix     # format and autofix lint
uv run python scripts/quality.py api     # rewrite openapi.json
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPENAPI = ROOT / "openapi.json"

CHECKS: list[list[str]] = [
    ["ruff", "format", "--check", "."],
    ["ruff", "check", "."],
    ["mypy"],
    ["vulture"],
    ["alembic", "upgrade", "head"],
    ["pytest", "--cov", "-q"],
]
FIXES: list[list[str]] = [["ruff", "format", "."], ["ruff", "check", "--fix", "."]]


def _run(command: list[str]) -> bool:
    print(f"\n$ {' '.join(command)}", flush=True)
    return subprocess.run(command, cwd=ROOT, check=False).returncode == 0


def _run_all(commands: list[list[str]]) -> bool:
    """Run every command even after a failure, so one run shows everything that is wrong."""
    passed = True
    for command in commands:
        passed = _run(command) and passed
    return passed


def _openapi_text() -> str:
    from app.main import create_app  # noqa: PLC0415 - importing the app needs the settings
    from app.shared.infrastructure.config import Settings  # noqa: PLC0415

    app = create_app(Settings(database_url="postgresql+psycopg://unused:unused@127.0.0.1/unused"))
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def _openapi_is_current() -> bool:
    print("\n$ openapi.json is up to date", flush=True)
    current = OPENAPI.read_text(encoding="utf-8") if OPENAPI.exists() else ""
    if current == _openapi_text():
        return True
    print("openapi.json is stale: run `uv run python scripts/quality.py api` and commit it")
    return False


def main(argv: list[str]) -> int:
    action = argv[1] if len(argv) > 1 else "check"
    if action == "api":
        OPENAPI.write_text(_openapi_text(), encoding="utf-8", newline="\n")
        print(f"wrote {OPENAPI.name}")
        return 0
    if action == "fix":
        return 0 if _run_all(FIXES) else 1
    if action == "check":
        passed = _run_all(CHECKS)
        passed = _openapi_is_current() and passed
        print("\nAll checks passed" if passed else "\nSome checks failed")
        return 0 if passed else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main(sys.argv))
