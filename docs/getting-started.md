# Getting started

## Local web workspace

```bash
cp .env.example .env
make setup
make dev
```

The static-export workspace and Worker proxy run at `http://localhost:8787` using `pnpm preview` (also `make dev`). Search requests reach OpenAlex through `worker/index.ts`; a basic search works without an API key. Copy `.dev.vars.example` to `.dev.vars` to configure optional Worker variables locally.

## PostgreSQL and indexed search

```bash
docker compose up --build database api
```

The API listens on `http://localhost:8080`. It runs the committed SQL migration when it starts. `GET /health` checks process status; `GET /ready` checks database connectivity. Search uses PostgreSQL's full-text index.

To point the Worker at the indexed API, set `EVIDENCEGRAPH_API_URL=http://localhost:8080` in `.dev.vars` and restart `pnpm preview`. If Axum or Postgres is unavailable, the Worker falls back to the live OpenAlex path when the selected work has an OpenAlex ID.

## Acquire and publish OpenAlex records

For API limits, output artifacts, resume behavior, and publication steps, see
the [OpenAlex ingestion guide](ingestion.md).

```bash
make ingest QUERY="protein language models" ARGS="--max-records 100 --per-page 100"
make publish INPUT=data/raw/openalex
```

Acquisition writes raw response pages, normalized JSONL, per-page Parquet, validation quarantine, a checkpoint, and `manifest.json`. Use `make ingest QUERY="..." ARGS="--resume --max-records 100 --per-page 100"` to resume an interrupted run with the same query, limit, and page size. Set `OPENALEX_API_KEY` in `.env` before requesting more than one page.

Publishing requires a reachable `DATABASE_URL`. It refuses incomplete acquisition manifests and writes works, identifiers, resolved citation edges, unresolved references, source provenance, a release row, and a quality report in one transaction.

## Commands

`make setup`, `make dev`, `make api`, `make migrate`, `make ingest QUERY="..."`, `make publish INPUT=...`, `make test`, `make lint`, `make format`, `make build`, `make compose-up`, `make compose-down`.
