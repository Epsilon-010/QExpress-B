# New order with the whole sheet
Objective: the reception screen captures the inventory too, survives a reload, and asks the owner last.
Branches: `feat/reception-inventory` (QBackend) and `feat/new-order-full-sheet` (QFrontend). Delivery: one PR per repo, merged on green CI. Runners: pytest, Vitest.

## Specs
- S1. User: "haz la uno" — option 1: the yes/no inventory is filled in on "Nueva orden" and stored with the order in the same request, all or nothing.
- S2. User: "si se le da reinicar o asi por accidente o se refreca la pagina no se pierdan los datos si no que se quede guardado lo que se lleva para que no se tenga que hacer todo el procedimiento otra vez".
- S3. User: "llega el carro y se hace toda la orden con los datos y depues casi siempre se pide hasta el ultimo el nomrbe y telefono y demas del propietario" — the owner's data go last on the screen.
- Assumption (not a user statement): the draft lives in this browser only, one per signed-in user, and is deleted when the order is created or the user starts over.

## Tasks
- T1 [S1] backend: `POST /receptions` takes `inventory` (the items of `PUT /orders/{id}/inventory`), stored and audited in the same transaction. Route: inline. Status: done (QBackend 9aa59a6, 67511d4).
- T2 [S1-S3] frontend: inventory on "Nueva orden", draft kept in the browser, owner last. Route: inline. Status: done (QFrontend a7c0e4e, e9f8b40, fix commit after review).

## Log
- L1 (2026-12-17) User: "haz la uno pero intetna hacerla de tal manera qeu si se le da reinicar o asi por accidente o se refreca la pagina no se pierdan los datos si no que se quede guardado lo que se lleva para que no se tenga que hacer todo el procedimiento otra vez y si osea el flujo de trabajo es asi llega el carro y se hace toda la orden con los datos y depues casi siempre se pide hasta el ultimo el nomrbe y telefono y demas del propietario para que lo puedas hacer y una forma o asi"
- L2 (2026-12-17) Option 1 as offered: inventory inside "Nueva orden", saved in the same request; damage marks stay on the order page.
- L3 (2026-12-17) T1: `POST /receptions` takes `inventory`; a reception without one keeps its old fingerprint. The contract test (Schemathesis) generates unknown concept ids, answered 422 like `PUT /inventory`: `schemathesis.toml` accepts 422 for that route only (seen failing without it, passing with it). Backend gate: 1596 tests, 99.51 %, all checks passed.
- L4 (2026-12-17) T2: draft in `localStorage` (`qexpress:new-order-draft:<user id>`) with the request id; dropped on create, on "Empezar de nuevo" and at logout. End to end at 360 px against the real API: reload kept vehicle, odometer, battery brand and answers; the order was created with 44 answers. Frontend gate: 669 tests, all checks passed.
- L5 (2026-12-17) Gentle AI review of the frontend (risk, reliability): approved and acknowledged. Fixed from its advisories: logout never fails on refused storage, invalid saved date ignored, a draft of another customer gets a new request id. Open: a draft never expires while nobody logs out on that browser.
