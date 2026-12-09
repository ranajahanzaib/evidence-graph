# EvidenceGraph

**Explore the connections behind scientific knowledge.**

**Live Preview / Demo:** [evidence-graph.r4na.workers.dev](https://evidence-graph.r4na.workers.dev)

EvidenceGraph is an open-source research exploration workspace. It searches scientific literature, maps confirmed citation relationships among loaded works, provides multiple complementary graph and bibliometric views, and keeps provider-reported metrics distinct from confirmed citation edges.

![EvidenceGraph Workspace Overview](docs/screenshots/overview.png)

---

## The Problem EvidenceGraph Solves

Literature discovery tools frequently conflate **bibliometric counts** with **observed evidence**, infer edges from ambiguous textual similarity, or present black-box rankings without provenance:

1. **Citation Counts vs. Citation Networks:** Provider-reported counts (such as OpenAlex `cited_by_count`) include papers outside the active search scope. EvidenceGraph clearly distinguishes global provider totals from directed citation edges confirmed among loaded works.
2. **Textual Similarity vs. Citations:** Topic overlap and term vectors indicate semantic proximity, never a citation. EvidenceGraph visualizes TF-IDF term similarities and metadata co-occurrences as distinct layers that never become citation edges.
3. **Reproducible Pipeline Provenance:** Scientific corpora require strict provenance. EvidenceGraph provides a Python pipeline that acquires OpenAlex data with cursor checkpointing, SHA-256 manifests, per-page Parquet artifacts, and transactional PostgreSQL publication with unresolved reference tracking. An optional peS2o V3 adapter stores source text separately and does not infer citation relationships from it.
4. **Resilient Local Architecture:** The Next.js workspace operates against live OpenAlex queries or a local Rust Axum API and PostgreSQL database, gracefully falling back when the database is unavailable.

---

## Key Features

- **Live & Indexed Search:** Query the OpenAlex API on demand without an API key, or query a local PostgreSQL database via the Rust Axum API.
- **Interactive Citation Graph:** Explore directed citation edges with Sigma.js and Graphology. Centered selection highlights 1-hop referencing and cited neighbors with ring-based graph layouts.
- **7 Complementary Visualizations:**
  - **Network:** Interactive force/ring citation topology rendered in WebGL/Canvas via Sigma.js.
  - **Timeline:** Chronological publication timeline tracking citation direction across years.
  - **Evidence Graph:** Tripartite graph linking assigned topics, individual publications, and venue labels with observed citations.
  - **Venue Flows:** Alluvial ribbons mapping citation volumes between publishing venues.
  - **Author · Topic · Venue:** Co-occurrence flows illustrating cross-disciplinary connections.
  - **Text Map:** 2D principal axis projection of title and abstract TF-IDF vectors with a cosine similarity threshold slider.
  - **Citations:** Distribution histogram of provider-reported citation frequencies.
- **Semantic Atlas:** Inspect a reproducible PCA projection of versioned embeddings with release coverage, source-topic filters, and links to publication and observed citation profiles.
- **Bounded Neighborhood Expansion:** Expand direct references or citing works 24 records at a time with live API pagination.
- **Work Inspector:** Inspect abstract, publication metadata, DOI, open-access status, retraction flags, and linked papers in the current graph.
- **Filters & Data Export:** Filter visible works by open-access status and minimum publication year. Export filtered results to CSV or copy deep-linked search URLs.
- **Full Theme Support:** Light and dark themes with high-contrast accessibility styling and SVG halo text rendering.
- **Acquisition & Publishing Pipeline:** Robust Python pipeline (`evidencegraph-pipeline`) with cursor recovery, Parquet normalization, quarantine validation, and transactional PostgreSQL publication.

---

## Visual Showcase

### Interactive Citation Graph & Neighborhood Expansion

EvidenceGraph features a modern, high-contrast dark theme designed for extended research sessions:

|                   Initial Search & Centered Node                   |          1-Hop Citation Expansion (24 → 47 Papers)          |
| :----------------------------------------------------------------: | :---------------------------------------------------------: |
| ![EvidenceGraph Workspace Overview](docs/screenshots/overview.png) | ![Expanded Network](docs/screenshots/expanded-network.png)  |
|      _Initial search results with directed citation topology_      | _Expanded 1-hop references: 47 papers, 239 confirmed links_ |

### Multi-Angle Research Visualizations

|                    Timeline View                    |              Evidence Graph (Tripartite)               |
| :-------------------------------------------------: | :----------------------------------------------------: |
|   ![Timeline View](docs/screenshots/timeline.png)   | ![Evidence Graph](docs/screenshots/evidence-graph.png) |
| _Chronological papers with directed citation lines_ |      _Tripartite graph: Topics → Papers → Venues_      |

|               Venue Citation Flows                |              Author · Topic · Venue Co-occurrence              |
| :-----------------------------------------------: | :------------------------------------------------------------: |
| ![Venue Flows](docs/screenshots/venue-flows.png)  | ![Author Topic Venue](docs/screenshots/author-topic-venue.png) |
| _Citation volume flows between publishing venues_ |             _Cross-metadata co-occurrence ribbons_             |

|             Local TF-IDF Text Map             |                  Publication Search & Filters                  |
| :-------------------------------------------: | :------------------------------------------------------------: |
|  ![Text Map](docs/screenshots/text-map.png)   | ![Results List and Filters](docs/screenshots/results-list.png) |
| _2D TF-IDF projection with similarity slider_ |         _Search result list with OA and year filters_          |

|                     Citation Distribution Histogram                     |
| :---------------------------------------------------------------------: |
|  ![Citation Distribution](docs/screenshots/citation-distribution.png)   |
| _Provider-reported citation frequency distribution across loaded works_ |

Screenshot scope and refresh guidance are documented in
[docs/screenshots/README.md](docs/screenshots/README.md).

---

## Architecture

```mermaid
flowchart LR
  Browser[Static Next.js Workspace] -->|same-origin /api routes| Worker[Cloudflare Worker]
  Worker -->|live query / fallback| OA[OpenAlex Works API]
  Worker -.->|optional indexed search / relations| API[Rust Axum API :8080]
  API --> PG[(PostgreSQL)]
  Pipe[Python Pipeline: uv run evidencegraph-pipeline] -->|raw JSON, normalized JSONL, Parquet| Files[(Local Artifacts Directory)]
  Pipe -->|transactional publish| PG
```

### Component Structure

| Component    | Directory   | Technology                                                            | Responsibility                                                                                 |
| :----------- | :---------- | :-------------------------------------------------------------------- | :--------------------------------------------------------------------------------------------- |
| **Web**      | `apps/web`  | Next.js 16 (App Router), React 19, Sigma.js, Graphology, Tailwind CSS | Static-export graph workspace, visualization suite, filters, CSV export                        |
| **API**      | `apps/api`  | Rust (stable), Axum, SQLx, Tokio, Tower                               | Indexed full-text search, bounded 1-hop relationship expansion, health/readiness endpoints     |
| **Pipeline** | `pipelines` | Python 3.12+, uv, Typer, PyArrow, Pydantic, HTTPX, zstandard        | OpenAlex API acquisition and peS2o V3 text ingestion, provenance manifests, PostgreSQL publisher |
| **Database** | `database`  | PostgreSQL, SQL migrations                                            | Canonical work records, provider IDs, citations, dataset releases, and unresolved references   |

---

## Documentation

See the [documentation index](docs/index.md) for setup, architecture, data
model, ingestion, research methods and visualizations, API, deployment,
licensing, and current limitations.

## Deployment

The repository deploys the static Next.js workspace and same-origin API proxy as a
Cloudflare Worker; Axum and PostgreSQL are optional. For Git-connected builds,
runtime settings, preview deployments, and troubleshooting, see the
[Cloudflare Workers deployment guide](docs/deployment.md). The API routes in
`worker/index.ts` serve `/api/search` and `/api/relationships` because the static
Next.js export cannot host runtime route handlers.

---

## Quick Start

### Prerequisites

- **Node.js**: v22+ and **pnpm** 10+
- **Python**: 3.12+ and **uv**
- **Rust**: stable toolchain (`cargo`, `rustc`)
- **Docker** _(optional)_: for PostgreSQL service

### 1. Installation

```bash
cp .env.example .env
cp .dev.vars.example .dev.vars
make setup
```

This installs Node dependencies (`pnpm install`), synchronizes the Python virtual environment (`uv sync`), and builds the Rust workspace.

### 2. Run the Web Workspace

Build the static workspace and start it with the same Worker routing used in production:

```bash
make dev
```

Open [http://localhost:8787](http://localhost:8787). You can search OpenAlex immediately—no API key is required for interactive single-page searches.

For a containerized local preview, `make compose-up` starts only the static web
workspace and Worker proxy on port 3000. `make compose-indexed` starts the web
workspace, Rust API, and PostgreSQL together. Both use the same-origin Worker
routes; the indexed service is optional and the Worker falls back to OpenAlex
if the indexed API is unavailable or returns an error. See [local deployment and
configuration](docs/getting-started.md#docker-compose-profiles).

### 3. Run the Rust API

Run the API service independently:

```bash
make api
```

The API starts on port `8080` (or `$PORT`). If PostgreSQL is not configured, the service starts in degraded mode:

- `GET /health` returns `{"status":"ok","service":"evidencegraph-api"}`
- `GET /ready` returns `{"ready":false,"database":"not configured"}`

### 4. Acquire and Publish Data (Optional)

With Docker and PostgreSQL running:

```bash
# Start PostgreSQL and apply migrations
docker compose --profile indexed up -d database
make migrate

# Ingest up to 100 records for a query
make ingest QUERY="retrieval augmented generation" ARGS="--max-records 100 --per-page 100"

# Publish the acquisition to PostgreSQL
make publish INPUT=data/raw/openalex
```

---

## Pipeline CLI (`evidencegraph-pipeline`)

The acquisition and publishing CLI is managed with `uv`:

```bash
# Display help
uv run --project pipelines evidencegraph-pipeline --help

# Acquire records from OpenAlex
uv run --project pipelines evidencegraph-pipeline openalex-search \
  --query "protein language models" \
  --output data/raw/openalex \
  --max-records 50 \
  --per-page 50

# Publish normalized Parquet / JSONL to PostgreSQL
uv run --project pipelines evidencegraph-pipeline publish-openalex \
  --input data/raw/openalex
```

The acquisition process generates:

- `raw-*.json`: Verbatim provider responses with SHA-256 digests.
- `normalized-*.jsonl`: Canonical schema representation.
- `normalized-*.parquet`: Compressed columnar data with schema validation.
- `quarantine-*.jsonl`: Invalid records preserved for auditing.
- `checkpoint.json`: Resumable cursor and page tracking.
- `manifest.json`: Verification manifest with file hashes and record counts.

---

## API Endpoints

The Rust API exposes versioned, bounded endpoints:

| Method | Endpoint                                                                                             | Description                                                    |
| :----- | :--------------------------------------------------------------------------------------------------- | :------------------------------------------------------------- |
| `GET`  | `/health`                                                                                            | Process liveness check.                                        |
| `GET`  | `/ready`                                                                                             | Database readiness check.                                      |
| `GET`  | `/openapi.json`                                                                                      | OpenAPI 3.1 contract for the implemented API.                  |
| `GET`  | `/api/v1/search?q={query}&limit={1..50}&mode={keyword\|semantic\|hybrid}`                          | Keyword, exact semantic, or hybrid search with ranking evidence. |
| `GET`  | `/api/v1/works/{id}/relationships?direction={references\|citations}&limit={1..50}&cursor={cursor}` | Cursor-paged one-hop citation expansion within the indexed release. |

Relationship pages also accept the legacy bounded `offset` parameter. See the
[API guide](docs/api.md) for response fields, bounds, errors, and request IDs.

The Cloudflare Worker provides same-origin proxy routes:

- `GET /api/search?q=...&limit=...&mode=...`: Uses indexed keyword, semantic, or hybrid retrieval when available, with clear keyword fallback to OpenAlex.
- `GET /api/relationships?workId=...&direction=...&limit=...&offset=...`: Bounded relationship lookup for references or citations.

---

## Verification & Testing

Run all automated checks across the repository:

```bash
# Run all test suites (web lint/typecheck, Rust tests, Python pytest)
make test

# Run linters (ESLint, Clippy, Ruff)
make lint

# Run production builds (Next.js build, Cargo release build)
make build
```

Individual test suites:

- **Web**: `cd apps/web && pnpm lint && pnpm exec tsc --noEmit && pnpm build`
- **Rust API**: `cargo test --locked --workspace`
- **Python Pipeline**: `uv run --project pipelines pytest && uv run --project pipelines ruff check pipelines/src pipelines/tests`

---

## Scientific Caveats & Limitations

- **Directionality:** Citation edges represent **citing work → cited work**.
- **Index Scope:** Missing edges signify that a reference target was not indexed or returned in the current scope; they do **not** prove that no citation exists.
- **Provider Metrics:** Provider-reported citation counts describe external index coverage and must not be used as measures of scientific validity, quality, or rigor.
- **Entity Resolution:** Generated `egw_...` identifiers are source-scoped to provider IDs. Cross-provider entity resolution is not claimed.
- **Licensing:** OpenAlex metadata is CC0. Full-text redistribution rights from external publishers are neither claimed nor provided. See [docs/data-sources.md](docs/data-sources.md) and [docs/limitations.md](docs/limitations.md).

---

## License & Custom Work

[![Hire me](https://img.shields.io/badge/Open%20to%20work-work%40withrana.com-brightgreen)](mailto:work@withrana.com) [![LinkedIn](https://img.shields.io/badge/LinkedIn-workwithrana-0A66C2?style=flat&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/workwithrana)
[![Upwork](https://img.shields.io/badge/Upwork-Hire%20Me-14A800?style=flat&logo=upwork&logoColor=white)](https://www.upwork.com/freelancers/~01bbcf6edb91a8df5f)
[![Contra](https://img.shields.io/badge/Contra-Hire%20Me-000000?style=flat)](https://contra.com/ranajahanzaib/)

**License:** MIT, see [LICENSE](LICENSE). Free for personal, academic, and commercial use.

**Author:** Rana Jahanzaib

**Need this built for your stack?** Email me what you're working on: work@withrana.com
