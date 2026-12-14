# QExpress workshop system

Objective: internal system for one mechanic workshop (single branch) that digitizes the paper service order, tracks each vehicle, lets the customer see status through a private link, and prints the order in the paper format.
Branches: one `feat/slice-N-<name>` per task in each repo (`QBackend`, `QFrontend`), stacked on the previous slice. Delivery strategy: `feature-branch-chain`, no remote yet; push, PR and merge are the user's decisions.
Test runners: backend `uv run pytest` (needs Postgres from `docker compose up -d postgres`); frontend `npm test`. Full gate: backend `uv run python scripts/quality.py check`, frontend `npm run check`.

## Specs

- S1 Stack and workflow. "usaras esas tecnolgoiais ya tienes lo entonro levatnados soloañade las depedencias usaraemos tailwind en el front quiero que lp hags usando ODD definie bien una ruta usara igual CI/CD pytest para las pruebas y viene definidas optra herramientas para pruebas para qeu igual esas las evaluies haciedno mutavciones y demas". Tooling is the one listed in `GUIA.md`. Conventions in the root `CLAUDE.md`.
- S2 Ids. "los id que suen debej de ser uuid4 generdaos en el backend automatcamente".
- S3 Single branch. "este sistema sera solo para una sucurla".
- S4 Data model. The 14 tables listed in `CLAUDE.md` section "Modelo de datos" ("asi como describes las tabals estan bien").
- S5 Printing. "debe de haber una funcionaluda dpor sis e neceta fisica esa hoja para que se peuda imprimir y se mande a imporimir ocn ese formato".
- S6 Damage diagram. "una iamgen o modelo o algo para selarar defectos qeu ya tare el vehoculo y guardarlo".
- S7 Customer tracking. "que el cliente pueda ver el estado del vehiculo al acceder se me courre un boton que diga generar codigo y un kmensaje comaprtiendole el link directo a su regsitro del vehciulo y seguientmo"; "el codgio se genera en el ackend y es unicouno muy largo mejro quw sea lin para que solo ahi pueda verlo". The page shows "solo su estado" (no prices, totals or payments).
- S8 Workers. "debe de haber una tabla o registor de trabajadores y solo de usuario del sistema los trabajadores no tendran accesos a la app solo administrativos de ellos registraran el status del carro y asignaral al trabajdor al trabajo qeu se debe de hacer".
- S9 Permissions. "el adminq eu ees el dudleo que peuda hacer todo [...] els solo peude editar eleimianr ya agregar ususarios de ahi en fuera nadie mas los usauro solo puedan agregar nuevos trabajos modifivar pero quie wquede un registro de la modificaion que le admin solo pueda ver cambiar estado del trbajao trabajador y demas pero nada de usriao ni eso". Roles: `admin`, `staff`.
- S10 Audit. Every modification is recorded (who, when, before and after); only the admin can read it.
- S11 Nothing configurable. "define nada confligrable den temas de contenido o diseño de la pagian sobre el desarollo definiresmo un estilo propio". Workshop data, legal texts and storage fee are constants in code; no settings table or screen.
- S12 Paper form fields. The blocks listed in `CLAUDE.md` section "La hoja en papel": header and folio, customer, vehicle, reception, yes/no inventory, damage diagrams, requested work with three totals, notification, payment method, signatures.

Assumptions (not user statements): two git repos, as the folders were created; synchronous SQLAlchemy with psycopg; staff may manage the worker catalog; `tower` and `color_tag` are free text; visual style is a neutral placeholder driven by CSS tokens until the user defines the real one.

## Tasks

- [x] T0 Foundation: dependencies, Tailwind, quality tooling, Postgres, Alembic, CI. Specs S1, S2. Route: inline. Commits: QBackend d609124, 081e324; QFrontend 56adc26, 21e294d.
- [ ] T1 Login, users and permissions. Specs S2, S9, S10. Route: inline. Commit:
- [ ] T2 Workers, customers and vehicles. Specs S4, S8. Route: inline. Commit:
- [ ] T3 Service order: reception, folio, yes/no inventory. Specs S4, S12. Route: inline. Commit:
- [ ] T4 Damage diagram. Specs S6. Route: inline. Commit:
- [ ] T5 Work items: create, status, worker assignment, totals. Specs S8, S12. Route: inline. Commit:
- [ ] T6 Order status, customer notification, payments. Specs S4, S12. Route: inline. Commit:
- [ ] T7 Audit log screen (admin only). Specs S10. Route: inline. Commit:
- [ ] T8 Customer tracking link. Specs S7. Route: inline. Commit:
- [ ] T9 Print view in the paper format. Specs S5, S11. Route: inline. Commit:

Route evidence: backend and frontend of a slice depend on each other through the API contract, so they are not independent units; no writer trigger holds.

## Log

- L1 (2026-12-14) Original request, verbatim: "quiero que te guies con el claude.md y la GUIA no sera un menu o asi eso lo saque de toro proyecto lo que haras sera un sistema de un taller usaras esas tecnolgoiais ya tienes lo entonro levatnados soloañade las depedencias usaraemos tailwind en el front quiero que lp hags usando ODD definie bien una ruta usara igual CI/CD pytest para las pruebas y viene definidas optra herramientas para pruebas para qeu igual esas las evaluies haciedno mutavciones y demas, priemro definiremso el esitema partiedno de etsa igmagen ve como dividir la infor par auq peud ser capturada difgitlamente ne un form y como divir eso en tablas para que sea lo mas optimo posible y generar registros que s el euiedan dar seguimiento partiremso de eso no lo hagas todabia solo dime que tabals crearara y con que campos esos si los id que suen debej de ser uuid4 generdaos en el backend automatcamente"
- L2 (2026-12-14) User: single branch; rewrite CLAUDE.md; printing; damage diagram; tracking link with a long backend-generated token; workers without access; admin and staff permissions; audit of modifications.
- L3 (2026-12-14) User: "solo su estado y define nada confligrable den temas de contenido o diseño de la pagian sobre el desarollo definiresmo un estilo propio".
- L4 (2026-12-14) User: "si arrcana de una vez despues te sigues de corrido con lo demas". Implementation authorized for all slices.
- L5 (2026-12-14) Environment: Docker Desktop was stopped and was started for Postgres; `make` is not installed, so the gate is a Python script and npm scripts; `mutmut` needs WSL.
- L6 (2026-12-14) T0 done. RED observed first in both repos (backend: `ModuleNotFoundError: app.main`; frontend: test file failed to load). GREEN: backend `scripts/quality.py check` passes (ruff, mypy strict, vulture, alembic, 11 tests, 96 % coverage, openapi current); frontend `npm run check` passes (prettier, API types, tsc, oxlint, knip, 5 tests, 100 % coverage, build). Real run: `GET /api/v1/health` through the Vite proxy returned 200 and an unknown route returned a 404 problem document.
- L7 (2026-12-14) Decisions in T0: ports 5183 (frontend) and 8030 (API) because 5173 and 8000 belong to another local project; `openapi-typescript` runs through `npx` with TypeScript 5 because the project uses TypeScript 7; vulture runs at confidence 80 (framework-read fields make 60 too noisy); no Makefile because `make` is not installed. Native review assessed both T0 ranges as high risk (CI workflow, process-spawning script); consent for the backend range is pending with the user. Next: T1.
