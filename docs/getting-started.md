# Getting started

## Local web workspace

```bash
cp .env.example .env
cp .dev.vars.example .dev.vars
make setup
make dev
```

The static-export workspace and Worker proxy run at `http://localhost:8787` using `pnpm preview` (also `make dev`). Search requests reach OpenAlex through `worker/index.ts`; a basic search works without an API key. `.dev.vars` holds optional local Worker variables.

## Docker Compose profiles

The web image serves the static export through Wrangler, so its `/api/*`
requests follow the same Worker proxy path as the hosted preview. Start the
web-only profile with live OpenAlex search:

```bash
cp .env.example .env
cp .dev.vars.example .dev.vars
make compose-up
```

Open <http://localhost:3000>. The database and indexed API are optional. To
start the full stack, including PostgreSQL and Axum, use:

```bash
make compose-indexed
```

The indexed profile applies the database migration at API startup and points
the Worker at `http://api:8080`. If the API is unavailable or returns an error,
the Worker falls back to live OpenAlex search. `make compose-down` stops
containers without deleting the PostgreSQL volume.

## PostgreSQL and indexed search

For the Compose profile, `make compose-indexed` starts the web, API, and
database together. The API listens on `http://localhost:8080`. It runs the
committed SQL migration when it starts. `GET /health` checks process status;
`GET /ready` checks database connectivity. Search uses PostgreSQL's full-text
index when a published release is available.

To use the separately running API with `pnpm preview`, set
`EVIDENCEGRAPH_API_URL=http://localhost:8080` in `.dev.vars`. If Axum or
PostgreSQL is unavailable, the Worker falls back to live OpenAlex search when
the request can be served by that source.

Semantic and hybrid retrieval require the indexed stack and the query encoder.
Start both Compose profiles with:

```bash
docker compose --profile indexed --profile semantic up --build
```

The first start downloads the pinned query adapter and
base weights and may take several minutes. Query mode falls back to keyword
retrieval when the encoder or a compatible document embedding space is
unavailable. The API response identifies the mode used and why a fallback
occurred.

The UI offers keyword, semantic exact-cosine, and hybrid retrieval. Hybrid
search combines the approximate vector candidate list with keyword ranks using
reciprocal rank fusion, then exactly reranks vector candidates. `cosineSimilarity`
and `keywordScore` are ranking signals on different scales; neither is a
calibrated probability. Metadata filters for year, type, open access, abstract,
full text, and retraction status apply before candidate ranking.
Filtered HNSW scans use iterative scanning when supported by the installed
vector extension, with a raised search breadth to reduce short result pages.

To compare one hybrid request's approximate candidate set with exact neighbors,
call the API with `mode=hybrid&evaluate_approximate=true`. The response reports
candidate recall@K for that query. This opt-in path performs an exact full scan
and is intended for evaluation, not routine search traffic.

To create an interactive projection for a release with published embeddings,
run `make atlas RELEASE_ID=<release-id>` after setting `DATABASE_URL`. The
pipeline stores a deterministic PCA projection and records the selected
embedding space, source artifact digest, model and adapter revisions,
preprocessing, license, software version, sample seed, and point coverage. Open
`/atlas` to inspect projection versions, filter points, search works, and open
their publication profiles and observed citation neighborhoods. The view
shows source-assigned topics as topic labels; it does not present them as
algorithmic clusters. Missing embeddings and sample limits remain visible.

## Acquire and publish OpenAlex records

For API limits, output artifacts, resume behavior, and publication steps, see
the [OpenAlex ingestion guide](ingestion.md).

```bash
make ingest QUERY="protein language models" ARGS="--max-records 100 --per-page 100"
make publish INPUT=data/raw/openalex
```

Acquisition writes raw response pages, normalized JSONL, per-page Parquet, validation quarantine, a checkpoint, and `manifest.json`. Use `make ingest QUERY="..." ARGS="--resume --max-records 100 --per-page 100"` to resume an interrupted run with the same query, limit, and page size. Set `OPENALEX_API_KEY` in `.env` before requesting more than one page.

Publishing requires a reachable `DATABASE_URL`. It refuses incomplete acquisition manifests and writes works, identifiers, resolved citation edges, unresolved references, source provenance, a release row, and a quality report in one transaction.

## Configuration and commands

`.env.example` lists settings consumed by the local API, PostgreSQL Compose
service, and ingestion pipeline. `.dev.vars.example` lists settings for the
local Worker. The Cloudflare guide explains the hosted Worker secret.

| Setting                                             | Used by                         | Behavior                                                                                                          |
| --------------------------------------------------- | ------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `DATABASE_URL`                                      | Axum API and publisher          | PostgreSQL connection string.                                                                                     |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Compose                         | Local database initialization; defaults are for local development.                                                |
| `WEB_ORIGIN`, `PORT`, `RUST_LOG`                    | Axum API                        | CORS origin, listen port, and tracing filter.                                                                     |
| `OPENALEX_API_KEY`, `OPENALEX_MAILTO`               | Worker and acquisition pipeline | Optional provider authentication/contact. Keep the key in `.dev.vars` locally and as a Worker secret when hosted. |
| `EVIDENCEGRAPH_API_URL`                             | Worker                          | Optional indexed API base URL; Compose's indexed target configures its internal service address.                  |
| `SPECTER2_QUERY_URL`                                | Axum API                         | Query encoder HTTP endpoint; Compose targets its optional query-encoder service.                                  |

Search defaults to the most recently published dataset release; no environment
override selects an older release. Search limits are 1–50 works. Worker
relationship expansion is capped at 50 works and offset 200. API logging is
controlled by `RUST_LOG`. Document embedding generation and publication are
available through the pipeline's optional `embeddings` extra; model revisions,
runtime, batches, and preprocessing are recorded in each artifact manifest.
Resource requirements for larger indexed datasets and vector workloads remain
unknown because they have not been measured.

Current Make targets are `setup`, `dev`, `api`, `migrate`, `ingest`, `publish`, `atlas`,
`lint`, `typecheck`, `test`, `format`, `build`, `compose-up`,
`compose-indexed`, `compose-semantic`, `compose-down`, and `clean`. `clean`
removes generated web and Rust build output. It does not delete acquisition data
or the Compose database volume. Resolve, citation, analytics, seed, validation,
and benchmark commands are not available until those capabilities are
implemented.
