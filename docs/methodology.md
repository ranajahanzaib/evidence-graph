# Methodology and limitations

## Citation graph

An edge is created only from an observed OpenAlex reference or Semantic Scholar relationship whose target resolves to a work present in the indexed database. Its direction is the source work (citing) to the reference target (cited). Duplicate provider records retain separate source and release evidence in `citation_sources`; the canonical edge is unique by `(citing_work_id, cited_work_id)`. Semantic Scholar identifiers remain source scoped; DOI-like claims do not merge provider identities.

An unresolved provider ID is recorded with the citing work, provider ID, source release, and reason. It is not converted into a citation edge. Repeated references are counted in the release publish report, self-references are skipped, and chronology anomalies are retained and reported because dates may describe preprints, versions, corrections, or metadata errors. The citation-evidence API exposes provider and release evidence, unresolved IDs, and available release-level quality counts; absent measurements remain unavailable rather than zero.

The citation path view performs a bounded breadth-first search over observed edges whose endpoints are currently loaded in the workspace. It reports paths from citing to cited works and displays the lineage in reverse order, with cited works first and reported years visible. Search limits apply to depth, nodes, edges, and elapsed search time. A complete search with no path means no path in the loaded graph; it does not establish that the full indexed corpus has no path.

## Communities and citation flows

Communities are deterministic weakly connected components of the currently visible citation graph. Citation direction is ignored for component membership, edges are unweighted, self-edges are excluded, and isolated works remain as one-work components. Component labels are generated for the current scope and are not persistent identifiers. Topic and venue flows keep citation direction and group edges by the first reported topic or the reported publication venue at each endpoint. These classifications come from source records; works or edges without the selected field remain unassigned and are included in coverage counts.

## Counts

`provider_cited_by_count` is a provider-reported value and can include works outside the current indexed subset. Canonical indexed edges are separate directed relationships; the visible graph is limited to the currently loaded works. These quantities are not interchangeable.

## Search

Live search is OpenAlex keyword search. Indexed search uses PostgreSQL's `simple` text search configuration over title and abstract, ranked by `ts_rank`. No semantic embedding or hybrid-ranking result is presented yet.

## Entity identity

The initial deterministic ID only deduplicates the same OpenAlex work ID. DOI strings are normalized and retained as provider claims, but the pipeline does not merge records by DOI, title, author name, or embedding. Cross-provider mapping and version resolution remain planned work.

## Scientific limits

Citation frequency is not evidence of scientific validity. Citation absence in an index is not proof that a work is uncited. Text similarity never creates a citation edge. Co-citation and bibliographic coupling are separate metrics calculated from shared observed citation evidence; they do not imply citation intent, agreement, correctness, or replication.
