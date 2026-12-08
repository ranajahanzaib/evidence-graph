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

## Reproducible dataset profiles

Profiles describe a bounded, real OpenAlex selection in TOML. Start with the
repository's `pipelines/profiles/development.toml` or define query text, topic
IDs, publication years, OpenAlex seed IDs or seed DOIs, and a DOI-list file.
Topic/year filters can be combined with search. DOI imports and citation
neighborhoods retain the provider's work IDs; reference expansion adds works
referenced by the selected seeds, while citing expansion selects works that
reference those seeds. Those are explicit citation relationships from OpenAlex,
not relationships inferred from text similarity.

```bash
make profile PROFILE=pipelines/profiles/development.toml OUTPUT=data/raw/research-sample
make publish INPUT=data/raw/research-sample
```

The `max_records` setting bounds newly acquired records. Keep it at or below
`per_page` for a one-page run without an API key; cursor pagination requires
`OPENALEX_API_KEY`. `sample_seed` requests a reproducible OpenAlex sample for
search or citing-work selections. Explicit DOI and seed selections are exact
provider filters. Selection order follows profile fields: seeds, DOI imports,
requested neighborhoods, then search/topic/year results; the record cap may
stop later selections. DOI files use one DOI per line; blank lines and lines
starting with `#` are ignored, and the file checksum is saved in the profile
manifest.

To add a new selection to an earlier complete OpenAlex release, use a distinct
output directory and retain the parent artifact directory:

```bash
make profile PROFILE=pipelines/profiles/development.toml \
  OUTPUT=data/raw/research-sample-expanded EXTEND_FROM=data/raw/research-sample
```

The child release verifies the parent's raw and normalized checksums, carries
those artifacts forward, skips already-seen source IDs, and records the parent
release identifier. It then writes the combined artifact set and manifest
atomically. Keep each parent release directory available for later expansions.
The manifest records the exact profile, DOI-list checksum when present, query
plans, source IDs, retrieval times, per-file checksums, and the OpenAlex CC0
data license note. Acquisition retains metadata and abstracts supplied by the
API; it does not download full text. One API response page is held in memory at
a time (at most 100 works); disk use depends on the returned metadata and
abstract lengths, and no fixed storage estimate is assumed.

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

## Semantic Scholar acquisition and publication

Semantic Scholar search, references, and citations can be acquired with the
Academic Graph API. Set `SEMANTIC_SCHOLAR_API_KEY` in the environment when you
have a key; it is sent in the request header and is never written to the
artifact. Public access may be throttled, so the adapter honors `Retry-After`,
retries transient failures, and applies a configurable delay between calls.
Citation passages are stored with a display permission flag that defaults to
false. Use `--permit-context-display` only after confirming that the applicable
provider and source terms permit showing those passages to application users.
The API and interface omit passages unless that flag was recorded at
acquisition or import time.

```bash
uv run --project pipelines evidencegraph-pipeline semantic-scholar-search \
  --query "retrieval augmented generation" --max-records 100 \
  --output data/raw/semantic-scholar
uv run --project pipelines evidencegraph-pipeline publish-semantic-scholar \
  --input data/raw/semantic-scholar
```

`--resume` continues using the saved search configuration and checkpoint.
Paper and relationship artifacts retain Semantic Scholar identifiers, field
availability, retrieval times, citation contexts, intents, and influential
indicators as provider observations. Work IDs remain source scoped; this
publisher does not reconcile Semantic Scholar with OpenAlex. The API does not
provide a per-record license field, which is recorded as unavailable.

Semantic Scholar dataset downloads can require separate access. Given an
authorized JSONL artifact and its immutable release identifier, normalize it
without downloading or redistributing the dataset:

```bash
uv run --project pipelines evidencegraph-pipeline semantic-scholar-import-jsonl \
  --source /path/to/authorized-export.jsonl --source-release <release-id> --dataset-kind papers \
  --output data/raw/semantic-scholar-dataset
uv run --project pipelines evidencegraph-pipeline publish-semantic-scholar \
  --input data/raw/semantic-scholar-dataset
```

Publishing is a separate PostgreSQL transaction. It adds source provenance and
does not use Semantic Scholar claims to replace OpenAlex identifiers or
provenance. Unresolved referenced papers remain unresolved rather than
becoming inferred citation edges. Context text and intent are stored only
when supplied by the provider; intent does not establish agreement or
correctness.

Use `--dataset-kind citations` for an authorized citation dataset JSONL export.
Publish citation artifacts after the associated paper works so the publisher
can resolve their source IDs. Unmatched targets stay unresolved.

Search and one-hop expansion are served by the Rust API after publication. See
the [API guide](api.md) for route limits and the [data model](data-model.md) for
record semantics.
