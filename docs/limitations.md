# Current limitations

- The web workspace supports live OpenAlex keyword search and indexed PostgreSQL keyword search. The text map is a bounded TF-IDF projection of up to 50 returned titles and abstracts; it is lexical exploration, not SPECTER2 semantic retrieval. No full corpus is downloaded for the charts.
- The graph supports bounded one-hop expansion of references and citing works, limited to returned records. It has no multi-hop traversal, graph budget negotiation, community aggregation, or measured large-graph performance. Live expansion is capped at offset 200; indexed expansion is bounded by API query limits.
- OpenAlex work IDs are source-scoped identities. DOI claims are candidates; cross-source entity resolution, version relationships, institution networks, and manual conflict review are outside the current scope. The metadata flow keeps authors without provider IDs separate per work instead of merging them by name.
- Citation contexts and intent, co-citation, bibliographic coupling, semantic embeddings, and field-level flows are not available. The current timeline, venue flows, metadata graph, and author-topic-venue flows cover only loaded works; they are not corpus-wide analytics.
- Collections, annotations, accounts, workspace persistence, undo/redo, and durable share routes are not available. Share links restore the current search and selected work when the indexed/live provider returns it.
- There is no active default dataset. OpenAlex live search needs network access; indexed mode needs a published release. A local Compose database starts empty.
- The API has no generated OpenAPI schema, authentication, rate limit, public-host hardening, or full endpoint family. It is intended for trusted local-network use and is not hardened for public exposure.
- The ingestion pipeline acquires OpenAlex API metadata. OpenAlex snapshots, peS2o V3, Semantic Scholar, external full text, embeddings, and database releases at million-record scale are outside the current scope.
- The automated suite does not cover a real PostgreSQL publish, migration on a live database, external API behavior, browser workflows, accessibility audits, or performance benchmarks.
