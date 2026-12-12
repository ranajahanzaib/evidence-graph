# Research workflows and evaluation status

This guide describes implemented methods and makes unavailable workflows
explicit. It does not report corpus-wide coverage, retrieval quality, or
performance figures; no such evaluation has been run for this project.

## Identity and citation reconstruction

The acquisition database keeps source records distinct. To produce an auditable
cross-provider identity artifact, run `resolve-identities` over completed,
normalized releases and metadata observations. Exact normalized identifiers
are linked in precedence order: DOI, PMCID, PMID, arXiv, OpenAlex,
Semantic Scholar, MAG, ACL, DBLP, and Corpus ID. Source IDs, dataset release
IDs, retrieval dates, licensing notes, input manifest and artifact checksums,
shared identifier evidence, and metadata differences are retained. Conflicting
exact identifiers keep records out of a resolved group and create review
candidates.

Title candidates require a similar normalized title, a shared full author name,
and publication years within one year. Their ranking score is not a probability;
they never create links or groups. Unicode titles are preserved without
transliteration or inferred translation equivalence. The output includes
separate JSONL files for exact links, review candidates, unresolved records,
and exact identity groups, with a manifest and quality report scoped only to the
provided inputs. No accuracy or corpus-coverage metrics are inferred unless a
caller supplies reviewed pair labels to the identity evaluator below.

Example, after acquiring completed source releases:

```bash
uv run --project pipelines evidencegraph-pipeline resolve-identities \
  --input data/raw/openalex \
  --input data/raw/semantic-scholar \
  --input data/raw/crossref \
  --output data/derived/identity-resolution
```

The command accepts normalized work artifacts and individual metadata lookup
observation directories, including identifier-bearing PMID, PMC, DOI, arXiv,
ORCID, and other supported records. Organization-only records do not become
works. The generated artifact is reviewable output; it does not rewrite
database work IDs or merge citation edges. Citation target resolution remains
source-scoped to acquired OpenAlex work IDs. Unresolved reference IDs retain
their provider and release provenance.

### Evaluate identity links against reviewed labels

The evaluator accepts a caller-maintained JSONL file. Its first row is a
provenance manifest; later rows are reviewed pairs. Preserve actual release IDs,
retrieval date, license, reviewer, review date, and evidence references. Do not
use the example placeholders as records or observed labels.

```json
{"record_type":"manifest","schema_version":1,"dataset_id":"review-set-id","source_release_ids":["release-id"],"retrieved_at":"2026-01-01T00:00:00Z","license":"license identifier or note","review_method":"describe the review method"}
{"record_type":"pair_label","left_record_ref":"provider::source-id-1","right_record_ref":"provider::source-id-2","same_work":true,"reviewer":"reviewer-id","reviewed_at":"2026-01-02T00:00:00Z","evidence":"cite the reviewed identifier or source evidence"}
```

Run the evaluator against a completed identity artifact:

```bash
uv run --project pipelines evidencegraph-pipeline evaluate-identities \
  --resolution data/derived/identity-resolution \
  --labels data/evaluation/reviewed-pairs.jsonl \
  --output data/evaluation/identity-report.json
```

The report records hashes for the labels and resolver manifest, pairwise
precision, recall, F1, confusion counts, and unresolved-record rate with their
denominators. Metrics cover only the supplied reviewed pairs and records; they
do not estimate corpus-wide quality. The evaluator does not create labels or
claim results for retrieval or discovery workflows.

## Evaluate semantic retrieval against reviewed judgments

The offline `evaluate-semantic-retrieval` command compares caller-supplied
semantic rankings with graded, reviewed relevance judgments. The two JSONL
files start with versioned manifests. Run rows contain a query ID, query text,
and ordered work IDs; judgment rows contain the same query ID and work IDs
with relevance grades from 0 (not relevant) through 3 (high). Both manifests
must identify the same dataset release. The retrieval manifest records the
retrieval method, embedding-space digest, configuration, retrieval timestamp,
and license note. The judgment manifest records its review method, source
release, retrieval and review timestamps, and license note. Include source IDs
for judgments when available.

The following records are schema examples only; replace every placeholder
with caller-owned data and truthful provenance before running an evaluation.

```json
{"record_type":"manifest","schema_version":1,"run_id":"example-run","dataset_release_id":"release-id","retrieval_method":"semantic_exact","embedding_space_id":"64-character-lowercase-sha256","retrieval_config":{"metric":"cosine","limit":10},"retrieved_at":"2026-01-01T00:00:00Z","license_note":"license identifier or note"}
{"record_type":"query","query_id":"query-1","query_text":"example query","work_ids":["provider::work-id-1","provider::work-id-2"]}
```

```json
{"record_type":"manifest","schema_version":1,"judgment_set_id":"review-set-id","dataset_release_id":"release-id","review_method":"describe the review method","retrieved_at":"2026-01-01T00:00:00Z","reviewed_at":"2026-01-02T00:00:00Z","license_note":"license identifier or note"}
{"record_type":"query_judgments","query_id":"query-1","judgments":[{"work_id":"provider::work-id-1","relevance":3,"source_ids":["review-source-id"]},{"work_id":"provider::work-id-2","relevance":0}]}
```

Run the evaluator with selected cutoff ranks:

```bash
uv run --project pipelines evidencegraph-pipeline evaluate-semantic-retrieval \
  --rankings data/evaluation/rankings.jsonl \
  --judgments data/evaluation/reviewed-relevance.jsonl \
  --training-works data/evaluation/training-work-ids.jsonl \
  --ks 1,5,10 \
  --include-per-query \
  --output data/evaluation/semantic-retrieval-report.json
```

The report records input hashes, run and review provenance, configuration,
evaluator version, deterministic evaluation ID, and metric denominators.
Precision@K uses K as its per-query denominator, including unfilled positions;
Recall@K and nDCG@K omit queries without positive judgments and report that
denominator. MRR uses every supplied query. Unjudged retrieved works count as
zero relevance. The report is immutable at its output path. Results describe
only the supplied queries, rankings, judgments, and release; they do not
estimate corpus-wide retrieval quality. `judgment_coverage_at_k` reports the
pooled number of returned work IDs with explicit labels divided by the number
of work IDs actually returned at K. It is unknown when no IDs were returned;
it describes label completeness, not relevance quality.

Add `--include-per-query` to include the same MRR, Precision@K, Recall@K,
nDCG@K, and judgment-coverage measures by sorted query ID. Recall and nDCG are
null for a query with no positive judgments; judgment coverage is null when no
results were returned. Per-query numerator and denominator fields reconcile
with the aggregate report. This option adds several metric records per query
and selected K, so omit it when only aggregate values are needed.

Both retrieval evaluators accept an optional `--training-works` inventory to
compare exact canonical work IDs. Run query rows may include `query_work_id`;
free-text queries without a work ID have query overlap marked `not_assessed`.
Reports include the inventory provenance and hash, exact query and returned
work overlap counts, and a deterministic sample limited to 100 IDs. Without an
inventory, overlap is `not_assessed`, not zero. Exact ID comparison cannot
detect versions, titles, text, or training records omitted from the inventory.

The inventory is JSONL with a provenance manifest followed by one record for
each work ID. Provide caller-maintained data and accurate source, release,
recording date, method, and license details:

```json
{"record_type":"manifest","schema_version":1,"training_set_id":"training-set-id","source":"describe the source","source_release_ids":["source-release-id"],"recorded_at":"2026-01-01T00:00:00Z","inventory_method":"describe how work IDs were enumerated","license_note":"license identifier or note"}
{"record_type":"work","work_id":"provider::canonical-work-id"}
```

## Evaluate directed citation retrieval against reviewed edges

The offline `evaluate-citation-retrieval` command compares ordered citation
neighbors with caller-supplied reviewed directed-edge labels. Its versioned run
manifest records the dataset release, retrieval method and configuration,
retrieval time, license note, and `citation_direction`. Use `references` when a
query work retrieves works it cites; use `citations` when it retrieves works
that cite the query. The direction must match in the run and judgment
manifests. Returned neighbors never create reverse edges.

Each run query identifies its `query_work_id` and ordered `work_ids`. Judgment
records use the same query IDs and work IDs; grade 1 means a reviewed directed
edge in the stated direction, while grade 0 means a reviewed non-edge only in
the declared release scope. Include provider record or edge IDs in `source_ids`
where available. These are schema examples only; replace all placeholders with
caller-owned records and truthful provenance.

```json
{"record_type":"manifest","schema_version":1,"run_id":"example-run","dataset_release_id":"release-id","retrieval_method":"indexed_citation_adjacency","citation_direction":"references","retrieval_config":{"page_limit":24},"retrieved_at":"2026-01-01T00:00:00Z","license_note":"license identifier or note"}
{"record_type":"query","query_id":"query-1","query_work_id":"provider::query-work-id","work_ids":["provider::work-id-1","provider::work-id-2"]}
```

```json
{"record_type":"manifest","schema_version":1,"judgment_set_id":"review-set-id","dataset_release_id":"release-id","citation_direction":"references","review_method":"describe directed-edge review","retrieved_at":"2026-01-01T00:00:00Z","reviewed_at":"2026-01-02T00:00:00Z","license_note":"license identifier or note"}
{"record_type":"query_judgments","query_id":"query-1","query_work_id":"provider::query-work-id","judgments":[{"work_id":"provider::work-id-1","relevance":1,"source_ids":["provider-edge-record-id"]},{"work_id":"provider::work-id-2","relevance":0,"source_ids":["review-record-id"]}]}
```

Run the evaluator with selected cutoff ranks:

```bash
uv run --project pipelines evidencegraph-pipeline evaluate-citation-retrieval \
  --rankings data/evaluation/citation-rankings.jsonl \
  --judgments data/evaluation/reviewed-citation-edges.jsonl \
  --training-works data/evaluation/training-work-ids.jsonl \
  --ks 1,5,10 \
  --include-per-query \
  --output data/evaluation/citation-retrieval-report.json
```

The report records input hashes, source IDs, run and review provenance,
direction, metric denominators, and a deterministic evaluation ID. Precision@K
uses K as its per-query denominator, including unfilled result positions.
Recall@K and nDCG@K omit queries without positive edge labels and report that
denominator; MRR uses every supplied query. Results apply only to the supplied
rankings, reviewed edges, direction, and release. Incomplete labels can bias
the metrics. `judgment_coverage_at_k` reports the pooled labeled returned IDs
over all IDs actually returned at K; it is unknown when none were returned and
does not measure retrieval quality. Without `--training-works`, training/test
overlap is not assessed; with an inventory, only exact work-ID overlap is
measured as described above.

Add `--include-per-query` to include the MRR, Precision@K, Recall@K, nDCG@K,
and judgment-coverage breakdown by sorted query ID. Undefined recall/nDCG and
coverage with no returned neighbors remain null. The option adds per-query
details for every selected K and is omitted by default to keep aggregate
reports compact.

Citation edges are directed **citing work → cited work** and come only from
provider reference records. A text-map similarity, shared topic, author, venue,
or citation count never creates an edge. Missing edges describe the loaded or
indexed scope; they do not establish that a citation does not exist.

Semantic Scholar acquisition can store provider-supplied citation contexts,
but the web API returns passages only when release permissions allow display.
Use the citation-evidence API to inspect per-edge provider provenance and
unresolved reference IDs. See the [data model](data-model.md), [API reference](api.md), and [methodology](methodology.md).

## Search and visualizations

The workspace supports live OpenAlex keyword search and optional PostgreSQL
full-text search over titles and abstracts. The text map is a local TF-IDF
projection of a bounded set of returned records; SPECTER2 embeddings and
semantic or hybrid retrieval are not connected.

| View                   | Data shown                                    | Relationship meaning                                                        |
| ---------------------- | --------------------------------------------- | --------------------------------------------------------------------------- |
| Network                | Currently loaded works                        | Observed directed citation edges.                                           |
| Timeline               | Returned works with publication years         | Time placement plus observed citation edges between loaded works.           |
| Evidence graph         | Works, OpenAlex topics, and venue labels      | Solid arrows are citations; separate metadata connectors are not citations. |
| Venue flows            | Loaded citing/cited works with venue metadata | Aggregated observed citation edges.                                         |
| Author · topic · venue | Metadata paths on returned records            | Co-occurrence only; paths do not represent citations.                       |
| Text map               | Bounded title and abstract TF-IDF projection  | Term similarity only; never a citation.                                     |
| Citation distribution  | Provider-reported citation counts             | External provider counts, not the displayed edge count or a quality score.  |
| Shared relationships   | Currently loaded citation edges and references | Separate co-citation and bibliographic-coupling metrics with their evidence. |
| Citation paths         | Currently loaded works and observed edges      | Bounded shortest path; no path in this scope is not a corpus-wide absence.   |
| Communities & flows    | Loaded citation edges, topics, and venues      | Weak components are inferred; topic and venue labels remain source assigned. |
| Compare works          | Two to four returned works and the loaded graph | Source metadata, provider citation totals, observed edges, shared references and loaded shared citers are distinct measures. Semantic similarity is unavailable without embeddings. |
| Graph metrics          | Indexed release and up to 250 loaded works       | Directed degree, PageRank, betweenness, directed density, degree distribution, local clustering, greedy modularity communities, cross-community edges, and citation age over in-scope observed edges. |
| Export                 | Currently visible result and graph scope         | Bibliographic metadata, in-scope directed edges, indexed analytics, or the current visualization with provenance. |

Exports include query, source, retrieval time, release, active filters, graph scope,
selected work, generation time, measure definitions where applicable, and a
licensing note. Abstracts and full text are excluded. Limits are 250 works,
10,000 in-scope edges, and 10 MB per data export. Bibliographic formats include
BibTeX, RIS, and CSL-JSON; graph formats include JSON, GraphML, GEXF, and node
or edge CSV. Analytics are available as CSV or JSON for indexed releases.
Parquet export is unavailable and is reported as such. PNG export is available
for the canvas network and SVG-rendered charts; SVG export is available only
when the selected visualization is an SVG. The text map is excluded from image
export because its labels are derived from abstract text. PNG exports include a
provenance sidecar, and SVG files carry provenance metadata.

Graph metrics are calculated in a dedicated browser worker from the loaded
indexed graph and show the release, scope, and calculation time. Changing the
scope or leaving the metrics view terminates the pending calculation. Citation
age is citing
publication year minus cited publication year and is reported only for edges
with both years; negative values are counted as chronology anomalies. PageRank
uses directed unweighted edges, damping 0.85, uniform dangling-node handling,
and stops at L1 difference below 1e-10 or after 100 iterations. Betweenness is
normalized directed Brandes centrality over ordered node pairs. Clustering is
the mean local coefficient on the undirected projection over works with at
least two distinct neighbors. Greedy modularity merges communities only when
the measured modularity gain is positive; cross-community counts keep citation
direction. Directed degree assortativity is the Pearson correlation between
citing-work out-degree and cited-work in-degree across observed edges; it is
unavailable when there are fewer than two edges or either series has zero
variance. Algorithms are deterministic and use no random seed. Graphs above
250 works are not calculated. Historical edge snapshots and a documented
citation-burst baseline are unavailable, so the workspace does not report
temporal change or burst scores.

The comparison workspace reports missing fields as unavailable, shows citation
neighborhoods only within the loaded graph, and labels reference IDs outside
that graph. Share links restore the search and selected IDs when those records
are returned again. JSON exports include source, retrieval, release, filter,
scope, and measure definitions; they exclude abstracts. A missing direct edge
does not establish that no citation exists outside the returned source records.

The screenshots in [`docs/screenshots`](screenshots/) are captures of the
running workspace with returned publication records. Their displayed counts
describe the pictured query and graph scope; they are not benchmark results or
corpus-wide measurements.

### Review semantic-citation discovery candidates

The offline `evaluate-discovery-candidates` command validates and summarizes
caller-generated, caller-reviewed candidate pairs. The JSONL file begins with
a manifest containing candidate-set ID, source release IDs, retrieval method
and time, review method, and license note. Each candidate records its two work
IDs, source record IDs, semantic method and score, indexed-graph distance
status, coverage status, duplicate/version disposition, topical-relation label,
reviewer, review time, and evidence references.

Graph distance is either a positive citation path length or an explicit status:
`no_path_within_limit`, `no_path_in_indexed_graph`, `not_assessed`, or
`insufficient_coverage`. Coverage is `sufficient`, `insufficient`, or
`unknown`. Duplicate labels are `duplicate`, `version`, `not_duplicate`, or
`unknown`; topical relation labels are `related`, `partially_related`,
`unrelated`, or `unknown`. Unknown and insufficient-coverage values remain
explicit in the report and are not treated as negative findings. These are
schema examples only; use records and labels supported by the source data and
review evidence.

A `no_path_in_indexed_graph` status requires `sufficient` coverage. Use a null
`semantic_score` when no score was recorded; the report counts it as
`not_assessed` rather than zero.

```json
{"record_type":"manifest","schema_version":1,"candidate_set_id":"candidate-set-id","source_release_ids":["release-id"],"retrieval_method":"describe candidate generation","retrieved_at":"2026-01-01T00:00:00Z","review_method":"describe review procedure","license_note":"license identifier or note"}
{"record_type":"candidate","candidate_id":"candidate-1","left_work_id":"provider::work-id-1","right_work_id":"provider::work-id-2","source_ids":["provider::source-record-id"],"semantic_method":"describe similarity method","semantic_score":0.82,"graph_distance_status":"distance","citation_path_length":3,"coverage_status":"sufficient","duplicate_status":"not_duplicate","topical_relation":"related","reviewer":"reviewer-id","reviewed_at":"2026-01-02T00:00:00Z","review_evidence":["review evidence reference"]}
```

```bash
uv run --project pipelines evidencegraph-pipeline evaluate-discovery-candidates \
  --candidates data/evaluation/discovery-candidates.jsonl \
  --output data/evaluation/discovery-candidate-report.json
```

Add `--include-candidate-details` to place the validated per-candidate work
IDs, source IDs, semantic method and score, graph distance and coverage,
duplicate and topical labels, reviewer, review timestamp, and evidence
references into the report. Records are sorted by candidate ID. Detailed
reports are larger; aggregate-only output remains the default. The option is
recorded in the report configuration and changes its evaluation ID.

The report includes the candidate file hash, deterministic evaluation ID,
label counts, and duplicate/topical-label counts grouped by coverage and graph
distance state. The evaluator does not generate candidates, calibrate semantic
scores, or estimate corpus-wide retrieval quality. Graph-distance statuses
apply only to the indexed graph and search limit recorded by the caller.
Reviewed candidates remain exploratory and do not establish neglected,
replicated, or absent science.

### Assess citation distance for candidate pairs

The offline `assess-discovery-candidate-distances` command computes shortest
directed paths for caller-supplied candidate pairs in a versioned edge export.
Candidate and edge manifests must agree on source release IDs and citation
direction. The candidate manifest also declares `scope_work_ids` and
`graph_complete`; set the latter to true only when the edge artifact contains
the complete directed graph for that declared scope.

```json
{"record_type":"manifest","schema_version":1,"dataset_id":"candidate-pairs-id","source_release_ids":["release-id"],"citation_direction":"references","retrieved_at":"2026-01-01T00:00:00Z","license_note":"license identifier or note","scope_work_ids":["provider::work-id-1","provider::work-id-2"],"graph_complete":false}
{"record_type":"candidate","candidate_id":"candidate-1","source_work_id":"provider::work-id-1","target_work_id":"provider::work-id-2","source_ids":["provider::candidate-source-id"]}
```

Edge JSONL uses the versioned manifest and `source_work_id`,
`target_work_id`, and `source_ids` records from the graph structure workflow.
Run the assessment with an optional maximum depth from 1 through 32 (default
6):

```bash
uv run --project pipelines evidencegraph-pipeline assess-discovery-candidate-distances \
  --candidates data/evaluation/discovery-pairs.jsonl \
  --edges data/evaluation/citation-edges.jsonl \
  --max-depth 6 \
  --output data/evaluation/discovery-distances.json
```

The report sorts candidates by ID and records the input hashes, source and
license provenance, configured depth, shortest paths found within the bound,
and status counts. `no_path_within_limit` means the search reached its depth
bound; a longer path may exist. `no_path_in_indexed_graph` is emitted only for
a declared complete graph when the reachable component is exhausted before
the bound. A missing path in an incomplete graph, or an endpoint outside the
declared scope, remains `insufficient_coverage`, including when the bounded
search reaches its depth limit. These statuses describe only the supplied
directed edge artifact; semantic similarity never creates a citation.

### Validate directed graph structure against reviewed expectations

The offline `evaluate-graph-structure` command compares a caller-supplied,
directed edge export with reviewed adjacency and bounded-path expectations.
Both JSONL files begin with a manifest that records dataset ID, source release
IDs, citation direction, retrieval time, and license note. The expectations
manifest also lists the complete `scope_work_ids` inventory for the evaluation.
Use `references` for outgoing cited works and `citations` for incoming citing
works. These directions are checked and never reversed implicitly.

Edge rows use `source_work_id`, `target_work_id`, and one or more `source_ids`.
Expectation rows can list a complete outgoing neighbor set for a work, or a
bounded path query with an expected path, `no_path_within_limit`,
`not_assessed`, or `insufficient_coverage` status. Empty `target_work_ids` is
valid when the reviewed work has no in-scope outgoing neighbors. These are
schema examples only; provide records, source IDs, and reviewed expectations
supported by the actual release and review evidence.

```json
{"record_type":"manifest","schema_version":1,"dataset_id":"edge-export-id","source_release_ids":["release-id"],"citation_direction":"references","retrieved_at":"2026-01-01T00:00:00Z","license_note":"license identifier or note"}
{"record_type":"edge","source_work_id":"provider::work-id-1","target_work_id":"provider::work-id-2","source_ids":["provider-edge-record-id"]}
```

```json
{"record_type":"manifest","schema_version":1,"dataset_id":"reviewed-graph-check-id","source_release_ids":["release-id"],"citation_direction":"references","retrieved_at":"2026-01-02T00:00:00Z","license_note":"license identifier or note","scope_work_ids":["provider::work-id-1","provider::work-id-2"]}
{"record_type":"adjacency_expectation","source_work_id":"provider::work-id-1","target_work_ids":["provider::work-id-2"]}
{"record_type":"path_expectation","query_id":"reviewed-path-1","source_work_id":"provider::work-id-1","target_work_id":"provider::work-id-2","max_depth":1,"expected_status":"path","expected_path":["provider::work-id-1","provider::work-id-2"]}
```

```bash
uv run --project pipelines evidencegraph-pipeline evaluate-graph-structure \
  --edges data/evaluation/citation-edges.jsonl \
  --expectations data/evaluation/reviewed-graph-expectations.jsonl \
  --output data/evaluation/graph-structure-report.json \
  --fail-on-mismatch
```

Reports include both input hashes, deterministic evaluation ID, release and
direction provenance, adjacency matches with missing and unexpected
neighbors, bounded paths, duplicate and self-edge counts, out-of-scope edge
counts, and declared but uncovered scope works. Adjacency expectations are
complete for their named source work only; uncovered works are reported and
excluded from that denominator. `no_path_within_limit` is bounded to the
supplied graph and depth. Not-assessed and insufficient-coverage path
expectations remain visible and are excluded from path accuracy denominators.
No citation is inferred from semantic similarity, and the report does not
establish corpus-wide graph completeness.

`--fail-on-mismatch` is optional and leaves the default command behavior
unchanged. When enabled, the command writes and prints the report, then exits
with status 1 if any adjacency expectation or assessed path expectation does
not match. Not-assessed and insufficient-coverage paths remain excluded from
the path denominator and do not cause strict mode to fail.

## Analytics and discovery

The current application reports counts for returned works and observed edges
and provides the listed visualizations. Community components and citation
flows cover only the currently loaded graph; they are not corpus-wide results.
It does not calculate corpus-wide centrality, citation bursts, or
semantic-citation gap candidates. There is no gap-detection method or discovery
ranking to interpret. These features must not be inferred from the current
charts.

## Evaluation and performance

CI runs the repository's lint, type, build, Rust test, and Python test commands:

```bash
make test
make lint
make build
```

These commands validate code; they do not measure entity-resolution accuracy,
search relevance, graph completeness, browser performance, or large-graph
scalability. CI does not publish to a real PostgreSQL database or query live
OpenAlex. There are no benchmark datasets or performance results to report.
See [current limitations](limitations.md) for known coverage gaps.

## Deployment and licensing

The static workspace and `/api/*` proxy deploy to Cloudflare Workers. Axum and
PostgreSQL are optional for the hosted demo; the optional indexed API must be
hosted separately. Follow the [deployment guide](deployment.md).

Application source is MIT licensed. OpenAlex metadata is described as CC0 by
the provider. The project does not redistribute paper full text; Open Access
metadata does not grant rights to redistribute a linked publisher copy. See
[data sources and licensing](data-sources.md) and the repository [LICENSE](../LICENSE).
