# Automated testing

CI reports each test class as a separate job:

- `web` runs lint, TypeScript checks, and the production build.
- `browser-integration` runs deterministic browser workflows and accessibility checks against the static build. Provider requests are intercepted by local fixtures; routine CI does not call public data services or require provider credentials.
- `visual-regression` compares workspace and corpus-observatory screenshots with committed baselines using Chromium on macOS 15.
- `pipeline` runs unit and provider parsing/failure tests with deterministic responses and fixtures.
- `database-integration` starts a disposable PostgreSQL 16 service, applies the repository migrations, and tests OpenAlex publishing, provenance, unresolved references, and transaction rollback.
- `api` runs Rust formatting, tests, and lint checks.

No production database, production records, or external service credentials are used in CI. Live provider checks are outside the routine suite and should be reported separately from fixture-backed tests.

## Run locally

```bash
pnpm install --frozen-lockfile
pnpm --filter web build
pnpm --filter web exec playwright install chromium
pnpm --filter web test:e2e
pnpm --filter web test:visual
uv sync --project pipelines --locked --all-groups
uv run --project pipelines --locked pytest
uv run --project pipelines --locked ruff check pipelines/src pipelines/tests
```

The PostgreSQL integration test is skipped when `DATABASE_URL` is unset. Point it only at a disposable database with the migrations applied:

```bash
DATABASE_URL=postgresql://... uv run --project pipelines --locked pytest -m integration -v
```

Visual baselines are platform-specific. Update them on macOS 15 with the same Chromium version used by Playwright, then review every changed image before committing:

```bash
pnpm --filter web exec playwright test tests/visual.spec.ts --update-snapshots
```
