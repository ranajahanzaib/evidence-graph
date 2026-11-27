# EvidenceGraph repository guide

## Project rules

- Keep citation, co-citation, bibliographic coupling, semantic similarity, and other relationships explicitly distinct. Never infer a citation from textual similarity.
- Do not invent publication records, relationships, measurements, coverage statistics, or benchmark results. Mark unknown data as unknown.
- Preserve source IDs, retrieval dates, and licensing notes for imported records.
- Keep user-facing behavior usable when external services or the database are unavailable.
- Resolve JavaScript, Rust, and Python dependencies through their package managers; commit lockfiles.
- Run only checks requested by the user or required for a claimed verification.

## Structure

- `apps/web`: Next.js App Router application.
- `apps/api`: Rust/Axum health, indexed search, and bounded relationship expansion API.
- `pipelines`: OpenAlex API acquisition, normalization, Parquet artifacts, and PostgreSQL publisher.
- `database`: PostgreSQL schema and migrations for works, identifiers, citations, releases, and unresolved references.
- `docs`: architecture, methodology, operations, and limitations.

## Development

Run web commands from `apps/web`. Root setup and development commands are documented in `Makefile` and `README.md`.
