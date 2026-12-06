# Architecture

EvidenceGraph currently has five working boundaries:

1. `apps/web` exports the searchable workspace as static files. `worker/index.ts` serves its same-origin search and relationship routes, querying OpenAlex directly or using the optional indexed API first.
2. `pipelines` acquires OpenAlex pages, validates and normalizes records, retains raw responses, writes per-page Parquet, and publishes a completed release in one PostgreSQL transaction.
3. `database/migrations` defines normalized work, identifier, citation, source-provenance, release, and unresolved-reference records.
4. `apps/api` serves indexed PostgreSQL text search, health/readiness, and bounded one-hop citation expansion.
5. Cloudflare Workers Static Assets serves the exported web app and invokes the Worker only for `/api/*` requests.

The current architecture intentionally has one primary graph renderer: Sigma.js over Graphology. Its displayed nodes begin with the current search results and grow only when a user expands one-hop references or citing works. Its directed edges come from returned source records and are not inferred from semantic similarity.

## Identifiers and relationships

Each acquired OpenAlex record receives a deterministic `egw_…` ID derived from that provider's work ID. `work_identifiers` preserves the external ID and the provider's DOI claim separately. OpenAlex work IDs are resolved exactly to the source record. DOI identifiers remain candidates pending cross-provider corroboration.

Canonical citation edges reference two indexed internal work IDs. References whose target is absent from the indexed corpus remain in `unresolved_references`. Provider provenance is recorded per edge in `citation_sources`, so multiple sources can support one canonical edge without duplicating the edge itself.

## Request path

- Live mode: browser → Cloudflare Worker `/api/search` → OpenAlex `/works`.
- Live expansion: browser → Cloudflare Worker `/api/relationships` → OpenAlex work references or `cites` filter.
- Indexed mode (optional): browser → Cloudflare Worker → Rust `/api/v1/search` → PostgreSQL.
- Indexed expansion (optional): browser → Cloudflare Worker → Rust `/api/v1/works/{id}/relationships` → PostgreSQL.
- Acquisition: OpenAlex API → immutable response pages → normalized JSONL/Parquet + manifest → PostgreSQL transaction.

Embedding inference, pgvector, non-OpenAlex sources, semantic retrieval, and distributed processing are not connected yet.
