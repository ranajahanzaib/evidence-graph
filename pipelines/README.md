# OpenAlex data pipeline

The pipeline acquires OpenAlex Works API pages, validates and normalizes metadata, writes JSONL and Parquet artifacts, and publishes completed releases to PostgreSQL.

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
