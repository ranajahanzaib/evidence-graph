# Scholarly data pipeline

The pipeline acquires OpenAlex Works API pages and optional peS2o V3 text shards, validates and normalizes provider records, and writes provenance-bearing local artifacts. Completed OpenAlex releases can be published to PostgreSQL. peS2o text remains a separate artifact and is not converted into citation edges.

## Install

From the repository root:

```bash
uv sync --project pipelines --locked
```

## Acquire and publish

```bash
uv run --project pipelines evidencegraph-pipeline openalex-search \
  --query "retrieval augmented generation" --max-records 100 --per-page 100
uv run --project pipelines evidencegraph-pipeline publish-openalex \
  --input data/raw/openalex
```

Set `OPENALEX_API_KEY` in the environment for cursor pagination beyond the first page, and set `DATABASE_URL` before publishing. See the [getting-started guide](../docs/getting-started.md), [data-source notes](../docs/data-sources.md), and [API documentation](../docs/api.md) for configuration and data handling details.

The complete artifact, resume, and database publication workflow is documented
in the [OpenAlex ingestion guide](../docs/ingestion.md). The guide lists only
commands currently provided by the pipeline CLI.

## Acquire a bounded peS2o V3 selection

```bash
uv run --project pipelines evidencegraph-pipeline pes2o-v3 \
  --output data/raw/pes2o-v3-sample --max-records 100
```

The adapter downloads and verifies one complete compressed shard, then
normalizes only the requested source-order range. A single shard is hundreds
of megabytes or larger; `--max-records` bounds processed records, not download
size. Use `--resume` to continue an interrupted shard download. See the
[peS2o ingestion guide](../docs/ingestion.md#acquire-a-bounded-pes2o-v3-selection)
for provenance and license handling.
