# Getting started

## Local web workspace

```bash
cp .env.example .env
make setup
make dev
```

The web app runs at `http://localhost:3000`. Search requests reach OpenAlex from the Next.js server. A basic one-page search can run without an API key.

## PostgreSQL and indexed search

```bash
docker compose up --build database api
```

The API listens on `http://localhost:8080`. It runs the committed SQL migration when it starts. `GET /health` checks process status; `GET /ready` checks database connectivity. Search uses PostgreSQL's full-text index.

To point the web app at the indexed API, set `EVIDENCEGRAPH_API_URL=http://localhost:8080` in `.env` and restart `make dev`.

## Acquire and publish OpenAlex records

```bash
make ingest QUERY="protein language models" ARGS="--max-records 100 --per-page 100"
make publish INPUT=data/raw/openalex
```

Acquisition writes raw response pages, normalized JSONL, per-page Parquet, validation quarantine, a checkpoint, and `manifest.json`. Use `make ingest QUERY="..." ARGS="--resume --max-records 100 --per-page 100"` to resume an interrupted run with the same query, limit, and page size. Set `OPENALEX_API_KEY` in `.env` before requesting more than one page.

Publishing requires a reachable `DATABASE_URL`. It refuses incomplete acquisition manifests and writes works, identifiers, resolved citation edges, unresolved references, source provenance, a release row, and a quality report in one transaction.

## Commands

`make setup`, `make dev`, `make api`, `make migrate`, `make ingest QUERY="..."`, `make publish INPUT=...`, `make test`, `make lint`, `make format`, `make build`, `make compose-up`, `make compose-down`.
