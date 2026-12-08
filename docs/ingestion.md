# OpenAlex ingestion and publication

The pipeline acquires OpenAlex Works API pages, normalizes metadata, records
validation failures, and publishes a completed acquisition to PostgreSQL. It
does not download paper full text or acquire a complete OpenAlex snapshot.

## Requirements

- Python 3.12+ and `uv` (see the repository setup in
  [Getting started](getting-started.md)).
- Network access to the OpenAlex API.
- `OPENALEX_API_KEY` for cursor pagination beyond the first page.
- PostgreSQL and `DATABASE_URL` for publication. Acquisition alone does not
  require a database.

One-page searches can run without a key. Set `OPENALEX_API_KEY` in the local
`.env` before requesting multiple pages. Keep credentials out of source files
and acquisition artifacts. See [data sources and licensing](data-sources.md)
for provider limits and provenance.

## Acquire a bounded search

From the repository root, configure local variables and create an acquisition:

```bash
cp .env.example .env
make ingest QUERY="retrieval augmented generation" ARGS="--max-records 100 --per-page 100"
```

The default output directory is `data/raw/openalex`. Pass `--output` through
`ARGS` to use another directory. The pipeline writes:

- `raw-*.json` provider pages and SHA-256 digests;
- `normalized-*.jsonl` and `normalized-*.parquet` records;
- `quarantine-*.jsonl` records rejected during validation;
- `checkpoint.json` pagination state;
- `manifest.json` query, timestamps, checksums, counts, license note, and
  completeness status.

Resume an interrupted acquisition in the same output directory with the same
query and page size:

```bash
make ingest QUERY="retrieval augmented generation" ARGS="--resume --max-records 100 --per-page 100"
```

The CLI options and bounds are shown by:

```bash
uv run --project pipelines evidencegraph-pipeline openalex-search --help
```

## Publish a completed release

Publishing requires a reachable PostgreSQL database and a complete acquisition
manifest. For the local Compose database:

```bash
docker compose up -d database
make migrate
make publish INPUT=data/raw/openalex
```

The publisher validates the manifest and writes normalized works, identifiers,
resolved citation edges, unresolved references, source provenance, a release
record, and a quality report in a database transaction. If publication fails,
the transaction does not leave a partial release. The command does not delete
or reset the database.

The two CLI commands are explicit, separate operations:

```bash
uv run --project pipelines evidencegraph-pipeline publish-openalex --help
```

## Acquire a bounded peS2o V3 selection

The peS2o V3 adapter downloads one immutable, checksummed compressed shard,
then processes records from that shard as a bounded source-order selection.
The default selection is the first 100 records from shard 0:

```bash
uv run --project pipelines evidencegraph-pipeline pes2o-v3 \
  --output data/raw/pes2o-v3-sample --max-records 100
```

Each V3 shard is hundreds of megabytes or larger. `--max-records` bounds
normalization work and output size; it does not reduce the compressed shard
download. Choose another zero-based `--shard-index`, or pass `--start-record`
to select a deterministic range within that shard. The adapter resolves the
current repository revision once and records its immutable SHA in the manifest;
pass `--revision <40-character-sha>` to repeat a selection against a known
revision. If a download is interrupted, rerun the same command with
`--resume`; the downloader continues from the local partial file and verifies
the final size and SHA-256 before processing.

The output retains the source shard plus `normalized.jsonl`,
`quarantine.jsonl`, and `manifest.json`. Processing rejects source records over
128 MiB; oversized or invalid records are quarantined with their source index
and reason. The manifest distinguishes the
dataset-level ODC-BY note from an individual document license. A missing
per-document license remains explicitly unavailable. peS2o records contain
text and metadata, not complete references; this acquisition does not create
citation edges or publish text into the OpenAlex database.

Use the command's `--help` for the full option list. The source schema and
version can change; the adapter validates observed V3 fields and records the
source repository revision and raw shard digest for each acquisition.

Search and one-hop expansion are served by the Rust API after publication. See
the [API guide](api.md) for route limits and the [data model](data-model.md) for
record semantics.
