# CrossPilot AI

CrossPilot is a modular monolith for cross-border e-commerce operations. The checked-out implementation lives in `backend/` and `frontend/`; the older `pilot/` paths mentioned in the repository's previous agent notes do not exist here.

## Start here

- [Codebase map](docs/CODEBASE_MAP.md): where to find modules, shared infrastructure, frontend pages, tests, and the data flow.
- [Documentation index](docs/00_docs_index.md): requirements, design, test cases, and local operation guide.
- [Local operation guide](docs/05_local_operation_guide.md): environment setup and run commands; verify version-sensitive values against the current files.
- [M7 implementation record](docs/M7_IMPLEMENTATION_PLAN.md): latest M7 changes and known acceptance gaps.

## Main directories

- `backend/app/main.py`: FastAPI application factory, startup lifecycle, and router registration.
- `backend/app/core/`: authentication, tenant context, database, audit, storage, jobs, and shared HTTP support.
- `backend/app/modules/`: business modules M0–M8, each owning its models, schemas, services, and router.
- `backend/alembic/`: ordered database migrations; use these as the schema change history.
- `backend/tests/`: backend unit, integration, API, security, and regression tests.
- `frontend/src/`: Vue 3 + TypeScript application, grouped by API, views, stores, and shared UI.
- `frontend/e2e/`: Playwright browser checks.
- `docs/prototypes/`: design prototypes; these are references, not the live application.

## Run and verify

See the [local operation guide](docs/05_local_operation_guide.md) for database and service options. The focused test commands are:

```powershell
cd backend
python -m pytest tests -q

cd ..\frontend
npm test -- --run
npm run typecheck
npm run build
```

The repository includes optional integrations (PostgreSQL, Redis, MinIO, Milvus, model providers, and ComfyUI). Their availability depends on local configuration; test reports in the design documents describe historical runs and are not a live status check.
