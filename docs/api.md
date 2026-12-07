# API

## Health

- `GET /health` returns process health even when no database is configured.
- `GET /ready` returns `503` when the PostgreSQL pool is missing or unavailable.

## Indexed work search

`GET /api/v1/search?q=<terms>&limit=<n>`

- `q` is required and must contain 2–240 characters after trimming.
- `limit` defaults to 24 and is bounded to 1–50.
- Request URIs are limited to 2048 bytes, request bodies to 1 KiB, and each client IP is limited to 120 requests per 60-second window. Requests over the limit receive `429` and `Retry-After`; the bounded limiter returns `503` rather than growing without limit when its client table is full.
- Relationship identifiers are limited to 256 bytes and reject control characters.
- Search uses a parameterized PostgreSQL full-text query over title and abstract.
- A successful response includes retrieval time, active published release ID when available, total matching indexed works, and returned works.
- Each work reports its internal ID, OpenAlex source ID when present, DOI, metadata, provider citation count, resolved reference targets, and abstract.

The Cloudflare Worker route `GET /api/search` uses OpenAlex live by default and tries this API first when `EVIDENCEGRAPH_API_URL` is configured. If the indexed API is unavailable, it falls back to OpenAlex. The full OpenAPI specification, broader REST family, and authentication are not implemented. The in-memory rate limit is per process and does not replace edge or gateway protection across multiple replicas.

## One-hop relationship expansion

`GET /api/v1/works/{id}/relationships?direction=references|citations&limit=<n>&offset=<n>`

- Resolves either an internal work ID or an exact provider identifier present in `work_identifiers`.
- `direction=references` returns indexed cited works; `direction=citations` returns indexed works that cite the selected work.
- `limit` defaults to 24 and is bounded to 1–50. `offset` defaults to 0 and is bounded to 0–10,000.
- `total` counts relationships present in the indexed database, not the provider's global cited-by count.
- Returns work metadata and the active published release identifier. It does not download a complete neighborhood or traverse multiple hops.

The Cloudflare Worker route `GET /api/relationships` tries the Rust endpoint when `EVIDENCEGRAPH_API_URL` is configured. If it is unavailable, the route uses the selected OpenAlex work's `referenced_works` identifiers or the OpenAlex `cites` filter, with live pagination capped at offset 200. Missing records and provider scope limits can make the returned subset smaller than the reported relationship total.
