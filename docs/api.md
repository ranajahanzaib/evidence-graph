# API

The versioned API reference is served at `GET /openapi.json` and maintained in
[`openapi.json`](openapi.json). Every response includes an `X-Request-Id`
header. Errors use a JSON object with an `error` message; error responses do not
include database or provider internals. JSON response compression is enabled
when the client advertises support. The Worker uses a typed client for the
indexed API wire responses in [`worker/indexed-api.ts`](../worker/indexed-api.ts).
When the Worker returns an indexed response, it preserves the API request ID and
marks that proxied response `no-store` so the identifier stays response-specific.
Request URIs are limited to 2048 bytes, request bodies to 1 KiB, and each client
IP is limited to 120 requests per 60-second window. Requests over the limit
receive `429` and `Retry-After`; a full bounded limiter returns `503`.

## Health

- `GET /health` returns process health even when no database is configured.
- `GET /ready` returns `503` when the PostgreSQL pool is missing or unavailable.

## Indexed work search

`GET /api/v1/search?q=<terms>&limit=<n>&mode=keyword|semantic|hybrid`

- `q` is required and must contain 2–240 characters after trimming.
- `limit` defaults to 24 and is bounded to 1–50. `mode` defaults to `keyword`.
- Optional metadata filters include `from_year`, `to_year`, `publication_type`, `open_access`, `has_abstract`, `has_full_text`, and `retracted`.
- Query values are validated and bounded. The response identifies the retrieval time, active dataset release when available, and total matching works.
- Keyword mode uses PostgreSQL full-text ranking over title and abstract. Semantic mode performs exact cosine retrieval in one compatible embedding space. Hybrid mode gets an HNSW candidate set, exactly reranks those candidates, and combines semantic and keyword ranks with reciprocal rank fusion using k=60.
- Hybrid candidate search uses the pinned 768-dimensional SPECTER2 vectors, increased HNSW search breadth, and strict iterative scanning so selective metadata filters can continue past rejected candidates on supported vector-extension versions.
- The response identifies requested and used modes, fallback reasons, retrieval method, embedding-space ID, and per-work ranking evidence. Similarity and keyword scores are ranking signals, not calibrated probabilities.
- `evaluate_approximate=true` is available only with hybrid mode. It runs an exact full scan and reports candidate `approximate_recall_at_k`; use this opt-in parameter for query-level evaluation, not routine traffic.
- When the query encoder or a compatible vector space is unavailable, semantic and hybrid modes explicitly return keyword results with a fallback reason.
- Each work reports its internal ID, OpenAlex source ID when present, DOI, metadata, provider citation count, resolved reference targets, and abstract.

The Cloudflare Worker route `GET /api/search` tries this API when `EVIDENCEGRAPH_API_URL` is configured and the requested filters and sort are supported by the indexed corpus. Otherwise it uses OpenAlex keyword search and marks the fallback. Authentication is not implemented. The in-memory rate limit is per process and does not replace edge or gateway protection across multiple replicas.

## Semantic atlas

`GET /api/v1/atlas?projection_id=<sha256>&q=<terms>&topic=<source-topic>&from_year=<year>&to_year=<year>&publication_type=<type>&open_access=<boolean>&limit=<n>`

The endpoint returns points from the latest or requested stored projection. It
reports the dataset release, embedding-space ID, model and adapter revisions,
representation, preprocessing, model license, projection method and
parameters, generation time, and embedding coverage. Missing work counts are
unknown when the release manifest has no normalized-record count. Responses are
bounded to 5,000 points and support title/abstract search plus source-topic,
year, publication-type, and open-access filters.

The atlas uses deterministic two-component PCA over the selected embedding run.
Run `make atlas RELEASE_ID=<id>` (or `uv run --project pipelines
evidencegraph-pipeline project-semantic-atlas --release-id <id>`) to store a
versioned projection. The configured seed selects
a stable sample when the release exceeds the point cap. Coordinates are a
projection of embedding distances, not citation edges or evidence of a
scientific relationship. The UI colors points by source-assigned topics and
does not calculate algorithmic clusters.

## One-hop relationship expansion

`GET /api/v1/works/{id}/relationships?direction=references|citations&limit=<n>&offset=<n>`

- Resolves either an internal work ID or an exact provider identifier present in `work_identifiers`.
- Relationship identifiers and cursors are limited to 256 bytes and reject control characters.
- `direction=references` returns indexed cited works; `direction=citations` returns indexed works that cite the selected work.
- `limit` defaults to 24 and is bounded to 1–50. `offset` defaults to 0 and is bounded to 0–10,000 for existing clients. New clients can use `nextCursor` to continue after the last relationship ID; do not combine `cursor` and nonzero `offset`.
- `total` counts relationships present in the indexed database, not the provider's global cited-by count.
- `availableCount` repeats that full indexed relationship count, while `returnedCount` is the number of work records included on this page. A difference can occur when an edge points to a work record that is not present in the index.
- `selectionStrategy` is `work_id_ascending`; cursor pages continue after the last relationship ID in that order.
- Returns work metadata and the active published release identifier. It does not download a complete neighborhood or traverse multiple hops.
- The additive `nextCursor` response field is `null` when the page is complete. Existing offset-based clients remain supported.

The Cloudflare Worker route `GET /api/relationships` tries the Rust endpoint when `EVIDENCEGRAPH_API_URL` is configured. Indexed pages can continue with `cursor=<nextCursor>` from the previous response; do not combine a cursor with an offset. The workspace uses this cursor to continue indexed neighborhoods beyond the live-provider offset limit. If a cursor request cannot reach the indexed API, it returns an error so it is not silently reinterpreted as a live-provider page. Initial requests and live-provider fallback use offsets, with live pagination capped at offset 200. Missing records and provider scope limits can make the returned subset smaller than the reported relationship total.

The interactive workspace combines search results and expanded works up to 500 unique works. At that limit it stops further neighborhood expansion and reports the cap; source-reported relationship counts remain unchanged. This limit also keeps saved graph sessions within their restore size.

## Citation context inspection

`GET /api/v1/works/{id}/citation-contexts?direction=references|citations&limit=<n>&offset=<n>`

- Returns provider-supplied context passages, intent labels, influential indicators, source-record identifiers, release, retrieval date, and rights note for one hop around the selected work.
- Only rows with `display_permitted=true` are returned. The flag defaults to false and is set during Semantic Scholar acquisition or dataset import only when an operator explicitly confirms that applicable terms permit display.
- An empty context page means no display-permitted passages were returned for that scope; it does not mean that citation relationships are absent.
- Passage and attribution strings are rendered as text by the web app. Intent and influential indicators remain provider observations and do not establish agreement or correctness.
- The Worker route `GET /api/citation-contexts` returns an explicit unavailable source when no indexed API is configured; it does not infer contexts from abstracts or other text.

## Corpus observatory

`GET /api/v1/observatory?release_id=<published-release-id>`

- Defaults to the latest published release. The response includes all published release choices with source, source release, retrieval time, and publication time.
- Work counts and field completeness are scoped to provider identifiers attached to the selected release. Each field reports observed, missing, and scoped work counts; missing values are not presented as zero observations.
- Year and publication-type coverage describe fields present on scoped works. Provider identifier counts and identity-resolution counts include only identifiers attached to the named release. Field-level provider attribution is reported as unavailable because the current schema does not store that provenance. Citation-source, unresolved-reference, and citation-context counts retain their distinct meanings; citation edges are provider observations and are not inferred from text similarity.
- Validation counts, the publication quality report, and licensing notes are read from the published release manifest. Absent manifest values remain `null` in the downloadable report.
- Embedding coverage reports unavailable because the current database has no versioned embedding store; it is not reported as zero.
- The web app's Corpus observatory page exports the currently selected report as JSON. All figures describe the indexed release and do not estimate full literature coverage.

## Citation evidence and source coverage

`GET /api/v1/works/{id}/citation-evidence?direction=references|citations&limit=<n>&offset=<n>`

- Returns canonical directed edges with their separate provider, source release, optional source-record ID, and influential observation. Provider evidence is not combined into duplicate graph edges.
- For `direction=references`, unresolved provider identifiers are returned with provider, release, reason, and discovery time. They remain unresolved and do not become citation edges. For `direction=citations`, the unresolved-reference list is empty and `unresolvedTotal` is `null` because unresolved identifiers belong to other citing works.
- `sourceCoverage` lists published source releases and corpus-wide counts of stored provider edge records and unresolved identifiers. It also includes available publish-report counts for duplicate references, already-present canonical edges, skipped self-references, chronology anomalies, references seen, and quarantined records.
- A missing publish-report value is `null` and means that release did not record that metric. A recorded zero remains `0`. These counts describe database observations by release and do not prove provider completeness for a particular work.
- The response can span multiple releases, so `datasetReleaseId` is `null`; use each evidence entry and coverage row's release ID to identify its scope. `limit` defaults to 24 and is bounded to 1–50; `offset` defaults to 0 and is bounded to 0–10,000 for both edge and unresolved-reference pages.
- Provider-reported cited-by counts, canonical indexed edges, and the currently visible graph remain separate measures. Citation contexts are exposed separately and only when their display-permission flag is true.
