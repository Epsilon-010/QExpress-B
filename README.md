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
email (or fifty for one email from anywhere, or thirty from one address whatever the email) within 15
minutes block further attempts until the window passes. Logging out closes the access token at once. The settings are described in `.env.example`.

## Protections of every route

- 600 requests per minute from one address, then 429 with `Retry-After`. The count lives in memory: run
  the API as one process, or put the limit in the proxy.
- A body over 1 MiB answers 413. Answers carry `nosniff`, `no-store`, `DENY` framing and no referrer.
- `ENVIRONMENT` is `production` when it is not set. Production refuses to start with the example secret,
  without secure cookies or without an https `PUBLIC_APP_URL`, and serves no `/docs` nor `/openapi.json`.
- The access log shows `/tracking/***` instead of the token of a customer link. A proxy in front has its
  own log: keep the paths `/t/` and `/api/v1/tracking/` out of it too.

## Pages

`/users`, `/workers`, `/customers`, `/vehicles`, `/orders` and `/audit-log` never return a whole table:
`?limit=<1-100, default 25>&cursor=<uuid>` answers
`{"items": [...], "total": <all matches>, "next_cursor": <uuid or null>}`.

- `next_cursor` is sent back as `cursor` to read the next page; it is null on the last one. Keep the
  same filters while following it.
- The cursor is the id of the last row of the page, so rows stored meanwhile neither repeat nor hide
  others, and the rows of the pages before are not read again. A cursor that is not a row is a 404.
- `/inventory-concepts` is the fixed catalog of the paper order and comes whole.

## Catalogs

`/api/v1/workers`, `/api/v1/customers` and `/api/v1/vehicles` are open to admin and staff. Each has
list, create, read and update routes and no delete: a worker is deactivated with `is_active`.

- Every listing of the API is read in pages (see [Pages](#pages)). Customers and vehicles take
  `?q=<text>`; vehicles also take `?customer_id=<uuid>` and workers `?active=<true|false>`.
- In an update a missing or `null` field is left as it is; an empty string clears an optional field.
- Plates are stored uppercase without spaces or dashes, the VIN and the RFC uppercase. A VIN can belong
  to one vehicle only (409 otherwise); customers may share name and phone.
- A customer needs only a `name`; `phone`, `address`, `postal_code` and `rfc` are optional.
- The owner of a vehicle (`customer_id`) cannot change while it has an order that is neither delivered
  nor cancelled (409). The rest of the vehicle can.
- Every create and update writes its audit entry in the same transaction.

## Audit log

`GET /api/v1/audit-log` is for admins only and is the only route of the trail: nothing edits or
deletes an entry. It answers pages with the newest entry first and takes the
filters `user_id`, `action`, `entity_type` and `order_id`. Entries store ids; `names` in the answer
has the current name of every user, customer, vehicle, worker and inventory concept they mention.

## Service orders

`/api/v1/orders` and `/api/v1/inventory-concepts` are open to admin and staff. Orders, work items
and payments are never deleted (they are cancelled with a reason); only a damage mark can be
removed, and what it was stays in the audit trail.

- `POST /orders` receives a vehicle: `customer_id` and `vehicle_id` are required and the vehicle has to
  belong to that customer (409 otherwise; 404 when either does not exist). The caller becomes the
  advisor, the status starts as `received` and the first step of the timeline is written with it.
  `received_at` is now when missing and cannot be in the future (409). Dates carry their time zone and are stored in UTC. A vehicle has
  one open order at a time: while it has one that is neither delivered nor cancelled, another is a 409.
- `POST /receptions` receives a vehicle and registers what is new with it, in one transaction: either
  everything is stored or nothing is. `customer` and `vehicle` are each the id of a registered one or the data of a
  new one (the fields of `POST /customers` and of `POST /vehicles` without `customer_id`), next to the reception
  fields of `POST /orders`. `request_id` is required: the same request sent again answers the same order (201) and
  stores nothing; that id with other data, or sent by another user, is a 409. A refused request keeps nothing, so
  its id can be used again with the data corrected.
- The folio (`folio_number`) is the next integer, assigned while creating: creations wait for each
  other on a transaction lock, and the unique index refuses a repeated number with a 409.
- `fuel_level` is one of `"1/4"`, `"1/2"`, `"3/4"`, `"1/1"`, stored as that text. `odometer_km` is an
  integer from 0 to 9,999,999. `promised_at` cannot be before `received_at` (409).
- `PATCH /orders/{id}` changes `received_at`, `promised_at`, `odometer_km`, `fuel_level`, `tower`, `color_tag`,
  `notify_phone`, `notes` and `payment_method`, with the same convention as the catalogs (an empty
  string clears the fuel level, the payment method and the text fields). Status, customer, vehicle
  and folio are not editable there, and a delivered or cancelled order answers 409.
- A corrected `received_at` cannot be later than now, `promised_at`, the first change of status or the
  first notice, nor more than 30 days after a payment (409); cancelled notices and payments do not
  count. The first step of the timeline moves with it.
- `payment_method` is the form of payment written on the paper form: `cash`, `card`, `transfer` or
  `other`. It is optional on `POST /orders` too and says nothing about what was actually paid.
- `GET /inventory-concepts` lists the yes/no inventory of the paper form. The catalog is filled by
  the migrations and mirrored in `app/modules/orders/domain/inventory_catalog.py`; it has no screen.
- `PUT /orders/{id}/inventory` takes `{"items": [{"concept_id", "present", "note"}]}` and replaces
  the whole inventory of the order. A yes/no concept needs `present`; a text concept carries its
  value in `note`. Unknown, retired or repeated concepts are refused with a 422; the answers the
  order already had about retired concepts stay.
- `GET /orders` is paged like the catalogs and newest first; it takes `q` (the folio, as `8`, `G8` or
  `G-8` in any case, part of the customer's name or of the plates), `status`, `customer_id` and
  `vehicle_id`. `GET /orders/{id}` adds the advisor's name, the inventory, the damage marks
  (`damage_marks`, oldest first), the requested work (`work_items`, by `position`), its `totals`,
  the timeline (`status_history`), the notices (`notifications`), the `storage`, the `payments` and
  the `balance`.
- Both show the whole `customer` and `vehicle` of the order. While it is open they are the ones of the
  catalogs today. Delivering or cancelling an order stores a copy of both (`closed_snapshot`), and
  from then on the order, its row in the listing, the search by name or plates and the public page
  use that copy: correcting a phone or selling the car does not rewrite it.
- `POST /orders/{id}/damage-marks` takes `{"view", "x", "y", "damage_type", "note"}` and marks a
  damage the vehicle already has on one of the five views of the car (`left`, `right`, `top`,
  `front`, `rear`). `x` and `y` are the position on that view, from 0 to 1, so the mark can be drawn
  at any size. `damage_type` is one of `dent`, `scratch`, `crack`, `missing`, `other`; the note is
  optional (200 characters). An order holds at most 200 marks (409 beyond that).
- `PATCH /orders/{id}/damage-marks/{mark_id}` changes `damage_type` and `note` (an empty string
  clears the note); the view and the position are not editable. `DELETE` on the same path removes
  the mark (204). A mark of another order answers 404, and a delivered or cancelled order 409.
- `POST /orders/{id}/work-items` takes `{"kind", "description", "quantity", "unit_price_cents",
  "worker_id"}` and adds a line to the requested work. `kind` is `labor`, `part` or `outsourced`;
  the description is required (300 characters); `quantity` is a whole number from 1 to 9999 (1 when
  missing); `unit_price_cents` is money in whole cents, from 0 to 99,999,999, never a decimal
  number. The item starts as `pending` in the next `position` of its order (1, 2, 3...). An order
  holds at most 200 items, cancelled ones included (409 beyond that).
- `worker_id` is optional and has to be an active worker: 404 when unknown, 409 when inactive. A
  worker deactivated later stays on the items it already has. The answer carries `worker_name` and
  `total_cents` (`quantity` times `unit_price_cents`).
- `PATCH /orders/{id}/work-items/{item_id}` changes `kind`, `description`, `quantity`,
  `unit_price_cents` and `worker_id`. A missing field is left as it is, and so is a `null` one,
  except `worker_id`: `null` takes the worker off the item. A `done` or `cancelled` item cannot be
  edited (409).
- `POST /orders/{id}/work-items/{item_id}/status` takes `{"status", "reason"}`. Work moves forward:
  `pending` to `in_progress` to `done`, or `pending` straight to `done`. A `done` item is reopened by
  moving it back to `in_progress`. Any item that is not cancelled is cancelled with a `reason` (300
  characters, kept in `cancel_reason`); only a cancellation takes one. `cancelled` is final. A move
  that is not allowed, a cancellation without reason and a reason without cancellation answer 409.
  There is no route to delete a work item.
- `totals` holds the three totals of the paper form in cents: `parts_cents` (Ref.), `labor_cents`
  (M.O.) and `outsourced_cents` (T.O.T.), plus their sum `total_cents`. They add the items of each
  kind, are computed on every read and never stored; cancelled items do not count.
- A work item of another order answers 404, and a delivered or cancelled order 409.
- Every create, update, inventory replacement and change to a damage mark or to a work item writes
  its audit entry, with the order id, in the same transaction. For a work item the action is
  `create`, `update`, `assign` (a change of worker alone), `status_change` or `cancel`.

### Status, notices and payments

These routes answer with the whole order and take its row lock, so two requests on one order
wait for each other. An unknown order answers 404.

- `POST /orders/{id}/status` takes `{"status", "note"}`. Among `received`, `diagnosing`,
  `awaiting_approval`, `in_progress` and `finished` an order moves to any other of them, forward or
  back. `delivered` is reached only from `finished` or `notified` and dates `delivered_at` with the
  clock; an order with a `pending` or `in_progress` work item is not delivered (409). An order that
  is not delivered is cancelled with a `note`, which is the reason.
  `delivered` and `cancelled` are final, and `notified` is never asked for here. The same status
  and any other move answer 409 ("That status change is not allowed"); a cancellation without note
  answers 409 ("A reason is needed to cancel"). `note` is optional on the other moves (300
  characters). Each move writes one step of the timeline and one audit entry (`status_change`, or
  `cancel`).
- `POST /orders/{id}/notifications` takes `{"channel", "phone", "notified_at"}` and writes down that
  the customer was told the vehicle is ready (201). `channel` is `call` or `message`. `phone` is the
  `notify_phone` of the order, or the customer's phone, when missing; with none of them it is a 409.
  `notified_at` is now when missing and cannot be before `received_at` nor in the future (409). Only a `finished` or
  `notified` order takes a notice (409 otherwise); the notice of a `finished` order moves it to
  `notified`, with its step of the timeline. An order holds at most 50 notices (409 beyond that).
  The audit trail gets a `create` of `order_notification` and, when the order moved, its
  `status_change`.
- `POST /orders/{id}/notifications/{notification_id}/cancel` takes `{"reason"}` (300 characters) and
  cancels a notice written down by mistake, in any status of its order: it stays listed with
  `cancelled_at` and `cancel_reason` and no longer counts for the storage, though it keeps its place
  among the 50. When no other notice stands, a `notified` order goes back to `finished` with its step
  of the timeline. A notice of another order answers 404 and one already cancelled 409.
- `storage` is `{"free_until", "days_charged", "fee_cents"}`: three free days after the first
  notice (the earliest `notified_at` that is not cancelled), then 15,000 cents for each day that starts, up to
  `delivered_at`, to the cancellation or, for a vehicle still in the workshop, to now. Without a
  notice it is `null`, 0 and 0. It is computed on every read from constants in
  `app/modules/orders/domain/notification.py` and never stored.
- `POST /orders/{id}/payments` takes `{"method", "amount_cents", "paid_at", "request_id"}` (201). `method` is
  `cash`, `card`, `transfer` or `other`; `amount_cents` is money in whole cents, from 1 to
  9,999,999,999; `paid_at` is now when missing and cannot be in the future nor more than 30 days
  before `received_at` (409). Any order that is not cancelled takes payments, delivered ones included
  (409 for a cancelled one). From `finished` on, the amount cannot be more than `balance.due_cents`
  (409); before that it is an advance of any amount. An order holds at most 100 payments, cancelled
  ones included (409 beyond that). The caller is `received_by`.
- `request_id` is an optional UUID the browser makes up for each payment, so that a double click or a
  retry charges once: the same id with the same data answers like the first time, even if by then
  the order is paid or cancelled, and with other data or on another order it answers 409. The unique
  constraint is what guarantees it.
- `POST /orders/{id}/payments/{payment_id}/cancel` takes `{"reason"}` (300 characters) and cancels
  a payment in any status of its order: it stays listed with `cancelled_at` and `cancel_reason` and
  no longer counts. A payment of another order answers 404 and one already cancelled 409. There is
  no route to delete a payment.
- `balance` is `{"work_cents", "storage_cents", "charged_cents", "paid_cents", "due_cents"}`:
  `work_cents` is `totals.total_cents`, `charged_cents` adds the storage, `paid_cents` adds the
  payments that are not cancelled and `due_cents` is what is left (negative when overpaid). A
  cancelled order charges no work and no storage, so its `due_cents` is what has to be given back.
  Delivering an order does not need a balance of zero.
- `POST /orders/{id}/tracking-link` gives the order a new private link for the customer (201) and
  answers with the whole order; the link it had stops working. `tracking_link` is
  `{"url", "message", "created_at"}`, or null until one is generated: `message` is ready to send.
  Any order takes one, closed ones included. The address starts with `PUBLIC_APP_URL`. The audit
  entry says when the link was generated, never the token.

## Public tracking

`GET /api/v1/tracking/{token}` is the only route that shows an order without a session. It is read
only and answers the folio, the status, the dates, the vehicle (brand, model, color, plates), the
work with its status, the damage marks without their notes and the timeline without its notes. It
never carries prices, payments, notes, ids or names of people: its schema has no field for them.

An unknown, malformed or replaced token gets the same 404. Thirty failures from one address within
15 minutes block that address (429) until they fall out of the window; opening a valid link never
counts. Behind a reverse proxy set `TRUSTED_PROXY_IPS`, or every visitor shares one address. The
token travels in the path, so keep access logs private.

## Commands

| Task | Command |
|---|---|
| Everything the CI checks | `uv run python scripts/quality.py check` |
| Format and autofix | `uv run python scripts/quality.py fix` |
| Regenerate `openapi.json` after an API change | `uv run python scripts/quality.py api` |
| Tests only | `uv run pytest` |
| New migration | `uv run alembic revision --autogenerate -m "<message>"` |
| Mutation testing (Linux or WSL; rules and use cases) | `uv run mutmut run` then `uv run mutmut results` |
| Load test (Locust, on a database of its own) | `uv run python scripts/load_test.py --users 20 --seconds 30` |
| Known vulnerabilities in the dependencies | `uv run pip-audit --skip-editable` |

Tests need Postgres running; they create and migrate the `<database>_test` database themselves.
