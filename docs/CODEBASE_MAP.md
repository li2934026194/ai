# Codebase map

This map describes the checked-out source tree. The requirement and design documents define intended behavior; they are not proof that every described feature or integration is implemented. For current behavior, follow the source, migrations, and tests together.

## Application shape

The project is a modular monolith with a Vue frontend and an asynchronous FastAPI backend:

```text
Browser
  └─ frontend/src/views + stores + api
       └─ Vite /api proxy
            └─ backend/app/main.py
                 ├─ core: identity, tenant, permissions, persistence, audit, storage
                 └─ modules: routers → services → models/repositories/adapters
                      └─ Alembic-managed database
```

`backend/app/main.py` creates the app, registers shared middleware and exception handling, imports model modules for metadata registration, attaches business routers, and defines health endpoints. Keep it as composition/startup wiring; put module behavior in that module's own package.

## Backend ownership

| Path | Owns | Typical contents |
|---|---|---|
| `backend/app/core/` | Cross-cutting platform behavior | Settings, async DB/session, identity and RBAC, tenant checks, audit, storage, cache/queue, docs/media routes, shared exceptions |
| `backend/app/contracts/` | Read-only cross-module data contracts | Product catalog facts and voice/FAQ snapshots consumed by other modules |
| `backend/app/mocks/` | Demo/test seed data | `catalogs.py` stores demo snapshots; `seeds/` contains per-module seeders; `seed_data.py` remains the compatibility entry point and coordinates one commit |
| `backend/app/modules/m0_catalog/` | Shops, product catalog, orders, inventory, cost workflow | `services/` separates catalog/shop, ledger/cost, and inventory operations; `service.py` keeps the router-facing façade |
| `backend/app/modules/m1_cs/` | FAQ, customer sessions, simulator, after-sales | Module CRUD and orchestration; `vector_store.py` adapts optional retrieval infrastructure |
| `backend/app/modules/m2_m3_bi/` | Business dashboard/ads and competitor/query analytics | Shared module package; `services/` separates dashboard, campaign/competitor, and analytics tools; `service.py` keeps the router-facing façade; `vanna_client.py` is a provider adapter |
| `backend/app/modules/m4_selection/` | Candidate imports, scoring, review, product hand-off | Module models, validation schemas, service orchestration, API router |
| `backend/app/modules/m5_m6_supply/` | Forecasting and replenishment | `domain/` contains calculation/state-flow helpers; `services/` separates forecast/inventory, replenishment workflow, and operations; `service.py` is the compatibility façade used by the router |
| `backend/app/modules/m7_content/` | Copy, image/video/A+ content, compliance and export | `domain/` for rules/media utilities; `services/` for workflows; `adapters/` for provider/local integrations; `routes/` groups HTTP endpoints by capability and `router.py` mounts them |
| `backend/app/modules/m8_org/` | Organizations, users, roles and policy administration | Module models, schemas, service, and router |
| `backend/alembic/versions/` | Database schema history | Numbered migrations; add new schema changes as forward migrations rather than editing old ones |
| `backend/scripts/` | Explicit operator/developer commands | Seed/import/probe/check scripts; scripts should state whether they mutate a configured database or call external providers |
| `backend/tests/` | Backend verification | Fixtures plus module, API, infrastructure, security, migration, and document-conformance tests |

### Module request path

Keep the common direction as `router → service → repository/model or adapter`. Routers should validate/authorize/translate HTTP; services should coordinate business operations; domain helpers should be deterministic where practical; adapters should isolate optional external systems. Shared platform code belongs in `core/`, while cross-module reads should use a small contract under `contracts/` instead of importing another module's implementation details. M7 uses `routes/` subrouters behind one stable `/api/v1/orgs/{org_id}/m7` router; M5/M6 keeps the existing service entry point while delegating to focused subservices.

This is an organization rule for future changes, not a claim that every existing file currently follows it. Some older modules still combine persistence and orchestration inside `service.py`; split them incrementally when changing that area and preserve the API contract. Demo initialization stays outside production services and runs module seeders in a fixed order before one session commit.

## Frontend ownership

| Path | Owns |
|---|---|
| `frontend/src/main.ts`, `App.vue` | Vue startup and root shell |
| `frontend/src/router/` | URL-to-view mapping and route guards |
| `frontend/src/api/` | Shared HTTP client, M7 calls, and module-specific platform APIs under `platform/`; `platform.ts` preserves the aggregate `platformApi` export |
| `frontend/src/views/` | Route-level pages, grouped by backend business module (`m2m3`, `m5m6` intentionally share pages) |
| `frontend/src/components/` | Reusable UI pieces |
| `frontend/src/stores/` | Shared state; current stores are mostly M7-specific |
| `frontend/src/composables/` | Reusable reactive behavior such as polling and permissions |
| `frontend/src/data/` | Navigation and static frontend configuration |
| `frontend/src/utils/` | Small presentation/data helpers |
| `frontend/src/__tests__/` | Vitest component and view smoke tests |
| `frontend/e2e/` | Browser-level Playwright checks |

When adding a feature, place the page under its module view folder, API calls in the corresponding module API file under `api/platform/`, reusable state in a store, and view-only formatting in a helper. Avoid putting business rules in templates or duplicating URL/auth setup in individual views.

## Tests and migrations

- Backend tests are configured by `backend/pyproject.toml`; run from `backend/` with `python -m pytest tests -q`.
- Frontend scripts are defined in `frontend/package.json`: `test`, `typecheck`, `build`; Playwright has a separate config and E2E entry.
- Migrations are under `backend/alembic/versions/`. The checked-out tree contains `0001` through `0006`; validate the actual head with Alembic rather than relying on the older `README_M7.md` or operation-guide examples, which describe an earlier migration/test snapshot.
- `docs/04_project_test_cases_and_report.md` is a designed test matrix and historical report. Its counts and commit references can lag behind the current tree; run the current commands before making claims about present pass status.

## Documentation precedence and known drift

1. `docs/requirements/README.md` describes the original requirements corpus and says the implementation lives under `pilot/`; that mapping is stale for this checkout.
2. `docs/01_project_requirements.md`, `docs/02_project_hld.md`, `docs/03_project_lld.md`, and `docs/04_project_test_cases_and_report.md` describe intended behavior and test cases, but contain old paths, schema versions, test totals, and some aspirational integrations.
3. `docs/05_local_operation_guide.md` is the main runbook, but its migration head and command examples also predate recent changes.
4. `docs/M7_API_CHANGES.md` and `docs/M7_IMPLEMENTATION_PLAN.md` are the more recent M7 change records. They explicitly identify remaining acceptance gaps.
5. Source code and Alembic migrations establish current implementation; tests establish only the behavior they actually exercise.

Before moving or renaming code, search Python/TypeScript imports, router registration, test discovery, scripts, Docker/Jenkins configuration, and docs references. Prefer incremental extraction over broad file moves: the working tree may contain ongoing changes across these paths.
