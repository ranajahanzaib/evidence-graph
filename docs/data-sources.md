# Data sources and licensing

## OpenAlex Works API

The current integration uses the OpenAlex Works API for searchable metadata, publication identifiers, authorship names, topics, Open Access flags, retraction flags, provider citation counts, and `referenced_works` IDs. The pipeline requests only selected fields, stores the raw response pages, and records acquisition timestamps and SHA-256 checksums in a manifest.

Basic one-page search can run without a key, but anonymous API calls share a small daily quota by source IP and can return HTTP 429, especially from a public Worker whose outbound IP is shared. Configure a free OpenAlex API key as the Cloudflare Worker secret `OPENALEX_API_KEY` for the hosted preview; the Worker does not expose it to browsers. OpenAlex currently limits `per_page` to 100, and cursor pagination beyond the first page requires an API key. The acquisition command refuses a multi-page run without a key rather than silently returning an incomplete subset. See [OpenAlex authentication and rate limits](https://help.openalex.org/api/authentication/) and [Works endpoint](https://help.openalex.org/data/works/).

OpenAlex data is released under CC0 according to [OpenAlex's data description](https://help.openalex.org/data/how-its-built/). `open_access.is_oa` is metadata and does not mean every linked full-text copy is free to redistribute. This project does not download or store paper full text.

## peS2o V3

The optional `pes2o-v3` pipeline command reads the observed V3 JSON-lines
records from one `.zst` train shard at a time. The record `source` distinguishes
`pes2o/s2ag` title-and-abstract text from `pes2o/s2orc` full-text material; the
adapter preserves the source ID, V3 variant, acquisition and creation dates,
metadata, raw text, and repository revision. The source does not provide a
complete reference list, so this integration creates no citation records.

The Hugging Face dataset card declares ODC-BY at the dataset level. The V3
records do not provide an individual document license field in the observed
schema. The pipeline preserves a per-document license if a record supplies
one; otherwise it records that the value was not provided. This dataset-level
note does not replace source-specific rights review. The peS2o corpus is large:
the selection command downloads and verifies a whole compressed shard before
normalizing a bounded record selection. See the [peS2o V3 files](https://huggingface.co/datasets/allenai/peS2o/tree/main/data/v3), [dataset card](https://huggingface.co/datasets/allenai/peS2o), and [dataset repository](https://github.com/allenai/peS2o).

## Provenance

Each acquisition manifest stores its release ID, query, acquisition times, page paths and checksums, counts, licensing note, and completeness state. Database publication copies the manifest and a publication-quality report into `dataset_releases`. Provider citation counts are stored separately from observed, indexed citation edges.
