# Scholarly data pipeline

The pipeline acquires OpenAlex Works API pages or selected public snapshot parts, Semantic Scholar API or authorized dataset records, and optional peS2o V3 text shards. It validates and normalizes provider records into provenance-bearing local artifacts. Completed OpenAlex API and snapshot releases and Semantic Scholar releases can be published to PostgreSQL. peS2o text remains a separate artifact and is not converted into citation edges.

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

Identity resolution can be evaluated against a caller-maintained JSONL file of
reviewed same-work and different-work pairs. The file begins with a provenance
manifest containing its source release IDs, retrieval date, license, and review
method. Each pair includes reviewer, review date, and evidence references. The
CLI validates the resolver artifact digests and label references, then writes a
versioned report with pairwise metrics and labeled-record unresolved rates.
See the [research workflow guide](../docs/research-workflows.md#evaluate-identity-links-against-reviewed-labels)
for the input schema and command example. Results describe only supplied labels.

Semantic retrieval can also be measured offline against caller-maintained,
graded relevance judgments. The evaluator validates release IDs and query
sets, retains input hashes and review provenance, and writes an immutable
versioned report with Precision@K, Recall@K, MRR, and nDCG@K. Metrics apply
only to the supplied rankings and judgments. See the [semantic retrieval
evaluation workflow](../docs/research-workflows.md#evaluate-semantic-retrieval-against-reviewed-judgments)
for the JSONL schemas, limitations, and command example. Reports also show
judgment coverage among returned results at each K, separately from relevance
metrics. Both retrieval commands can accept a caller-maintained training work
ID inventory and report exact query and returned-work overlap; absent inventory
is recorded as not assessed.
Both retrieval evaluators can optionally include per-query metrics with
`--include-per-query`; aggregate-only output remains the default.

Directed citation-neighbor retrieval can be evaluated offline against
caller-maintained reviewed edge labels. The run and judgment manifests must
agree on the dataset release and query direction (`references` or `citations`);
the report retains edge source IDs, input hashes, metric denominators, and
judgment coverage among returned results. The evaluator does not infer reverse
edges. See the [citation
retrieval evaluation workflow](../docs/research-workflows.md#evaluate-directed-citation-retrieval-against-reviewed-edges)
for input schemas and command usage. No benchmark results are included.

Reviewed semantic-citation candidate pairs can be summarized with
`evaluate-discovery-candidates`. The report retains provenance and input hash,
and keeps unknown or insufficient-coverage labels explicit. See the [candidate
review workflow](../docs/research-workflows.md#review-semantic-citation-discovery-candidates)
for the schema, command, and limitations. Pass `--include-candidate-details`
to include validated candidate evidence records in deterministic ID order;
aggregate-only output remains the default.

Use `assess-discovery-candidate-distances` to calculate bounded directed
citation paths for supplied candidate pairs against a versioned edge export.
Its report distinguishes paths found within the bound, searches that reach the
bound, complete indexed graphs with no reachable path, and insufficient
coverage. See the [candidate distance workflow](../docs/research-workflows.md#assess-citation-distance-for-candidate-pairs)
for input schemas and status limitations.

Directed graph exports can be checked against caller-reviewed adjacency and
bounded-path expectations with `evaluate-graph-structure`. Its report records
release and direction provenance, input hashes, duplicate and self-edge
counts, out-of-scope edges, and explicit expectation denominators. See the
[graph structure evaluation workflow](../docs/research-workflows.md#validate-directed-graph-structure-against-reviewed-expectations)
for schemas and scope limitations. Pass `--fail-on-mismatch` to return a
nonzero status after writing the report when an assessed expectation fails.

## Generate and publish SPECTER2 embeddings

Install the optional model dependencies, then generate a checkpointed artifact
from a completed normalized OpenAlex release:

```bash
uv sync --project pipelines --locked --extra embeddings
uv run --project pipelines --extra embeddings evidencegraph-pipeline embed-specter2 \
  --input data/raw/openalex --output data/embeddings/openalex-specter2 \
  --batch-size 16 --device auto
uv run --project pipelines --extra embeddings evidencegraph-pipeline publish-embeddings \
  --input data/embeddings/openalex-specter2
```

Set `DATABASE_URL` before publishing. The command uses pinned base-model and
document-adapter revisions. Missing abstracts are represented with the title
alone; records without titles and invalid model outputs are reported as
`invalid`. `--resume` continues a compatible checkpoint; use the same model,
adapter, preprocessing, and runtime configuration. `--max-records` creates a
partial artifact that must be resumed to completion before publication.

The manifest records the model and adapter revisions, representation,
preprocessing, model-configured dimension, runtime, and expected numerical
variation. CPU runs with identical inputs and settings are expected to match;
accelerator kernels may produce small floating-point differences across
devices or runtimes. PostgreSQL needs the `vector` extension; the indexed
Compose database image includes it. Each distinct model, adapter, representation,
preprocessing, and dimension combination has a separate embedding space.

The optional query encoder uses the SPECTER2 adhoc-query adapter alongside the
document proximity adapter. It follows the [SPECTER2 search-task guidance](https://github.com/allenai/SPECTER2#huggingface), using `allenai/specter2_adhoc_query` pinned to revision `3f4448817028388648a74349ece07af4518ec5bd` for raw queries and the document space's pinned proximity adapter for candidates. Run it locally with:

```bash
uv run --project pipelines --extra embeddings evidencegraph-pipeline \
  serve-query-embeddings --host 127.0.0.1 --port 8081 --device auto
```

Set `SPECTER2_QUERY_URL` for the API process. Compose can start both the indexed
stack and the encoder with `make compose-semantic`.

### Semantic atlas projections

Generate a release-scoped, reproducible two-component PCA projection from one
published embedding run:

```bash
DATABASE_URL=postgresql://... uv run --project pipelines \
  evidencegraph-pipeline project-semantic-atlas --release-id RELEASE_ID \
  --max-points 5000 --seed 42
```

Use `--embedding-space-id` to select a specific versioned model and adapter.
The command deterministically samples by work ID and seed, centers the vectors,
and records the source artifact digest, model/license metadata, preprocessing,
NumPy version, component method, sample size, seed, projected count, and release
coverage in PostgreSQL. It stores coordinates and is idempotent for the same
source artifact and configuration. Use `make atlas RELEASE_ID=...` for the same
workflow with values loaded from `.env`.

For reproducible subsets or incremental expansions, use a TOML profile with
`openalex-profile` or `make profile`; see the [dataset profile guide](../docs/ingestion.md#reproducible-dataset-profiles).
For bounded compressed snapshot selections, use `openalex-snapshot`; see the
[snapshot subset guide](../docs/ingestion.md#acquire-a-bounded-openalex-snapshot-subset).

## Optional metadata providers

Run `metadata-lookup` once per provider and source identifier. The adapters
write a provenance-bearing observation and manifest without merging conflicting
provider claims:

```bash
uv run --project pipelines evidencegraph-pipeline metadata-lookup \
  --provider crossref --identifier 10.1234/example \
  --output data/raw/metadata/crossref-example
```

See the [provider adapter guide](../docs/data-sources.md#optional-metadata-adapters)
for supported identifier types, configuration, and source rights notes.

## Acquire and publish Semantic Scholar

```bash
SEMANTIC_SCHOLAR_API_KEY=... uv run --project pipelines evidencegraph-pipeline semantic-scholar-search \
  --query "retrieval augmented generation" --max-records 100 --output data/raw/semantic-scholar
uv run --project pipelines evidencegraph-pipeline publish-semantic-scholar \
  --input data/raw/semantic-scholar
```

The API key is optional for public endpoints and is sent only in the request
header. Set `DATABASE_URL` to publish. Use `--resume` with the same query,
limits, and output directory after an interrupted search. For dataset access
granted through Semantic Scholar, normalize an authorized JSONL export with
`semantic-scholar-import-jsonl --source <file> --source-release <release-id>
--dataset-kind papers|citations --output <directory>`. Papers and citation
observations can be imported as separate artifacts; publish citation data after
the corresponding works are indexed. The pipeline does not request access or
redistribute the gated dataset. See the [Semantic Scholar ingestion guide](../docs/ingestion.md#semantic-scholar-acquisition-and-publication).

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
