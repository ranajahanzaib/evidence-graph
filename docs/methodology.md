# Methodology and limitations

## Citation graph

An edge is created only when an OpenAlex work's `referenced_works` entry resolves to a work present in the indexed database. Its direction is the source work (citing) to the reference target (cited). Duplicate sources retain separate provenance in `citation_sources`; the canonical edge is unique by `(citing_work_id, cited_work_id)`.

An unresolved provider ID is recorded with the citing work, provider ID, source release, and reason. It is not converted into a citation edge. Self-references are skipped. Chronology anomalies are retained and reported because dates may describe preprints, versions, corrections, or metadata errors.

## Counts

`provider_cited_by_count` comes from OpenAlex. It can include works outside the current indexed subset. The graph edge count is the number of resolved citation relationships among works currently loaded through search or explicit one-hop expansion. These quantities are not interchangeable.

## Search

Live search is OpenAlex keyword search. Indexed search uses PostgreSQL's `simple` text search configuration over title and abstract, ranked by `ts_rank`. No semantic embedding or hybrid-ranking result is presented yet.

## Entity identity

The initial deterministic ID only deduplicates the same OpenAlex work ID. DOI strings are normalized and retained as provider claims, but the pipeline does not merge records by DOI, title, author name, or embedding. Cross-provider mapping and version resolution remain planned work.

## Scientific limits

Citation frequency is not evidence of scientific validity. Citation absence in an index is not proof that a work is uncited. Similarity, co-citation, bibliographic coupling, citation intent, and replication are not inferred by the current version.
