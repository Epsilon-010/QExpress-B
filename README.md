# QBackend

API of the QExpress workshop system. Project rules live in `../CLAUDE.md`.

```bash
cp .env.example .env
docker compose up -d postgres
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --factory --reload --port 8030
```

| Task | Command |
|---|---|
| Everything the CI checks | `uv run python scripts/quality.py check` |
| Format and autofix | `uv run python scripts/quality.py fix` |
| Regenerate `openapi.json` after an API change | `uv run python scripts/quality.py api` |
| Tests only | `uv run pytest` |
| New migration | `uv run alembic revision --autogenerate -m "<message>"` |
| Mutation testing (WSL only, domain rules) | `uv run mutmut run` then `uv run mutmut results` |

Tests need Postgres running; they create and migrate the `<database>_test` database themselves.
