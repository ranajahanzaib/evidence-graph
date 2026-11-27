# Architecture

EvidenceGraph currently has four working boundaries:

1. `apps/web` renders the searchable workspace. It requests live works through a server route or proxies searches to the indexed API when `EVIDENCEGRAPH_API_URL` is set.
2. `pipelines` acquires OpenAlex pages, validates and normalizes records, retains raw responses, writes per-page Parquet, and publishes a completed release in one PostgreSQL transaction.
3. `database/migrations` defines normalized work, identifier, citation, source-provenance, release, and unresolved-reference records.
4. `apps/api` serves indexed PostgreSQL text search, health/readiness, and bounded one-hop citation expansion.

The current architecture intentionally has one primary graph renderer: Sigma.js over Graphology. Its displayed nodes begin with the current search results and grow only when a user expands one-hop references or citing works. Its directed edges come from returned source records and are not inferred from semantic similarity.

## Identifiers and relationships

Each acquired OpenAlex record receives a deterministic `egw_…` ID derived from that provider's work ID. `work_identifiers` preserves the external ID and the provider's DOI claim separately. OpenAlex work IDs are resolved exactly to the source record. DOI identifiers remain candidates pending cross-provider corroboration.

Canonical citation edges reference two indexed internal work IDs. References whose target is absent from the indexed corpus remain in `unresolved_references`. Provider provenance is recorded per edge in `citation_sources`, so multiple sources can support one canonical edge without duplicating the edge itself.

## Request path

- Live mode: browser → Next.js `/api/search` → OpenAlex `/works`.
- Live expansion: browser → Next.js `/api/relationships` → OpenAlex work references or `cites` filter.
- Indexed mode: browser → Next.js `/api/search` → Rust `/api/v1/search` → PostgreSQL.
- Indexed expansion: browser → Next.js `/api/relationships` → Rust `/api/v1/works/{id}/relationships` → PostgreSQL.
- Acquisition: OpenAlex API → immutable response pages → normalized JSONL/Parquet + manifest → PostgreSQL transaction.

Embedding inference, pgvector, non-OpenAlex sources, semantic retrieval, and distributed processing are not connected yet.
