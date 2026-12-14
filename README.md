# QBackend

API of the QExpress workshop system. Project rules live in `../CLAUDE.md`.

```bash
cp .env.example .env
docker compose up -d postgres
uv sync
uv run alembic upgrade head
uv run python -m app.seed --admin-email admin1@example.com --admin-name "Admin 1"
uv run python -m app.serve --reload   # port 8030; never start uvicorn by hand (see app/serve.py)
```

Before the first run, replace `JWT_SECRET` in `.env` with your own random value (the command is in
`.env.example`).

## First admin

Users are created from the app by an admin, so the first admin comes from the command line:

```bash
uv run python -m app.seed --admin-email admin1@example.com --admin-name "Admin 1"
```

The password (at least 10 characters) is taken from `--admin-password`, then from the
`SEED_ADMIN_PASSWORD` variable, and otherwise the command asks for it without showing it. Prefer the
prompt or the variable: an option typed in the terminal stays in the shell history. Running the
command again with an email that already exists reports it and changes nothing.

## Sessions

Login sets two cookies that scripts cannot read: a 15-minute access token (`/api`) and a refresh
token (`/api/v1/auth`) that lasts 7 days for an admin and 12 hours for staff. Deactivating a user or
changing its password or role closes its sessions. Five failed logins from one address for the same
email (or fifty for one email from anywhere) within 15 minutes block further attempts until the
window passes. The settings are described in `.env.example`.

## Catalogs

`/api/v1/workers`, `/api/v1/customers` and `/api/v1/vehicles` are open to admin and staff. Each has
list, create, read and update routes and no delete: a worker is deactivated with `is_active`.

- Customers and vehicles are listed in pages: `?q=<text>&limit=<1-100, default 25>&offset=<n>` answers
  `{"items": [...], "total": <all matches>}`. Vehicles also take `?customer_id=<uuid>`; workers take
  `?active=<true|false>` and are not paged.
- In an update a missing or `null` field is left as it is; an empty string clears an optional field.
- Plates are stored uppercase without spaces or dashes, the VIN and the RFC uppercase. A VIN can belong
  to one vehicle only (409 otherwise); customers may share name and phone.
- Every create and update writes its audit entry in the same transaction.

## Commands

| Task | Command |
|---|---|
| Everything the CI checks | `uv run python scripts/quality.py check` |
| Format and autofix | `uv run python scripts/quality.py fix` |
| Regenerate `openapi.json` after an API change | `uv run python scripts/quality.py api` |
| Tests only | `uv run pytest` |
| New migration | `uv run alembic revision --autogenerate -m "<message>"` |
| Mutation testing (WSL only, domain rules) | `uv run mutmut run` then `uv run mutmut results` |

Tests need Postgres running; they create and migrate the `<database>_test` database themselves.
