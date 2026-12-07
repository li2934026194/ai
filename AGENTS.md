# Repository instructions

## Actual project layout

This checkout is CrossPilot's modular monolith. The live application is in `backend/` and `frontend/`; there is no `pilot/` directory in this repository. Start with [README.md](README.md) and [docs/CODEBASE_MAP.md](docs/CODEBASE_MAP.md) for the source map.

## Before changing behavior

- Read `docs/00_docs_index.md` and the relevant requirement/design section in `docs/01_project_requirements.md`, `docs/02_project_hld.md`, or `docs/03_project_lld.md`.
- Check the current implementation, Alembic migrations, and tests. The documents include historical paths, test totals, migration heads, and aspirational requirements; do not assume those are current facts.
- For M7 changes, also read `docs/M7_API_CHANGES.md` and `docs/M7_IMPLEMENTATION_PLAN.md`.
- Do not overwrite user changes. Check `git status` before edits and keep unrelated dirty files intact.

## Architecture boundaries

- `backend/app/core/` owns shared infrastructure (database, auth/RBAC, tenant isolation, auditing, storage, queues, and shared HTTP support).
- `backend/app/modules/` owns business module behavior. Keep new work inside its module where possible and follow `router → service → domain/repository/adapter` responsibilities.
- `backend/app/contracts/` is for small cross-module read contracts. Avoid coupling a module to another module's internal implementation.
- `frontend/src/views/` is grouped by business module; `api/`, `stores/`, `components/`, `composables/`, and `utils/` hold the corresponding client concerns.
- `backend/alembic/versions/` is the database schema history. Add forward migrations; do not rewrite an already-applied migration to change live schema.

## Verification

- Backend: from `backend/`, run `python -m pytest tests -q` when tests are requested or needed for a code change.
- Frontend: from `frontend/`, use the scripts in `package.json` (`npm test -- --run`, `npm run typecheck`, `npm run build`) as appropriate.
- Do not claim historical numbers from the docs as current test results. Report what was actually run.

## Data and secrets

- Never commit `.env`, credentials, access tokens, private keys, local databases, generated media, or dependency/build directories.
- Check `.gitignore` and existing operator docs before creating data, running import scripts, or invoking external providers.
- Treat scripts that connect to a configured database or external service as potentially mutating; inspect them before execution.

## API and file organization

- When an API signature changes, update the relevant API documentation and tests.
- Avoid broad file moves or renames without checking imports, route registration, scripts, CI/container files, tests, and docs links.
- Prefer small, behavior-preserving extractions when a module's existing `service.py` or frontend API file grows too large.
