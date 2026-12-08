# Data model

The schema is defined by
[`database/migrations/0001_foundation.sql`](../database/migrations/0001_foundation.sql).
The migration is the source of truth for column types, constraints, and indexes.
This guide describes the current tables; a table's presence does not mean the
corresponding source data has been acquired.

```mermaid
erDiagram
  WORKS ||--o{ WORK_IDENTIFIERS : has
  WORKS ||--o{ CITATIONS : cites
  WORKS ||--o{ CITATIONS : cited_by
  CITATIONS ||--o{ CITATION_SOURCES : supported_by
  CITATIONS ||--o{ CITATION_CONTEXTS : may_have
  WORKS ||--o{ UNRESOLVED_REFERENCES : has_unresolved
```

## Tables

- `works` stores normalized publication metadata. Its generated search vector
  indexes titles and abstracts. Provider counts and other incomplete fields are
  nullable; a missing count is not stored as zero.
- `work_identifiers` stores provider identifiers, normalized values, matching
  method and confidence when known, resolution status, release, and retrieval
  time. The current pipeline resolves exact OpenAlex work IDs and retains DOI
  claims as candidates; it does not merge records by title or author name.
- `citations` stores one directed edge from `citing_work_id` to
  `cited_work_id`. The pair is unique and self-citations are excluded by the
  schema constraint.
- `citation_sources` records which provider and source release support a
  canonical citation edge. Multiple observations can support one edge.
- `unresolved_references` retains provider reference IDs that could not be
  resolved to a `works` row, along with their source release and reason. They do
  not become citation edges.
- `citation_contexts` stores provider-supplied passages and intent labels with
  provider, source record, release, retrieval date, rights note, and an explicit
  display-permission flag. Contexts are exposed only when that flag is true.
  Intent is an observation and does not establish agreement or correctness.
- `dataset_releases` stores source, retrieval and publication timestamps, and
  the acquisition manifest for a published release.

The pipeline assigns deterministic internal IDs to OpenAlex work IDs and keeps
the original provider IDs in `work_identifiers`. Citation totals reported by
OpenAlex remain metadata on a work; they are not derived from the `citations`
table.

See [research methodology](methodology.md) for edge direction and scope, and
[data sources](data-sources.md) for provider provenance and licensing.
