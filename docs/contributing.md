# Contributing

Preserve relationship types and provenance. Do not treat similarity as citation or citation frequency as research quality. Keep identifiers and source records available for later reconciliation; do not merge by title or embedding alone.

Run `make test` and `make lint` before submitting changes. For new ingestion behavior, add deterministic fixtures and keep external API calls out of ordinary tests. Report live-service checks separately from local test results.

Dataset changes should document source release, retrieval date, license, transformation, coverage, and unresolved-record behavior. Never commit API keys, raw datasets, or paper text unless its redistribution terms permit it.
